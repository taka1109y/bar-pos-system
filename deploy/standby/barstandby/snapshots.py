"""DB の写し（pg_dump -Fc）の名前・一覧・取り込み。中身（LSN）が変わったときだけ取りに行く。"""
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from barstandby.clock import JST

_NAME = re.compile(r'^(\d{8}T\d{6})_([0-9A-Fa-f]+)-([0-9A-Fa-f]+)\.dump$')
_LSN = re.compile(r'^[0-9A-Fa-f]+/[0-9A-Fa-f]+$')
_STALE_PART_SECONDS = 86400


@dataclass
class Snapshot:
    name: str
    path: Path
    taken_at: datetime
    lsn: str


@dataclass
class PullOutcome:
    kind: str  # 'new' | 'unchanged' | 'failed'
    name: str | None = None
    reason: str | None = None


def snapshot_name(taken_at: datetime, lsn: str) -> str:
    return f'{taken_at.astimezone(JST):%Y%m%dT%H%M%S}_{lsn.replace("/", "-")}.dump'


def parse_snapshot_name(name: str) -> tuple[datetime, str] | None:
    m = _NAME.match(name)
    if not m:
        return None
    try:
        taken = datetime.strptime(m.group(1), '%Y%m%dT%H%M%S').replace(tzinfo=JST)
    except ValueError:
        return None
    return taken, f'{m.group(2)}/{m.group(3)}'


def list_snapshots(cfg) -> list[Snapshot]:
    d = cfg.snapshots_dir
    if not d.is_dir():
        return []
    out = []
    for p in d.iterdir():
        parsed = parse_snapshot_name(p.name)
        if parsed and p.is_file():
            out.append(Snapshot(p.name, p, parsed[0], parsed[1]))
    out.sort(key=lambda s: (s.taken_at, s.name))
    return out


def latest(cfg) -> Snapshot | None:
    snaps = list_snapshots(cfg)
    return snaps[-1] if snaps else None


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _clean_stale_parts(cfg, now: datetime) -> None:
    """1日より古い .part は、中断の取り残しなので消す。"""
    for p in cfg.incoming_dir.glob('*.part'):
        try:
            if now.timestamp() - p.stat().st_mtime > _STALE_PART_SECONDS:
                p.unlink()
        except OSError:
            pass


def pull_db(cfg, transport, now: datetime) -> PullOutcome:
    cfg.incoming_dir.mkdir(parents=True, exist_ok=True)
    cfg.snapshots_dir.mkdir(parents=True, exist_ok=True)
    # 写しは売上・顧客名を含む。mkdir の mode は既存や親には効かないので毎回締める
    os.chmod(cfg.incoming_dir, 0o700)
    os.chmod(cfg.snapshots_dir, 0o700)
    try:
        return _pull(cfg, transport, now)
    finally:
        # 成功・変化なし・失敗のどれでも掃除する
        _clean_stale_parts(cfg, now)


def _pull(cfg, transport, now: datetime) -> PullOutcome:
    res = transport.call('lsn')
    if res.returncode != 0:
        return PullOutcome('failed', reason=f'lsn:exit:{res.returncode}')
    lsn = res.stdout.decode('utf-8', 'replace').strip()
    if not _LSN.match(lsn):
        return PullOutcome('failed', reason='lsn:bad-output')

    last = latest(cfg)
    if last is not None and last.lsn == lsn:
        return PullOutcome('unchanged')

    # 名前は取得前の LSN ではなく、受け取った写しの LSN で付ける（取得中に進んでいてもずれない）
    part = cfg.incoming_dir / f'{snapshot_name(now, lsn)}.part'
    try:
        fetched = transport.fetch_to_file('db', part)
    except OSError:
        part.unlink(missing_ok=True)
        return PullOutcome('failed', reason='disk')
    if not fetched.ok:
        part.unlink(missing_ok=True)
        return PullOutcome('failed', reason=fetched.reason)

    name = snapshot_name(now, fetched.lsn or lsn)
    final = cfg.snapshots_dir / name
    try:
        # 停電で中身の無い写しが正式名で残らないよう、中身を確実に書いてから名前を変える
        fd = os.open(part, os.O_RDONLY)
        try:
            os.fchmod(fd, 0o600)  # 運び方がどう書いても、正式名の写しは自分だけが読める
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(part, final)
        _fsync_dir(cfg.snapshots_dir)
    except OSError:
        part.unlink(missing_ok=True)
        return PullOutcome('failed', reason='disk')
    return PullOutcome('new', name)
