"""root で動く側の関数。切り替えページ（権限なし）は sudo 経由で root-probe・root-failover を呼ぶ。

同じ IP が2台にあると店が止まるので、メイン機が動いている・いるかもしれないときは、
暗証番号が合っていても切り替えを始めない。暗証番号はログにも例外にも出さない。
メイン機が動いている・いるかもしれないあいだは、暗証番号の照合も失敗の数えもしない
（番号の正否を確かめられないように・わざと間違えて締め出しを続けられないように）。
締め出しが始まった試しでは、Discord にメンション付きで知らせる（送れなくても答えは変えない）。
"""
import logging
from datetime import timedelta

from barstandby import clock, failover, messages, pin, snapshots, state
from barstandby import probe as probe_mod

logger = logging.getLogger('barstandby.root_helper')

_UNIT = 'bar-pos-standby-failover.service'


def _read(name, fn, default=None):
    """状態ファイルの読み。壊れていても止まらず、その項目だけ None（ログは型名だけ）。"""
    try:
        return fn()
    except (OSError, ValueError) as e:  # UnicodeDecodeError は ValueError の仲間
        logger.warning('%s を読めません: %s', name, type(e).__name__)
        return default


def _pin_lock_path(cfg):
    return cfg.state_dir / 'pin_failures.json'


def _dict_or_none(v):
    return v if isinstance(v, dict) else None


def probe(cfg, *, runner, http_get, now) -> dict:
    active = _read('active.json', lambda: _dict_or_none(state.read_json(cfg.active_file, None)))
    mode = 'active' if cfg.active_file.exists() else 'standby'
    if mode == 'active':
        # 本番中はメイン機を確かめない（確かめても意味がなく、ARP を無駄に撃たない）
        main = {'http_ok': False, 'arp_present': None}
    else:
        http_ok = bool(http_get(cfg.main_health_url))
        # メイン機のレジが応答するなら ARP は要らない
        arp = None if http_ok else probe_mod.arp_present(runner, cfg, cfg.main_ip)
        main = {'http_ok': http_ok, 'arp_present': arp}
    snap = snapshots.latest(cfg)
    tick = _read('tick.json', lambda: state.read_json(cfg.state_dir / 'tick.json', None))
    tick = tick if isinstance(tick, dict) else {}
    last_pull = tick.get('last_pull_ok_at')
    main_status = tick.get('main_status')

    def _locked():
        until = pin.locked_until(_pin_lock_path(cfg), now)
        return clock.iso(until) if until else None

    return {
        'mode': mode,
        'main': main,
        'snapshot': ({'name': snap.name, 'taken_at': clock.iso(snap.taken_at)} if snap else None),
        'last_pull_ok_at': last_pull if isinstance(last_pull, str) else None,
        'standby_commit': probe_mod.standby_commit(runner, cfg),
        'main_status': main_status if isinstance(main_status, dict) else None,
        'failover': _read('進み具合', lambda: failover.read_progress(cfg)),
        'failover_running': failover.lock_held(cfg),
        'pin_locked_until': _read('暗証番号の失敗の記録', _locked),
        'active': active,
    }


def request_failover(cfg, *, runner, http_get, attempt: str, now, alerts=None) -> dict:
    """alerts（send_now を持つ通知の控え）を渡すと、締め出しが始まった試しで知らせる。"""
    result = _decide(cfg, runner=runner, http_get=http_get, attempt=attempt, now=now, alerts=alerts)
    # 依頼の結果だけをログに残す（暗証番号は出さない）
    logger.info('切り替えの依頼: %s', result['reason'])
    return result


def _refuse(reason):
    return {'accepted': False, 'reason': reason}


def _notify_lockout(alerts, until) -> None:
    # 締め出しが始まったことを知らせる（店の人でなければ、店の LAN に不審な端末がいる）。
    # 送れなくても依頼への答えは変えない（型名だけログ）
    logger.info('暗証番号の締め出しを始めました（%s まで）', clock.iso(until))
    if alerts is None:
        return
    try:
        alerts.send_now(messages.pin_lockout(until), mention=True)
    except Exception as e:  # noqa: BLE001
        logger.warning('締め出しの知らせを送れません: %s', type(e).__name__)


def _decide(cfg, *, runner, http_get, attempt, now, alerts=None) -> dict:
    try:
        if cfg.active_file.exists():
            return _refuse('already_active')
        if failover.lock_held(cfg):
            return _refuse('in_progress')
        # メイン機が動いている・いるかもしれないあいだは、照合も数えもしない（正否が分からず、締め出しも続けられない）
        if http_get(cfg.main_health_url):
            return _refuse('main_up')
        arp = probe_mod.arp_present(runner, cfg, cfg.main_ip)
        if arp is True:
            return _refuse('main_present')
        if arp is None:
            return _refuse('main_unknown')
        verdict = pin.check_pin(cfg.pin_file, _pin_lock_path(cfg), attempt, now,
                                max_failures=cfg.pin_max_failures,
                                lock_minutes=cfg.pin_lock_minutes)
        if verdict == 'lockout':
            _notify_lockout(alerts, now + timedelta(minutes=cfg.pin_lock_minutes))
        if verdict != 'ok':
            # 締め出しを始めた試しも、答えは「暗証番号が違います」（ページの次の表示で締め出しが出る）
            return _refuse({'bad': 'bad_pin', 'lockout': 'bad_pin', 'locked': 'locked',
                            'not_set': 'not_set'}.get(verdict, 'error'))
        if snapshots.latest(cfg) is None:
            return _refuse('no_snapshot')
        res = runner.run(['systemctl', 'start', '--no-block', _UNIT], timeout=30)
    except Exception as e:  # noqa: BLE001 迷ったら始めない（型名だけ記録）
        logger.error('切り替えの依頼を処理できません: %s', type(e).__name__)
        return _refuse('error')
    if res.returncode != 0:
        return _refuse('start_failed')
    return {'accepted': True, 'reason': 'ok'}
