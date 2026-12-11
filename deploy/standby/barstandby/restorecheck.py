"""最新の写しを確認用 DB に実際に戻し、切り替えのときに戻せることを確かめる（毎時）。"""
from dataclasses import dataclass

from barstandby import clock, db, messages, snapshots, state
from barstandby.config import ConfigError, check_safe_names

ALERT_KEY = 'restore_check_failed'


@dataclass
class CheckOutcome:
    kind: str  # 'ok' | 'failed' | 'skipped'
    name: str | None = None
    counts: dict | None = None
    reason: str | None = None


def _check(cfg, runner, snap) -> CheckOutcome:
    # DB を触る前に。設定の読み込みでも弾くが、そこを通らない呼び方でも本番の DB・管理者には触らない
    try:
        check_safe_names(cfg)
    except ConfigError:
        return CheckOutcome('failed', snap.name, reason='unsafe_names')
    role = cfg.check_role
    try:
        db.ensure_role(runner, cfg, role)
    except (db.DbError, OSError, ValueError):
        return CheckOutcome('failed', snap.name, reason='role')
    try:
        db.recreate_database(runner, cfg, cfg.check_db_name, owner=role)
    except (db.DbError, OSError, ValueError):
        return CheckOutcome('failed', snap.name, reason='recreate')
    try:
        res = db.restore_dump(runner, cfg, snap.path, cfg.check_db_name, user=role)
    except OSError:
        return CheckOutcome('failed', snap.name, reason='restore:exit:-1')
    if res.returncode != 0:
        return CheckOutcome('failed', snap.name, reason=f'restore:exit:{res.returncode}')
    try:
        counts = db.table_counts(runner, cfg, cfg.check_db_name, user=role)
    except (db.DbError, OSError):
        return CheckOutcome('failed', snap.name, reason='counts')
    if counts['tables'] < 1 or counts['system_settings'] < 1:
        return CheckOutcome('failed', snap.name, counts=counts, reason='empty')
    return CheckOutcome('ok', snap.name, counts=counts)


def run_restore_check(cfg, runner, alerts, now) -> CheckOutcome:
    # 本番中（予備機で営業中）は、営業中の postgres の上で戻さない。確認そのものが WAL を進めて毎時の写しと戻し直しが続き、
    # 空きが少ないと営業中の DB の書き込み先が足りなくなりうるため。何も呼ばず、知らせも記録も変えない（店の外へのバックアップは続く）
    if cfg.active_file.exists():
        return CheckOutcome('skipped', reason='active')
    snap = snapshots.latest(cfg)
    if snap is None:
        return CheckOutcome('skipped', reason='no-snapshot')
    path = cfg.state_dir / 'restorecheck.json'
    last = state.read_json(path, {})
    # 前回が失敗なら同じ写しでも確かめ直す（一時的な失敗の知らせが、新しい写しの来ない日に残り続けないように）
    if last.get('last_checked_name') == snap.name and last.get('last_result') == 'ok':
        return CheckOutcome('skipped', snap.name, reason='already-checked')
    outcome = _check(cfg, runner, snap)
    state.write_json(path, {
        'last_checked_name': snap.name, 'last_checked_at': clock.iso(now),
        'last_result': outcome.kind, 'counts': outcome.counts})
    if outcome.kind == 'ok':
        alerts.clear(ALERT_KEY, now, messages.restore_check_ok())
    else:
        alerts.fire(ALERT_KEY, messages.restore_check_failed(now), now)
    return outcome
