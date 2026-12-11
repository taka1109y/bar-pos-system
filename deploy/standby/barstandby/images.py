"""メニュー画像の差分。手元に無い・変わったものだけ取り、確かめてから uploads_dir へ置く。手元のファイルは消さない。"""
import json
import os
import stat
import time
from dataclasses import dataclass, field

from barstandby.names import safe_name
from barstandby.transport import CALL_TIMEOUT_S, FETCH_TIMEOUT_S, timeout_within


_LIMIT = 2 ** 40


@dataclass
class ImagesOutcome:
    fetched: list[str]
    failed: list[str]
    rejected: list[str]
    deferred: list[str] = field(default_factory=list)  # 締め切りが近くて取りに行かなかったもの（次の回に取る）
    postponed: bool = False  # 締め切りが近くて目録も取りに行かなかった（次の回に取る）


def _is_count(v) -> bool:
    # bool は int の子だが、整数としては扱わない
    # 上限は、乗っ取られたメイン機の巨大な値が utime などで OverflowError になるのを目録の時点で弾くため
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < _LIMIT


def _parse_manifest(stdout: bytes) -> list[dict] | None:
    """壊れた行が1つでもあれば None（目録全体を信用しない）。"""
    out = []
    # splitlines() は U+2028 などでも割れるので、改行だけで分ける
    for raw in stdout.split(b'\n'):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return None
        if (not isinstance(obj, dict) or not isinstance(obj.get('name'), str)
                or not _is_count(obj.get('size')) or not _is_count(obj.get('mtime'))):
            return None
        out.append(obj)
    return out


def _up_to_date(path, size: int, mtime: int) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_size == size and int(st.st_mtime) == mtime


def sync_images(cfg, transport, *, deadline=None, monotonic=time.monotonic) -> ImagesOutcome:
    """deadline（monotonic の値）があれば、目録と各画像の呼び出しの時間切れを締め切りまでの残りに絞り、
    残りが5秒より少なければ取りに行かずに次の回へ回す（毎分の処理の時間切れの前に終えるため）。
    締め切りが無ければ、時間切れは transport の既定のまま。"""
    timeout = timeout_within(CALL_TIMEOUT_S, deadline, monotonic)
    if timeout is None:
        return ImagesOutcome([], [], [], postponed=True)
    res = transport.call('images-manifest', timeout=timeout)
    entries = _parse_manifest(res.stdout) if res.returncode == 0 else None
    if entries is None:
        return ImagesOutcome([], ['images-manifest'], [])

    cfg.incoming_dir.mkdir(parents=True, exist_ok=True)
    cfg.uploads_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cfg.incoming_dir, 0o700)
    # 切り替え後はコンテナの中の別ユーザーが読むので、root の umask に頼らず明示する
    os.chmod(cfg.uploads_dir, 0o755)

    out = ImagesOutcome([], [], [])
    seen = set()
    for e in entries:
        name = e['name']
        if name in seen:
            continue
        seen.add(name)
        if not safe_name(name):
            out.rejected.append(name)
            continue
        final = cfg.uploads_dir / name
        if _up_to_date(final, e['size'], e['mtime']):
            continue
        timeout = timeout_within(FETCH_TIMEOUT_S, deadline, monotonic)
        if timeout is None:
            out.deferred.append(name)
            continue
        part = cfg.incoming_dir / f'{name}.part'
        try:
            fetched = transport.fetch_to_file(f'image {name}', part, timeout=timeout)
            if not fetched.ok:
                part.unlink(missing_ok=True)
                out.failed.append(name)
                continue
            os.chmod(part, 0o644)
            os.replace(part, final)
            os.utime(final, (e['mtime'], e['mtime']))
        except (OSError, OverflowError):
            # 手元の古いファイルはそのまま残し、取りかけだけ消す
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            out.failed.append(name)
            continue
        out.fetched.append(name)
    return out
