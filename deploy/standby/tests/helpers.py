"""テストの道具。偽の外部コマンド実行・設定の作成・JST の時刻。"""
import dataclasses
from datetime import datetime
from pathlib import Path

from barstandby.clock import JST
from barstandby.config import Config, load_config
from barstandby.runner import Result


def at(y, m, d, H, M, S=0) -> datetime:
    return datetime(y, m, d, H, M, S, tzinfo=JST)


def make_config(tmp: Path, **overrides) -> Config:
    """tmp の下に data_dir・run_dir を置く設定を書いて読む。上書きは Config のフィールド名で受ける。"""
    tmp = Path(tmp)
    conf = tmp / 'standby.conf'
    conf.write_text(
        '[main]\nip = MAIN_IP\nssh_user = <export-user>\n'
        f'[standby]\nip = STANDBY_IP\ndata_dir = {tmp / "data"}\nrun_dir = {tmp / "run"}\n')
    c = load_config(conf)
    names = {f.name for f in dataclasses.fields(Config)}
    unknown = set(overrides) - names
    if unknown:
        raise TypeError(f'知らない設定名: {sorted(unknown)}')
    return dataclasses.replace(c, **overrides)


class FakeRunner:
    """Runner の代わり。rules は [(argv の先頭, Result か callable(argv, kwargs)->Result)]。"""

    def __init__(self, rules):
        self.rules = [(list(prefix), reply) for prefix, reply in rules]
        self.calls: list[list[str]] = []
        self.kwargs: list[dict] = []

    def _answer(self, argv, kwargs):
        argv = list(argv)
        self.calls.append(argv)
        self.kwargs.append(kwargs)
        best = None
        for prefix, reply in self.rules:
            if argv[:len(prefix)] == prefix and (best is None or len(prefix) > len(best[0])):
                best = (prefix, reply)
        if best is None:
            raise AssertionError(f'想定外のコマンド: {argv}')
        reply = best[1]
        return reply(argv, kwargs) if callable(reply) else reply

    def run(self, argv, *, timeout, input=None, stdin_path=None, env=None) -> Result:
        return self._answer(argv, dict(timeout=timeout, input=input, stdin_path=stdin_path, env=env))

    def run_to_file(self, argv, dest, *, timeout, env=None) -> Result:
        res = self._answer(argv, dict(dest=dest, timeout=timeout, env=env))
        Path(dest).write_bytes(res.stdout)
        return res
