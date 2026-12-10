"""外部コマンドの実行。時間切れは 124、コマンドが無ければ 127 を返す（例外にしない）。"""
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Result:
    returncode: int
    stdout: bytes
    stderr: bytes


def _environ(env, clean_env=False):
    # env は今の環境変数に足す・上書きする分（PATH などを失わないため）
    if env is None:
        return None
    # clean_env のときは渡した env だけで動かす（秘密を扱う子へ余計な環境変数を渡さないため）
    if clean_env:
        return dict(env)
    merged = dict(os.environ)
    merged.update(env)
    return merged


class Runner:
    def run(self, argv, *, timeout, input=None, stdin_path=None, env=None,
            clean_env: bool = False) -> Result:
        stdin_f = open(stdin_path, 'rb') if stdin_path is not None else None
        try:
            p = subprocess.run(
                [str(a) for a in argv], capture_output=True, timeout=timeout,
                input=None if stdin_f else input, stdin=stdin_f, env=_environ(env, clean_env))
            return Result(p.returncode, p.stdout or b'', p.stderr or b'')
        except subprocess.TimeoutExpired as e:
            return Result(124, e.stdout or b'', e.stderr or b'')
        except FileNotFoundError as e:
            return Result(127, b'', str(e).encode())
        finally:
            if stdin_f:
                stdin_f.close()

    def run_to_file(self, argv, dest: Path, *, timeout, env=None) -> Result:
        """stdout をファイルへ、stderr は受け取る。"""
        try:
            # DB 丸ごとの写しが入るので、作った時点から自分だけが読める権限にする
            # （既にあるファイルは O_TRUNC でも権限が変わらないので fchmod で締める）
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'wb') as out:
                p = subprocess.run([str(a) for a in argv], stdout=out, stderr=subprocess.PIPE,
                                   timeout=timeout, env=_environ(env))
            return Result(p.returncode, b'', p.stderr or b'')
        except subprocess.TimeoutExpired as e:
            return Result(124, b'', e.stderr or b'')
        except FileNotFoundError as e:
            return Result(127, b'', str(e).encode())
