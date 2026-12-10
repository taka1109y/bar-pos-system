"""同じ知らせを送りすぎない仕組み。

状態は path の JSON {"paused_until": iso|null, "alerts": {key: {"since": iso, "last_sent_at": iso|null}}}。
毎分の処理と pause コマンドは別のプロセスで同時に書くので、呼ぶたびに読み直し、
読み・変え・書き（送信を含む）を flock で包む（包まないと一時停止が消えてデプロイ中に誤報が出る）。
"""
import fcntl
import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from . import clock, state


class AlertBook:
    def __init__(self, path: Path, send: Callable[[str], bool], mention: str = ''):
        self.path = Path(path)
        self.send = send
        self.mention = mention
        self._lock_path = Path(str(self.path) + '.lock')

    # --- 内部 ---
    @contextmanager
    def _locked(self):
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._lock_path, os.O_RDWR | os.O_CREAT, 0o640)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # 閉じるとロックも外れる

    def _load(self) -> dict:
        data = state.read_json(self.path, None)
        if not isinstance(data, dict):
            data = {}
        if not isinstance(data.get('alerts'), dict):
            data['alerts'] = {}
        data.setdefault('paused_until', None)
        return data

    @staticmethod
    def _is_paused(data: dict, now: datetime) -> bool:
        until = data.get('paused_until')
        return bool(until) and now < clock.parse_iso(until)

    def _text(self, message: str, mention: bool) -> str:
        return f'{self.mention} {message}' if mention and self.mention else message

    # --- 読むだけ（ロックなし） ---
    def is_active(self, key: str) -> bool:
        return key in self._load()['alerts']

    def paused(self, now: datetime) -> bool:
        return self._is_paused(self._load(), now)

    # --- 変える ---
    def pause(self, until: datetime) -> None:
        with self._locked():
            data = self._load()
            data['paused_until'] = clock.iso(until)
            state.write_json(self.path, data)

    def resume(self) -> None:
        with self._locked():
            data = self._load()
            data['paused_until'] = None
            state.write_json(self.path, data)

    def fire(self, key: str, message: str, now: datetime, *, mention: bool = False,
             remind_every: Optional[timedelta] = None, remind_message: Optional[str] = None,
             silent_first: bool = False) -> bool:
        with self._locked():
            data = self._load()
            alerts = data['alerts']
            paused = self._is_paused(data, now)
            entry = alerts.get(key)
            text = None
            if entry is None:
                entry = alerts[key] = {'since': clock.iso(now), 'last_sent_at': None}
                if silent_first:
                    entry['last_sent_at'] = clock.iso(now)
                elif not paused:
                    text = message
            elif entry.get('last_sent_at') is None:
                # 始まりの文がまだ届いていないので送り直す
                if not paused:
                    text = message
            elif remind_every is not None and now - clock.parse_iso(entry['last_sent_at']) >= remind_every:
                if not paused:
                    text = remind_message if remind_message is not None else message
            sent = False
            if text is not None:
                sent = self.send(self._text(text, mention))
                if sent:
                    entry['last_sent_at'] = clock.iso(now)
            state.write_json(self.path, data)
            return sent

    def clear(self, key: str, now: datetime, message: Optional[str] = None) -> bool:
        with self._locked():
            data = self._load()
            entry = data['alerts'].get(key)
            if entry is None:
                return False
            # 始まりの文が届いていない・一時停止中は、「戻りました」だけが届いて混乱しないよう黙って消す
            if message is None or self._is_paused(data, now) or entry.get('last_sent_at') is None:
                del data['alerts'][key]
                state.write_json(self.path, data)
                return False
            sent = self.send(message)
            if sent:
                del data['alerts'][key]
                state.write_json(self.path, data)
            return sent

    def send_now(self, message: str, *, mention: bool = False) -> bool:
        # 切り替えの完了・失敗用。一時停止に関係なく送り、状態は書かない
        return self.send(self._text(message, mention))
