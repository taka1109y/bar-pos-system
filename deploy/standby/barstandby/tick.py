"""毎分の処理。手順ごとに独立させ、どれが失敗しても次へ進み、最後の ping は必ず送る。"""
import json
import logging
import time
from datetime import timedelta
from pathlib import Path

from . import clock, db, failover, images, messages, monitor, notify, probe, retention, snapshots, state
from .transport import CALL_TIMEOUT_S, timeout_within

logger = logging.getLogger('barstandby.tick')

_DAY = timedelta(hours=24)
# 予備機が MAIN_IP を持っているかの知らせは、続けてこの回数で出す
# （起動直後に boot がまだ IP を足していない間・待機へ戻す途中の誤報を避ける）
_HOLD_AFTER = 3
# 手順3（メイン機の様子と画像）は、始めてから _STATUS_LATEST_S 秒を過ぎていたら飛ばす。
# 手順3の呼び出し（様子・目録・画像）は、始めてから _STEP3_DEADLINE_S 秒の締め切りまでに終わるよう時間切れを残りに絞り、
# 残りが5秒より少なければ呼ばずに次の回へ回す（tick.service の TimeoutStartSec=55 の前に、残りの手順と ping を済ませるため）
_STATUS_LATEST_S = 25
_STEP3_DEADLINE_S = 40
_JOURNAL = ['journalctl', '-k', '-p', 'err', '--since', '-15min', '--no-pager', '-q', '-o', 'cat']


def is_active(cfg) -> bool:
    return Path(cfg.active_file).exists()


def _guard(name, results, fn):
    # 例外の文面は出さない（URL などの秘密が入りうる）。型名だけ
    try:
        results[name] = fn()
    except Exception as e:  # noqa: BLE001
        logger.warning('毎分の処理の手順 %s が失敗しました（%s）', name, type(e).__name__)
        results[name] = 'error'


def _main_watch(cfg, st, http_get, alerts, now):
    if http_get(cfg.main_health_url):
        st['main_failures'] = 0
        st.pop('main_fail_since', None)
        alerts.clear('main_down', now, messages.main_up(now))
        return 'up'
    st['main_failures'] = int(st.get('main_failures', 0)) + 1
    if st['main_failures'] == 1 or 'main_fail_since' not in st:
        st['main_fail_since'] = clock.iso(now)
    if st['main_failures'] >= cfg.main_down_after:
        since = clock.parse_iso(st['main_fail_since'])
        alerts.fire('main_down', messages.main_down(since), now, mention=True,
                    remind_every=timedelta(minutes=cfg.remind_minutes),
                    remind_message=messages.main_down_remind(since))
    return 'down'


def _pull(cfg, st, transport, alerts, now):
    st.setdefault('first_seen_at', clock.iso(now))
    out = snapshots.pull_db(cfg, transport, now)
    if out.kind in ('new', 'unchanged'):
        # 中身が変わらないだけ（定休日など）は失敗ではない。確認できたこと自体を成功とする
        st['last_pull_ok_at'] = clock.iso(now)
        alerts.clear('pull_failing', now, messages.pull_ok())
    else:
        since = clock.parse_iso(st.get('last_pull_ok_at') or st['first_seen_at'])
        if now - since >= timedelta(minutes=cfg.pull_stale_minutes):
            alerts.fire('pull_failing', messages.pull_failing(since), now,
                        remind_every=timedelta(minutes=cfg.remind_minutes))
    return out.kind


def _status_checks(cfg, st, transport, runner, alerts, now, *, deadline=None, monotonic=time.monotonic):
    # 締め切りまでの残りに時間切れを絞る。残りが5秒より少なければ呼ばずに次の回へ
    timeout = timeout_within(CALL_TIMEOUT_S, deadline, monotonic)
    if timeout is None:
        logger.info('時間が足りないので、メイン機の様子は次の回にします')
        return 'deferred'
    res = transport.call('status', timeout=timeout)
    if res.returncode != 0:
        return 'skipped'
    try:
        main = json.loads(res.stdout.decode('utf-8', 'replace'))
    except ValueError:
        return 'skipped'
    if not isinstance(main, dict):
        return 'skipped'
    st['main_status'] = main
    st['main_status_at'] = clock.iso(now)

    pct = main.get('disk_free_pct')
    if isinstance(pct, int) and not isinstance(pct, bool):
        if pct < cfg.disk_free_min_pct:
            alerts.fire('disk_low_main', messages.disk_low('メイン機', pct), now, remind_every=_DAY)
        else:
            alerts.clear('disk_low_main', now, messages.disk_ok('メイン機'))

    mine = probe.standby_commit(runner, cfg)
    if mine is not None and isinstance(main.get('commit'), str):
        if mine != main['commit']:
            alerts.fire('version_mismatch', messages.version_mismatch(), now, remind_every=_DAY)
        else:
            alerts.clear('version_mismatch', now, messages.version_ok())

    local_pg = db.server_version_num(runner, cfg)
    main_pg = main.get('pg_version_num')
    if local_pg is not None and isinstance(main_pg, int) and not isinstance(main_pg, bool):
        if local_pg < main_pg:
            alerts.fire('pg_too_old', messages.pg_too_old(), now, remind_every=_DAY)
        else:
            alerts.clear('pg_too_old', now, messages.pg_ok())
    return 'ok'


def _images_due(cfg, st, now) -> bool:
    last = st.get('last_image_sync_at')
    if not last:
        return True
    # 毎分の処理の時刻のずれで1回抜けないよう30秒の余裕を見る
    return now - clock.parse_iso(last) >= timedelta(minutes=cfg.image_sync_minutes) - timedelta(seconds=30)


def _count(st, key) -> int:
    n = st.get(key)
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0


def _hold_watch(cfg, st, runner, alerts, now, active):
    """予備機がメイン機の IP（MAIN_IP）を持っているか。返り値は持っているか（確かめられなければ None）。

    本番中に持っていない・待機中に持ったまま（切り替え中を除く）が _HOLD_AFTER 回続いたら知らせる。
    確かめられない回は、数も知らせも変えない。IP を自動で名乗り直したり外したりはしない
    （待機へ戻す途中・起動時の復帰と取り合いになるため。直し方は通知の文と README に書く）。
    """
    held = probe.holds_ip(runner, cfg, cfg.main_ip)
    if held is None:
        return None
    remind = timedelta(minutes=cfg.remind_minutes)
    if active:
        # 待機中の数・知らせは本番中には意味が無い。持ち越すと待機へ戻したときに早く・古い知らせが出る
        st.pop('standby_holds_ip_count', None)
        alerts.clear('standby_holds_ip', now)
        if held:
            st['active_ip_missing_count'] = 0
            alerts.clear('active_ip_missing', now, messages.active_ip_ok())
        else:
            st['active_ip_missing_count'] = _count(st, 'active_ip_missing_count') + 1
            if st['active_ip_missing_count'] >= _HOLD_AFTER:
                alerts.fire('active_ip_missing', messages.active_ip_missing(), now, mention=True,
                            remind_every=remind)
        return held
    st.pop('active_ip_missing_count', None)
    alerts.clear('active_ip_missing', now)
    if not held:
        st['standby_holds_ip_count'] = 0
        alerts.clear('standby_holds_ip', now, messages.standby_ip_released())
    elif not failover.lock_held(cfg):
        # 切り替えの最中（印がある）は、IP を名乗ってから本番中の印を残すまで待機中のまま持つので数えない
        st['standby_holds_ip_count'] = _count(st, 'standby_holds_ip_count') + 1
        if st['standby_holds_ip_count'] >= _HOLD_AFTER:
            alerts.fire('standby_holds_ip', messages.standby_holds_ip(), now, mention=True,
                        remind_every=remind)
    return held


def _standby_health(cfg, st, runner, alerts, now, read_text, active, results):
    hold = {}

    def disk():
        pct = monitor.disk_free_pct(cfg.state_dir)
        if pct < cfg.disk_free_min_pct:
            alerts.fire('disk_low_standby', messages.disk_low('予備機', pct), now, remind_every=_DAY)
        else:
            alerts.clear('disk_low_standby', now, messages.disk_ok('予備機'))
        return 'ok'

    def storage():
        bad = monitor.root_readonly(read_text('/proc/mounts'))
        if not bad:
            res = runner.run(_JOURNAL, timeout=15)
            # journalctl が失敗したら行は無いものとする
            if res.returncode == 0:
                bad = bool(monitor.storage_errors(res.stdout.decode('utf-8', 'replace')))
        if bad:
            # 戻りの文が無いので tick では clear しない（見え続ける間だけ24時間ごとに念押し）
            alerts.fire('storage_error', messages.storage_error(now), now, remind_every=_DAY)
        return 'ok'

    def held():
        hold['held'] = _hold_watch(cfg, st, runner, alerts, now, active)
        return 'ok'

    def ip():
        targets = [('予備機の IP', cfg.standby_ip)]
        if active:
            targets.append(('メイン機の IP', cfg.main_ip))
        seen = [(which, probe.arp_present(runner, cfg, addr)) for which, addr in targets]
        hit = next((which for which, r in seen if r is True), None)
        if hit:
            alerts.fire('ip_conflict', messages.ip_conflict(hit), now, mention=True,
                        remind_every=timedelta(minutes=cfg.remind_minutes))
            return 'ok'
        # 本番中は、予備機が MAIN_IP を持っていると確かめられた回だけ消す
        # （持っていなければ、メイン機の IP に誰も答えないのは当たり前で、解消したとは言えない）
        if all(r is False for _, r in seen) and (not active or hold.get('held') is True):
            alerts.clear('ip_conflict', now, messages.ip_conflict_ok())
            return 'ok'
        return 'ok'

    # 互いに独立（1つの失敗で残りを見損なわない）。ip は held の結果を使うので後
    sub = {}
    for name, fn in (('disk', disk), ('storage', storage), ('hold', held), ('ip', ip)):
        _guard(name, sub, fn)
    results['health'] = 'error' if 'error' in sub.values() else 'ok'


def run_tick(cfg, secrets, *, runner, http_get, transport_for, alerts, now,
             read_text=lambda p: Path(p).read_text(), monotonic=time.monotonic) -> dict:
    # tick.service の TimeoutStartSec=55 で止められても、終わった手順の結果（メイン機の失敗の数など）は
    # 次の回へ渡るよう、手順ごとに状態を書く。後の手順は始めてからの時間で飛ばす・打ち切る
    started = monotonic()
    active = is_active(cfg)
    st_path = cfg.state_dir / 'tick.json'
    st = state.read_json(st_path, {})
    if not isinstance(st, dict):
        st = {}
    results = {'main': 'skipped', 'pull': 'skipped', 'images': 'skipped', 'prune': 'skipped',
               'health': 'skipped', 'active': 'skipped', 'ping': 'skipped'}
    transport = None
    written = [json.dumps(st, ensure_ascii=False, sort_keys=True)]

    def save():
        # 中身が前と同じなら書かない（SD カードへの書き込みを増やさない）。書けなければ型名だけ出して続ける
        try:
            text = json.dumps(st, ensure_ascii=False, sort_keys=True)
            if text == written[0]:
                return
            state.write_json(st_path, st)
            written[0] = text
        except Exception as e:  # noqa: BLE001
            logger.warning('毎分の状態を書けません（%s）', type(e).__name__)

    # 1. メイン機の見張り（待機中だけ。本番中はメイン機を見ず、知らせの状態もそのまま）
    if not active:
        _guard('main', results, lambda: _main_watch(cfg, st, http_get, alerts, now))
    save()

    # 2. 写し取り（待機中はメイン機から・本番中は自分の DB から）
    def pull():
        nonlocal transport
        transport = transport_for(active)
        return _pull(cfg, st, transport, alerts, now)
    _guard('pull', results, pull)
    save()

    # 3. メイン機の様子と画像（待機中だけ・間隔ごと）。この回メイン機が止まっていると判定したら飛ばす
    #    （つながるが遅い壊れ方で毎回時間切れにならないように）。始めてから25秒を過ぎていても飛ばす
    if not active and results['main'] != 'down' and _images_due(cfg, st, now):
        if monotonic() - started > _STATUS_LATEST_S:
            logger.info('時間が足りないので、メイン機の様子と画像は次の回にします')
        else:
            def status_and_images():
                nonlocal transport
                if transport is None:
                    transport = transport_for(active)
                # 失敗しても・途中で止められても次の間隔まで待つ（毎分メイン機を叩かない）。メイン機を呼ぶ前に残す
                st['last_image_sync_at'] = clock.iso(now)
                save()
                deadline = started + _STEP3_DEADLINE_S
                try:
                    _status_checks(cfg, st, transport, runner, alerts, now, deadline=deadline, monotonic=monotonic)
                except Exception as e:  # noqa: BLE001 様子見の失敗で画像の写しを止めない
                    logger.warning('メイン機の様子の確認に失敗しました（%s）', type(e).__name__)
                out = images.sync_images(cfg, transport, deadline=deadline, monotonic=monotonic)
                if out.postponed:
                    logger.info('時間が足りないので、画像は次の回にします')
                    return 'deferred'
                if out.deferred:
                    logger.info('画像の残り %d 件は次の回に取ります', len(out.deferred))
                if out.failed:
                    return 'failed'
                return 'deferred' if out.deferred else 'ok'
            _guard('images', results, status_and_images)
            save()

    # 4. 古い写しを消す
    _guard('prune', results, lambda: (retention.prune(cfg, now), 'ok')[1])
    save()

    # 5. 予備機自身の見張り
    _standby_health(cfg, st, runner, alerts, now, read_text, active, results)
    save()

    # 6. 本番中の念押し
    if active:
        def remind():
            data = state.read_json(cfg.active_file, {})
            try:
                since = clock.parse_iso(data['since'])
            except (KeyError, TypeError, ValueError):
                since = now
            alerts.fire('active_on_standby', messages.active_remind(since), now,
                        silent_first=True, remind_every=_DAY)
            return 'ok'
        _guard('active', results, remind)

    # 手順が失敗していても状態は残す（ping の前に1回）
    try:
        state.write_json(st_path, st)
    except Exception as e:  # noqa: BLE001
        logger.warning('毎分の状態を書けません（%s）', type(e).__name__)

    # 7. 最後に必ず
    if secrets is not None and secrets.healthcheck_ping_url:
        _guard('ping', results, lambda: 'ok' if notify.ping(secrets.healthcheck_ping_url) else 'error')
    return results
