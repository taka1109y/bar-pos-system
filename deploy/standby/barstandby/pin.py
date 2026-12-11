"""切り替えの暗証番号。保存はハッシュだけ、照合は続けて間違えたらしばらく受け付けない。

照合は切り替えの依頼ごとに別のプロセスで走るので、失敗の数は lock_path の JSON
{"failures": int, "locked_until": iso|null} に残す。暗証番号そのものはどこにも書かず、例外にも出さない。
"""
import fcntl
import hashlib
import hmac
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from . import clock, state

PIN_RE = r'^[0-9]{4,8}$'
ITERATIONS = 200_000
ALGO = 'pbkdf2_sha256'


def _well_formed(pin: str) -> bool:
    # re.match だと末尾の改行（'1234\n'）が通るので fullmatch を使う
    return isinstance(pin, str) and re.fullmatch(PIN_RE, pin) is not None


def _hash(pin: str, salt: bytes, iterations: int) -> str:
    return hashlib.pbkdf2_hmac('sha256', pin.encode('utf-8'), salt, iterations).hex()


def set_pin(path: Path, pin: str) -> None:
    if not _well_formed(pin):
        raise ValueError('暗証番号は 4〜8 桁の数字にしてください')
    salt = secrets.token_bytes(16)
    state.write_json(Path(path), {
        'algo': ALGO,
        'iterations': ITERATIONS,
        'salt': salt.hex(),
        'hash': _hash(pin, salt, ITERATIONS),
    }, mode=0o600)


@contextmanager
def _locked(lock_path: Path):
    lock_file = Path(str(lock_path) + '.lock')
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # 閉じるとロックも外れる


def _read_lock(lock_path: Path) -> dict:
    data = state.read_json(lock_path, None)
    if not isinstance(data, dict):
        data = {}
    failures = data.get('failures')
    return {
        'failures': failures if isinstance(failures, int) and failures >= 0 else 0,
        'locked_until': data.get('locked_until'),
    }


def _until(rec: dict) -> Optional[datetime]:
    try:
        return clock.parse_iso(rec['locked_until']) if rec.get('locked_until') else None
    except (ValueError, TypeError):
        return None


def locked_until(lock_path: Path, now: datetime) -> Optional[datetime]:
    """ロック中ならその解ける時刻、それ以外は None。読むだけ。"""
    until = _until(_read_lock(Path(lock_path)))
    return until if until is not None and now < until else None


def _stored(pin_path: Path) -> Optional[dict]:
    data = state.read_json(Path(pin_path), None)
    try:
        if (isinstance(data, dict) and data.get('algo') == ALGO
                and isinstance(data.get('iterations'), int) and data['iterations'] > 0):
            bytes.fromhex(data['salt'])
            bytes.fromhex(data['hash'])
            return data
    except (KeyError, ValueError, TypeError):
        pass
    return None


def is_set(pin_path: Path) -> bool:
    """暗証番号が保存されているか。check_pin が 'not_set' を返さない条件と同じ（数えない）。"""
    return _stored(Path(pin_path)) is not None


def check_pin(pin_path: Path, lock_path: Path, attempt: str, now: datetime, *,
              max_failures: int, lock_minutes: int) -> str:
    """'ok' | 'bad' | 'lockout' | 'locked' | 'not_set'。ロック中は照合も数えもしない。

    'lockout' は、この試しで失敗が上限に達して締め出しを始めた（照合は失敗）。知らせに使う。
    """
    lock_path = Path(lock_path)
    # 同時に何度も試されても数え漏れないよう、読み・変え・書きを1つのロックで包む
    with _locked(lock_path):
        rec = _read_lock(lock_path)
        until = _until(rec)
        if until is not None and now < until:
            return 'locked'
        stored = _stored(pin_path)
        if stored is None:
            return 'not_set'
        good = False
        if _well_formed(attempt):
            calc = _hash(attempt, bytes.fromhex(stored['salt']), stored['iterations'])
            good = hmac.compare_digest(calc, stored['hash'])
        if good:
            rec = {'failures': 0, 'locked_until': None}
            result = 'ok'
        else:
            failures = rec['failures'] + 1
            if failures >= max_failures:
                rec = {'failures': 0, 'locked_until': clock.iso(now + timedelta(minutes=lock_minutes))}
                result = 'lockout'
            else:
                rec = {'failures': failures, 'locked_until': None}
                result = 'bad'
        state.write_json(lock_path, rec, mode=0o600)
        return result
