"""予備機への切り替え・本番中の再起動からの復帰・待機へ戻す処理。

同じ IP が2台にあると店が止まるので、「メイン機がいない」と ARP で確かめられないときは
決して IP を名乗らない。切り替えは systemd のサービスとして走り、切り替えページは
進み具合のファイル（progress_path）だけを見て店の人に見せる。
"""
import logging
import os
import time
from datetime import timedelta
from pathlib import Path

from barstandby import clock, db, messages, probe, snapshots, state

STEPS = [
    ('safety', 'メイン機がいないことを確かめる'),
    ('stop_pull', '写し取りを止める'),
    ('restore', '最新の写しを戻す'),
    ('takeover_ip', 'メイン機の IP を名乗る'),
    ('start_app', 'レジを起動する'),
    ('mark_active', '本番中の印を残す'),
    ('notify', 'Discord に知らせる'),
]

_TICK_UNITS = ['bar-pos-standby-tick.timer', 'bar-pos-standby-tick.service',
               'bar-pos-standby-restorecheck.timer', 'bar-pos-standby-restorecheck.service']
_TIMERS = ['bar-pos-standby-tick.timer', 'bar-pos-standby-restorecheck.timer']
_HEALTH_URL = 'http://127.0.0.1/api/tables'
_HEALTH_TIMEOUT_S = 120
_MAX_SNAPSHOT_TRIES = 3
_STOP_PULL_INDEX = 1
_TAKEOVER_INDEX = 3
# 起動時の復帰（run_boot）の待ち。boot.service の TimeoutStartSec=600 に収まるようにする
# （最悪の見積りは boot.service のコメント: リンク 30＋ARP の試し直し≒155＋ip 20＋compose up 300 ≒ 505 秒）
_CARRIER_WAIT_S = 30
_CARRIER_EVERY_S = 2
_BOOT_ARP_TRIES = 6
_BOOT_ARP_EVERY_S = 5
_BOOT_ABSENT_IN_A_ROW = 2

logger = logging.getLogger('barstandby.failover')


class Terminated(BaseException):
    """systemd に止められた（SIGTERM）。BaseException にするのは、手順の途中の広い `except Exception`
    （http_ok など）に握りつぶされず、run_failover の手順の except まで届かせるため。"""


class _StepFailed(Exception):
    """手順の失敗。理由は短い名前（'ip add exit:1' など）だけ。argv・出力・IP は入れない。"""


def _check(res, name) -> None:
    if res.returncode != 0:
        raise _StepFailed(f'{name} exit:{res.returncode}')


def progress_path(cfg):
    return cfg.run_dir / 'failover.json'


def lock_path(cfg):
    return cfg.run_dir / 'failover.lock'


def read_progress(cfg):
    data = state.read_json(progress_path(cfg), None)
    return data if isinstance(data, dict) else None


def _lock_pid(cfg):
    """印の中身の PID。読めない・空・数字でないときは None。"""
    try:
        text = lock_path(cfg).read_text().strip()
    except OSError:
        return None
    return int(text) if text.isdigit() else None


def _alive(pid) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # いるが他人のプロセス
    return True


def lock_held(cfg) -> bool:
    """切り替え中の印があり、持ち主がまだ生きている（または中身が読めない）とき True。"""
    if not lock_path(cfg).exists():
        return False
    pid = _lock_pid(cfg)
    return pid is None or _alive(pid)


def _create_lock(cfg) -> bool:
    cfg.run_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(cfg)
    for attempt in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # 途中で落ちたプロセスの印が残ると、次の切り替えが断られ続けるので、
            # 持ち主の PID が確かにいないときだけ古い印として消す（1回だけ）
            pid = _lock_pid(cfg)
            if attempt == 0 and pid is not None and not _alive(pid):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                continue
            return False
        with os.fdopen(fd, 'w') as f:
            f.write(str(os.getpid()))
        return True
    return False


def _remove_lock(cfg) -> None:
    try:
        lock_path(cfg).unlink()
    except FileNotFoundError:
        pass


def _holds_ip(runner, cfg, dev=True) -> bool:
    # 判定は毎分の見張り（tick）と同じ probe.holds_ip。ここでは確かめられないことを手順の失敗にする
    held = probe.holds_ip(runner, cfg, cfg.main_ip, interface_only=dev)
    if held is None:
        raise _StepFailed('ip show failed')
    return held


def _add_ip(runner, cfg) -> None:
    _check(runner.run(['ip', 'addr', 'add', f'{cfg.main_ip}/{cfg.prefix_len}', 'dev', cfg.interface],
                      timeout=10), 'ip add')


def _take_ip(runner, cfg, dev=True) -> None:
    if not _holds_ip(runner, cfg, dev):
        _add_ip(runner, cfg)
    probe.announce_ip(runner, cfg, cfg.main_ip)


def _step_safety(ctx) -> None:
    if probe.arp_present(ctx['runner'], ctx['cfg'], ctx['cfg'].main_ip) is not False:
        raise _StepFailed('arp not absent')


def _step_stop_pull(ctx) -> None:
    _check(ctx['runner'].run(['systemctl', 'stop', *_TICK_UNITS], timeout=60), 'systemctl stop')


def _restore_one(runner, cfg, snap) -> bool:
    try:
        db.recreate_database(runner, cfg, cfg.db_name)
        res = db.restore_dump(runner, cfg, snap.path, cfg.db_name)
    except (db.DbError, OSError) as e:
        logger.warning('写し %s を戻せませんでした（%s）', snap.name, type(e).__name__)
        return False
    if res.returncode != 0:
        logger.warning('写し %s を戻せませんでした（pg_restore exit:%s）', snap.name, res.returncode)
        return False
    return True


def _step_restore(ctx) -> None:
    runner, cfg, prog = ctx['runner'], ctx['cfg'], ctx['progress']
    _check(runner.run(cfg.compose_argv + ['up', '-d', 'postgres'], timeout=180), 'compose up postgres')
    if not db.wait_ready(runner, cfg):
        raise _StepFailed('wait_ready timeout')
    for snap in snapshots.list_snapshots(cfg)[::-1][:_MAX_SNAPSHOT_TRIES]:
        if _restore_one(runner, cfg, snap):
            prog['snapshot'] = {'name': snap.name, 'taken_at': clock.iso(snap.taken_at)}
            try:
                prog['open_tables'] = db.open_tables(runner, cfg, cfg.db_name)
            except Exception:  # noqa: BLE001 店の人への参考の情報なので、取れなくても切り替えは止めない
                prog['open_tables'] = []
            return
    raise _StepFailed('no restorable snapshot')


def _step_takeover_ip(ctx) -> None:
    # restore に時間がかかる間にメイン機が戻っているかもしれないので、名乗る直前にもう一度確かめる
    # （自分がすでに IP を持つやり直しでも、自分の arping -D には応答が返らないので妨げにならない）
    if probe.arp_present(ctx['runner'], ctx['cfg'], ctx['cfg'].main_ip) is not False:
        raise _StepFailed('arp not absent')
    _take_ip(ctx['runner'], ctx['cfg'])


def _step_start_app(ctx) -> None:
    runner, cfg = ctx['runner'], ctx['cfg']
    _check(runner.run(cfg.compose_argv + ['up', '-d', '--no-build', 'server', 'client'], timeout=300),
           'compose up')
    start = time.monotonic()
    # 偽の sleep（待たない）を渡されても終わるよう、回数でも止める
    for _ in range(_HEALTH_TIMEOUT_S // 2 + 1):
        try:
            if ctx['http_get'](_HEALTH_URL):
                return
        except Exception:  # noqa: BLE001 起動途中のつながらない状態は「まだ」と数える
            pass
        if time.monotonic() - start >= _HEALTH_TIMEOUT_S:
            break
        ctx['sleep'](2)
    raise _StepFailed('app not healthy')


def _step_mark_active(ctx) -> None:
    cfg, prog = ctx['cfg'], ctx['progress']
    snap = prog.get('snapshot') or {}
    state.write_json(cfg.active_file, {
        'since': clock.iso(ctx['now_fn']()),
        'snapshot_name': snap.get('name'),
        'snapshot_taken_at': snap.get('taken_at'),
    })
    _check(ctx['runner'].run(['systemctl', 'start', *_TIMERS], timeout=60), 'systemctl start')


def _step_notify(ctx) -> None:
    snap = ctx['progress'].get('snapshot') or {}
    taken = clock.parse_iso(snap['taken_at']) if snap.get('taken_at') else ctx['now_fn']()
    # 送れなくても切り替えは成功として扱う（結果は切り替えページに出る）
    ctx['alerts'].send_now(messages.failover_done(taken), mention=True)


_FUNCS = {
    'safety': _step_safety, 'stop_pull': _step_stop_pull, 'restore': _step_restore,
    'takeover_ip': _step_takeover_ip, 'start_app': _step_start_app,
    'mark_active': _step_mark_active, 'notify': _step_notify,
}


def _quiet(name, fn) -> None:
    """巻き戻しの1コマンド。失敗・例外はログに出して続ける（止めない）。"""
    try:
        fn()
    except (Exception, Terminated) as e:  # noqa: BLE001
        # 最初の SIGTERM は1回しか例外にならず、2回目からは無視される。片付けの中で受け止めれば、
        # 残りの片付け（IP の解除・タイマーの再開）は止められない
        reason = str(e) if isinstance(e, _StepFailed) else type(e).__name__
        logger.warning('巻き戻し %s が失敗しました（%s）', name, reason)


def _send_failed(alerts, label) -> None:
    """失敗の通知。送信の最中に止められたら（SIGTERM は1回しか例外にならない）もう1回だけ送る。"""
    for _ in range(2):
        try:
            alerts.send_now(messages.failover_failed(label), mention=True)
            return
        except Terminated:
            continue
        except Exception as e:  # noqa: BLE001
            logger.warning('失敗の通知を送れませんでした（%s）', type(e).__name__)
            return


def _rollback(ctx, index) -> None:
    """失敗のあと、中途半端な状態を元へ戻す。本番中の印（active.json）があるときは戻さない。"""
    runner, cfg = ctx['runner'], ctx['cfg']
    if index >= _TAKEOVER_INDEX and not cfg.active_file.exists():
        # 先に IP を外す（いちばん危ない残り物＝同じ IP が2台に残ること）。compose stop は最大120秒かかりうるので後
        def drop_ip():
            if _holds_ip(runner, cfg):
                _check(runner.run(['ip', 'addr', 'del', f'{cfg.main_ip}/{cfg.prefix_len}',
                                   'dev', cfg.interface], timeout=10), 'ip del')
        _quiet('ip del', drop_ip)
        _quiet('compose stop', lambda: _check(
            runner.run(cfg.compose_argv + ['stop', 'server', 'client'], timeout=120), 'compose stop'))
    if index >= _STOP_PULL_INDEX:
        _quiet('systemctl start', lambda: _check(
            runner.run(['systemctl', 'start', *_TIMERS], timeout=60), 'systemctl start'))


def run_failover(cfg, *, runner, http_get, alerts, now_fn, sleep=time.sleep) -> dict:
    # 本番中の判定は印を作る前。拒否のときは進み具合を書かず、コマンドも呼ばない
    if cfg.active_file.exists():
        return {'error': 'already_active'}
    if not _create_lock(cfg):
        return {'error': 'in_progress'}
    prog = {
        'state': 'running', 'started_at': clock.iso(now_fn()), 'finished_at': None,
        'steps': [{'key': k, 'label': lb, 'status': 'pending', 'at': None} for k, lb in STEPS],
        'snapshot': None, 'open_tables': [], 'error': None,
    }
    ctx = dict(cfg=cfg, runner=runner, http_get=http_get, alerts=alerts, now_fn=now_fn,
               sleep=sleep, progress=prog)

    def save():
        state.write_json(progress_path(cfg), prog, mode=0o600)

    try:
        save()
        for index, entry in enumerate(prog['steps']):
            try:
                # 印の保存もこの手順の一部（保存できない・止められたときも、その手順の失敗として巻き戻す）
                entry['status'], entry['at'] = 'running', clock.iso(now_fn())
                save()
                _FUNCS[entry['key']](ctx)
                entry['status'], entry['at'] = 'ok', clock.iso(now_fn())
                save()
            except (Exception, Terminated) as e:  # noqa: BLE001 どんな例外・時間切れの停止でもその手順の失敗（文面は型名だけ）
                reason = str(e) if isinstance(e, _StepFailed) else type(e).__name__
                logger.warning('切り替えの手順 %s が失敗しました（%s）', entry['key'], reason)
                entry['status'], entry['at'] = 'failed', clock.iso(now_fn())
                prog['state'], prog['error'] = 'failed', entry['key']
                prog['finished_at'] = clock.iso(now_fn())
                _quiet('save', save)
                _rollback(ctx, index)
                _send_failed(alerts, entry['label'])
                return prog
        prog['state'], prog['finished_at'] = 'done', clock.iso(now_fn())
        save()
        return prog
    finally:
        _remove_lock(cfg)


def _read_text(path) -> str:
    return Path(path).read_text()


def _wait_carrier(cfg, sleep, read_text) -> None:
    """リンクが上がる（carrier が '1'）のを、2秒おきに最大30秒待つ。読めなければ待つのをやめて先へ進む。"""
    path = f'/sys/class/net/{cfg.interface}/carrier'
    waits = _CARRIER_WAIT_S // _CARRIER_EVERY_S
    for i in range(waits + 1):
        try:
            if read_text(path).strip() == '1':
                return
        except (OSError, ValueError):  # インターフェースが下りている（EINVAL）・無い・中身が読めない
            return
        if i < waits:
            sleep(_CARRIER_EVERY_S)


def _boot_arp(runner, cfg, sleep) -> str:
    """'present'（1回でもいる）・'absent'（「いない」が続けて2回）・'unknown'（合わせて6回で決まらない）。"""
    absent = 0
    for i in range(_BOOT_ARP_TRIES):
        if i:
            sleep(_BOOT_ARP_EVERY_S)
        seen = probe.arp_present(runner, cfg, cfg.main_ip)
        if seen is True:
            return 'present'
        # 確かめられない回（None）をはさむと「続けて」ではなくなる
        absent = absent + 1 if seen is False else 0
        if absent >= _BOOT_ABSENT_IN_A_ROW:
            return 'absent'
    return 'unknown'


def run_boot(cfg, *, runner, alerts, now, sleep=time.sleep, read_text=_read_text) -> str:
    """予備機が本番中に再起動したときの復帰。'standby'|'restored'|'conflict'|'unknown'。

    メイン機がいないと確かめられない（いる・わからない）なら IP は足さない。わからないまま（'unknown'）は
    ip_conflict も出さない（「ぶつかっています」とは言わない）。IP が無いままなら、毎分の見張りが3回目に知らせる。
    """
    if not cfg.active_file.exists():
        return 'standby'
    # リンクが上がる前の ARP は答えが返らず「いない」と出うるので、先に待つ
    _wait_carrier(cfg, sleep, read_text)
    seen = _boot_arp(runner, cfg, sleep)
    if seen == 'present':
        alerts.fire('ip_conflict', messages.ip_conflict('メイン機の IP'), now, mention=True,
                    remind_every=timedelta(minutes=cfg.remind_minutes))
        return 'conflict'
    if seen == 'unknown':
        return 'unknown'
    _take_ip(runner, cfg, dev=False)
    res = runner.run(cfg.compose_argv + ['up', '-d', '--no-build'], timeout=300)
    if res.returncode != 0:
        raise RuntimeError('レジの起動に失敗しました')
    return 'restored'


def run_demote(cfg, *, runner, alerts, now) -> None:
    """予備機のレジを止め、メイン機のアドレス（MAIN_IP）を外して待機へ戻す。メイン機を MAIN_IP に戻す前に行う。途中で止まったら active.json は残す（やり直せる）。"""
    if not cfg.active_file.exists():
        raise RuntimeError('予備機は本番中ではありません')
    if runner.run(cfg.compose_argv + ['stop', 'server', 'client'], timeout=120).returncode != 0:
        raise RuntimeError('レジの停止に失敗しました')
    try:
        held = _holds_ip(runner, cfg, dev=False)
    except _StepFailed:
        raise RuntimeError('IP の確認に失敗しました') from None
    if held:
        res = runner.run(['ip', 'addr', 'del', f'{cfg.main_ip}/{cfg.prefix_len}', 'dev', cfg.interface],
                         timeout=10)
        if res.returncode != 0:
            raise RuntimeError('IP の解除に失敗しました')
    ended = cfg.state_dir / f'active.json.ended-{now.astimezone(clock.JST):%Y%m%dT%H%M%S}'
    os.replace(cfg.active_file, ended)
    alerts.clear('active_on_standby', now, messages.demoted())
