"""切り替えページの Web サーバ（権限の無いユーザー barstandby で動く）。

状態の確認も切り替えの依頼も、root の補助コマンドを呼んで行う（この側は何も変えられない）。
暗証番号は標準入力でだけ渡し、ログにも出さない。
"""
import json
import logging
import re
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from barstandby import clock, failover
from barstandby.runner import Runner

logger = logging.getLogger('barstandby.web')

_PAGE = Path(__file__).with_name('page.html')
_CACHE_SECONDS = 2
_PROBE_TIMEOUT = 30
_FAILOVER_TIMEOUT = 60
_MAX_BODY = 256
_PIN_RE = re.compile(r'[0-9]{1,16}')
_LEN_RE = re.compile(r'[0-9]{1,9}')

_MSG = {
    'active': '予備機で営業中です（切り替え {hm}）',
    'running': '切り替えています…（ほかの画面は触らずに待ってください）',
    'no_snapshot': '写しがありません。切り替えできません。オーナーに連絡してください',
    'main_up': 'メイン機は動いています。切り替えは不要です',
    'unknown': 'メイン機の状態を確かめられません。オーナーに連絡してください',
    'unplug': 'メイン機の電源を抜いてください',
    'locked': '暗証番号を続けて間違えたため、{hm} まで押せません',
    'ready': 'メイン機の電源が抜けていることを確かめてから押してください',
}
_STEP_LABELS = dict(failover.STEPS)


def _parse(s):
    try:
        return clock.parse_iso(s) if isinstance(s, str) else None
    except ValueError:
        return None


def _key(st, now):
    if st.get('mode') == 'active':
        return 'active'
    # 進み具合が running でも、印（lock）が無ければ途中で止まったもの
    if st.get('failover_running') is True:
        return 'running'
    if not st.get('snapshot'):
        return 'no_snapshot'
    main = st.get('main') or {}
    if main.get('http_ok'):
        return 'main_up'
    if main.get('arp_present') is None:
        return 'unknown'
    if main.get('arp_present'):
        return 'unplug'
    until = _parse(st.get('pin_locked_until'))
    if until is not None and until > now:
        return 'locked'
    return 'ready'


def _lock_hm(until):
    # 秒があれば分を切り上げる（表示の時刻に押せば必ず解けているように）
    if until.second or until.microsecond:
        until = until.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return clock.hm(until)


def _failed_label(prog, running_unlocked):
    steps = prog.get('steps') if isinstance(prog.get('steps'), list) else []
    label = None
    if running_unlocked:
        for s in steps:
            if isinstance(s, dict) and s.get('status') == 'running':
                label = s.get('label')
                break
        if label is None:
            for s in steps:
                if isinstance(s, dict) and s.get('status') == 'pending':
                    label = s.get('label')
                    break
    else:
        label = _STEP_LABELS.get(prog.get('error'))
    return label or '手順は不明'


def _warnings(st, now, stale_minutes):
    out = []
    a = st.get('standby_commit')
    ms = st.get('main_status')
    b = ms.get('commit') if isinstance(ms, dict) else None
    if isinstance(a, str) and isinstance(b, str) and a != b:
        out.append('予備機のアプリの版がメイン機と違います（切り替えはできます。あとでオーナーに知らせてください）')
    last = _parse(st.get('last_pull_ok_at'))
    if last is not None:
        minutes = max(0, int((now - last).total_seconds() // 60))
        if minutes >= stale_minutes:
            out.append(f'写し取りが {minutes} 分間できていません（最新の写しより後の変更は入っていません）')
    prog = st.get('failover')
    if isinstance(prog, dict):
        if prog.get('state') == 'failed':
            out.append(f'前回の切り替えは失敗しました（{_failed_label(prog, False)}）。オーナーに連絡してください')
        elif prog.get('state') == 'running' and st.get('failover_running') is not True:
            out.append(f'前回の切り替えは失敗しました（{_failed_label(prog, True)}）。オーナーに連絡してください')
    return out


def _after(st, key):
    prog = st.get('failover') if isinstance(st.get('failover'), dict) else {}
    done = key == 'active'
    lines = ['レジ画面を開き直してください'] if done else []
    active = st.get('active') if isinstance(st.get('active'), dict) else {}
    snap = prog.get('snapshot') if isinstance(prog.get('snapshot'), dict) else {}
    taken = _parse(active.get('snapshot_taken_at')) or _parse(snap.get('taken_at'))
    if taken is not None:
        lines.append(f'写しの時刻 {clock.md_hms(taken)}（この時刻より後の注文・会計は入っていない可能性があります）')
    tables = [{'name': t.get('name'), 'guests': t.get('guest_count'), 'total': t.get('total'),
               'last_order': t.get('last_order')}
              for t in (prog.get('open_tables') or []) if isinstance(t, dict)]
    steps = [{'label': s.get('label'), 'status': s.get('status'), 'at': s.get('at')}
             for s in (prog.get('steps') or []) if isinstance(s, dict)]
    return {'done': done, 'lines': lines, 'tables': tables, 'steps': steps}


def page_state(status, now, stale_minutes: int) -> dict:
    if not isinstance(status, dict):
        return {'key': 'unknown', 'message': _MSG['unknown'], 'button': False,
                'snapshot_line': None, 'warnings': [], 'after': None}
    key = _key(status, now)
    hm = '--:--'
    if key == 'active':
        since = _parse((status.get('active') or {}).get('since')
                       if isinstance(status.get('active'), dict) else None)
        hm = clock.hm(since) if since else '--:--'
    elif key == 'locked':
        hm = _lock_hm(_parse(status['pin_locked_until']))
    snap_line = None
    snap = status.get('snapshot') if key not in ('active', 'running') else None  # 写し取りは止まっている
    taken = _parse(snap.get('taken_at')) if isinstance(snap, dict) else None
    if taken is not None:
        n = max(0, int((now - taken).total_seconds() // 60))
        snap_line = f'最新の写し {clock.md_hms(taken)}（{n} 分前・1分おきに確認中）'
    quiet = key in ('active', 'running')
    return {
        'key': key,
        'message': _MSG[key].format(hm=hm),
        'button': key == 'ready',
        'snapshot_line': snap_line,
        'warnings': [] if quiet else _warnings(status, now, stale_minutes),
        'after': _after(status, key) if quiet else None,
    }


def root_argv(cfg, sub: str) -> list:
    base = ['sudo', '-n', str(cfg.root_helper)] if cfg.web_use_sudo else [str(cfg.root_helper)]
    return base + [sub]


class _Service:
    """root-probe を1本だけ走らせ、結果を2秒控える。切り替えの依頼は1つずつ。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.runner = Runner()
        self.cond = threading.Condition()
        self.running = False
        self.generation = 0
        self.last = None
        self.cache = None  # (応答, 期限)
        self.epoch = 0
        self.post_lock = threading.Lock()

    def _probe(self):
        res = self.runner.run(root_argv(self.cfg, 'root-probe'), timeout=_PROBE_TIMEOUT, input=b'')
        status = None
        if res.returncode == 0:
            try:
                data = json.loads(res.stdout.decode('utf-8'))
                status = data if isinstance(data, dict) else None
            except ValueError:  # UnicodeDecodeError・JSONDecodeError
                status = None
        # 生の状態（締め出しの時刻・写しの名前・版など）は LAN に返さない。ページは page だけを使い、
        # 細かい状態は予備機の上で `sudo bar-pos-standby status` を見る
        return {'page': page_state(status, clock.now(), self.cfg.pull_stale_minutes)}

    def get_status(self):
        with self.cond:
            if self.cache and time.monotonic() < self.cache[1]:
                return self.cache[0]
            if self.running:
                gen = self.generation
                while self.generation == gen:
                    self.cond.wait()
                return self.last  # 走っていた1本の結果をそのまま返す
            self.running = True
            epoch = self.epoch
        result = None
        try:
            result = self._probe()
        except Exception as e:  # noqa: BLE001 落ちずに「不明」と答える
            logger.error('状態の確認で例外: %s', type(e).__name__)
            result = {'page': page_state(None, clock.now(), self.cfg.pull_stale_minutes)}
        finally:
            with self.cond:
                self.running = False
                self.generation += 1
                self.last = result
                # 途中で切り替えの依頼があったら、古い結果は控えない
                if result is not None and epoch == self.epoch:
                    self.cache = (result, time.monotonic() + _CACHE_SECONDS)
                self.cond.notify_all()
        return result

    def failover(self, pin):
        with self.post_lock:
            res = self.runner.run(root_argv(self.cfg, 'root-failover'), timeout=_FAILOVER_TIMEOUT,
                                  input=(pin + '\n').encode())
            out = None
            if res.returncode == 0:
                try:
                    data = json.loads(res.stdout.decode('utf-8'))
                    if (isinstance(data, dict) and isinstance(data.get('accepted'), bool)
                            and isinstance(data.get('reason'), str)):
                        out = {'accepted': data['accepted'], 'reason': data['reason']}
                except ValueError:
                    out = None
            with self.cond:
                self.cache = None
                self.epoch += 1
            if out is None:
                logger.error('切り替えの依頼の結果を読めません（exit %s）', res.returncode)
                return 502, {'accepted': False, 'reason': 'error'}
            logger.info('切り替えの依頼の結果: %s', out['reason'])
            return 200, out


def _handler(service, page_bytes):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'bar-pos-standby'
        sys_version = ''
        timeout = 10  # 遅い相手で手が埋まらないように

        def version_string(self):
            # 既定は末尾に空白が付くので、名前だけを返す
            return self.server_version

        def end_headers(self):
            # エラー応答を含む全部の応答に付ける
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Frame-Options', 'DENY')
            self.send_header('Content-Security-Policy',
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'")
            super().end_headers()

        def log_message(self, format, *args):  # noqa: A002 2秒ごとの GET で journal が埋まるので黙らせる
            pass

        def _send(self, code, body: bytes, ctype):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'),
                       'application/json; charset=utf-8')

        def _error(self, code):
            # 本文を読まずに返すので、つなぎは続けない
            self.close_connection = True
            self._json(code, {'error': code})

        def _path(self):
            return self.path.split('?', 1)[0]

        def do_GET(self):
            path = self._path()
            if path == '/':
                self._send(200, page_bytes, 'text/html; charset=utf-8')
            elif path == '/api/status':
                self._json(200, service.get_status())
            else:
                self._error(404)

        def do_POST(self):
            if self._path() != '/api/failover':
                self._error(404)
                return
            ctype = (self.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
            if ctype != 'application/json':
                self._error(415)
                return
            length = (self.headers.get('Content-Length') or '').strip()
            if not _LEN_RE.fullmatch(length):
                self._error(400)
                return
            if int(length) > _MAX_BODY:
                self._error(413)
                return
            raw = self.rfile.read(int(length))
            try:
                data = json.loads(raw.decode('utf-8'))
            except ValueError:
                data = None
            pin = data.get('pin') if isinstance(data, dict) and set(data) == {'pin'} else None
            if not isinstance(pin, str) or not _PIN_RE.fullmatch(pin):
                self._json(400, {'error': 400})
                return
            code, out = service.failover(pin)
            self._json(code, out)

    return Handler


def make_server(cfg, host: str, port: int) -> ThreadingHTTPServer:
    service = _Service(cfg)
    srv = ThreadingHTTPServer((host, port), _handler(service, _PAGE.read_bytes()))
    srv.daemon_threads = True
    return srv
