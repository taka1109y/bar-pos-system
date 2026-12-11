"""メイン機の写し出しスクリプトを呼ぶ道（SSH／開発機での直接実行）と、受け取ったものの確かめ。"""
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from barstandby.runner import Result

_TRAILER = re.compile(
    r'^BARPOS-EXPORT-OK sha256=([0-9a-fA-F]{64}) bytes=(\d+)(?: lsn=([0-9A-Fa-f]+/[0-9A-Fa-f]+))?$')

# 呼び出しの時間切れの既定（秒）。call は短い答え、fetch_to_file はファイルを受け取る
CALL_TIMEOUT_S = 20
FETCH_TIMEOUT_S = 50
# 締め切りまでの残りがこの秒数より少なければ呼ばない（呼んでもすぐ時間切れになる。次の回にする）
MIN_LEFT_S = 5


def timeout_within(default: int, deadline, monotonic) -> int | None:
    """締め切り（monotonic の値）までに終わる呼び出しの時間切れ（秒）。締め切りが無ければ default のまま。
    既定より長くはしない。残りが MIN_LEFT_S 秒より少なければ None（呼ばずに次の回へ）。"""
    if deadline is None:
        return default
    left = deadline - monotonic()
    if left < MIN_LEFT_S:
        return None
    return min(default, int(left))  # 切り捨て（締め切りを越えない）


@dataclass
class Fetched:
    ok: bool
    reason: str | None
    sha256: str | None = None
    nbytes: int | None = None
    lsn: str | None = None


def parse_trailer(stderr: bytes) -> dict | None:
    """stderr の最後の空でない行が完了の印のときだけ、中身を返す。"""
    lines = [ln for ln in stderr.decode('utf-8', 'replace').splitlines() if ln.strip()]
    if not lines:
        return None
    m = _TRAILER.match(lines[-1].strip())
    if not m:
        return None
    return {'sha256': m.group(1), 'bytes': int(m.group(2)), 'lsn': m.group(3)}


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def verify(result: Result, dest: Path) -> Fetched:
    """終了コード → 最終行 → 大きさ → sha256 の順に確かめ、最初にダメだったものを返す。"""
    if result.returncode != 0:
        return Fetched(False, f'exit:{result.returncode}')
    t = parse_trailer(result.stderr)
    if t is None:
        return Fetched(False, 'no-trailer')
    dest = Path(dest)
    try:
        size = dest.stat().st_size
        if size != t['bytes']:
            return Fetched(False, 'size')
        digest = _sha256_of(dest)
    except OSError:
        return Fetched(False, 'disk')
    if digest.lower() != t['sha256'].lower():
        return Fetched(False, 'hash')
    return Fetched(True, None, digest, size, t['lsn'])


class _Base:
    def __init__(self, cfg, runner):
        self.cfg = cfg
        self.runner = runner

    def argv(self, command: str) -> list[str]:
        raise NotImplementedError

    def _env(self):
        return None

    def call(self, command: str, timeout: int = CALL_TIMEOUT_S) -> Result:
        return self.runner.run(self.argv(command), timeout=timeout, env=self._env())

    def fetch_to_file(self, command: str, dest: Path, timeout: int = FETCH_TIMEOUT_S) -> Fetched:
        dest = Path(dest)
        try:
            res = self.runner.run_to_file(self.argv(command), dest, timeout=timeout, env=self._env())
        except OSError:
            # 書き込み先の不具合（ディスクが一杯など）。中途半端なファイルは残さない
            dest.unlink(missing_ok=True)
            return Fetched(False, 'disk')
        fetched = verify(res, dest)
        if not fetched.ok:
            dest.unlink(missing_ok=True)
        return fetched


class SshTransport(_Base):
    def argv(self, command: str) -> list[str]:
        c = self.cfg
        return ['ssh', '-i', str(c.ssh_key), '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
                '-o', 'StrictHostKeyChecking=yes', '-o', f'UserKnownHostsFile={c.known_hosts}',
                '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                f'{c.ssh_user}@{c.main_ip}', command]


class LocalTransport(_Base):
    """開発機で、ssh を介さず写し出しスクリプトを直接走らせる（試験用）。"""

    def __init__(self, cfg, runner, settings_path: Path | None = None):
        super().__init__(cfg, runner)
        self.settings_path = settings_path

    def argv(self, command: str) -> list[str]:
        return [sys.executable, str(self.cfg.export_script), command]

    def _env(self):
        if self.settings_path is None:
            return None
        return {'BARPOS_EXPORT_SETTINGS': str(self.settings_path)}
