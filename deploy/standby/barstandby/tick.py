"""毎分の処理。手順ごとに独立させ、どれが失敗しても次へ進み、最後の ping は必ず送る。"""
import json
import logging
from datetime import timedelta
from pathlib import Path

from . import clock, db, images, messages, monitor, notify, probe, retention, snapshots, state

logger = logging.getLogger('barstandby.tick')

_DAY = timedelta(hours=24)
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


def _status_checks(cfg, st, transport, runner, alerts, now):
    res = transport.call('status')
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


def _standby_health(cfg, runner, alerts, now, read_text, active, results):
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
        if all(r is False for _, r in seen):
            alerts.clear('ip_conflict', now, messages.ip_conflict_ok())
            return 'ok'
        return 'ok'

    # 3つは互いに独立（1つの失敗で残りを見損なわない）
    sub = {}
    for name, fn in (('disk', disk), ('storage', storage), ('ip', ip)):
        _guard(name, sub, fn)
    results['health'] = 'error' if 'error' in sub.values() else 'ok'


def run_tick(cfg, secrets, *, runner, http_get, transport_for, alerts, now,
             read_text=lambda p: Path(p).read_text()) -> dict:
    active = is_active(cfg)
    st_path = cfg.state_dir / 'tick.json'
    st = state.read_json(st_path, {})
    if not isinstance(st, dict):
        st = {}
    results = {'main': 'skipped', 'pull': 'skipped', 'images': 'skipped', 'prune': 'skipped',
               'health': 'skipped', 'active': 'skipped', 'ping': 'skipped'}
    transport = None

    # 1. メイン機の見張り（待機中だけ。本番中はメイン機を見ず、知らせの状態もそのまま）
    if not active:
        _guard('main', results, lambda: _main_watch(cfg, st, http_get, alerts, now))

    # 2. 写し取り（待機中はメイン機から・本番中は自分の DB から）
    def pull():
        nonlocal transport
        transport = transport_for(active)
        return _pull(cfg, st, transport, alerts, now)
    _guard('pull', results, pull)

    # 3. メイン機の様子と画像（待機中だけ・間隔ごと）
    if not active and _images_due(cfg, st, now):
        def status_and_images():
            nonlocal transport
            if transport is None:
                transport = transport_for(active)
            # 失敗しても次の間隔まで待つ（毎分メイン機を叩かない）
            st['last_image_sync_at'] = clock.iso(now)
            try:
                _status_checks(cfg, st, transport, runner, alerts, now)
            except Exception as e:  # noqa: BLE001 様子見の失敗で画像の写しを止めない
                logger.warning('メイン機の様子の確認に失敗しました（%s）', type(e).__name__)
            out = images.sync_images(cfg, transport)
            return 'ok' if not out.failed else 'failed'
        _guard('images', results, status_and_images)

    # 4. 古い写しを消す
    _guard('prune', results, lambda: (retention.prune(cfg, now), 'ok')[1])

    # 5. 予備機自身の見張り
    _standby_health(cfg, runner, alerts, now, read_text, active, results)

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
