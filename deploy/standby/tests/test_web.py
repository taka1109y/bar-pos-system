import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from barstandby import web
from tests.helpers import at, make_config

FAKE = Path(__file__).parent / 'fakes' / 'fake_root_helper.py'
NOW = at(2026, 12, 10, 21, 8)
SHA_A = 'a' * 40
SHA_B = 'b' * 40


def status(**over):
    base = {
        'mode': 'standby',
        'main': {'http_ok': False, 'arp_present': False},
        'snapshot': {'name': 'n', 'taken_at': '2026-12-10T21:05:42+09:00'},
        'last_pull_ok_at': '2026-12-10T21:07:30+09:00',
        'standby_commit': SHA_A,
        'main_status': {'commit': SHA_A, 'pg_version_num': 160014, 'disk_free_pct': 50},
        'failover': None,
        'failover_running': False,
        'pin_locked_until': None,
        'active': None,
    }
    base.update(over)
    return base


def page(**over):
    return web.page_state(status(**over), NOW, 5)


PROGRESS_DONE = {
    'state': 'done', 'started_at': '2026-12-10T21:06:00+09:00',
    'finished_at': '2026-12-10T21:06:40+09:00', 'error': None,
    'steps': [{'key': 'safety', 'label': 'メイン機がいないことを確かめる', 'status': 'ok',
               'at': '2026-12-10T21:06:01+09:00'},
              {'key': 'notify', 'label': 'Discord に知らせる', 'status': 'ok',
               'at': '2026-12-10T21:06:40+09:00'}],
    'snapshot': {'name': 'n', 'taken_at': '2026-12-10T21:05:42+09:00'},
    'open_tables': [{'id': 1, 'name': 'カウンター1', 'guest_count': 2, 'total': 12345,
                     'last_order': '20:58'}],
}


class PageStateTest(unittest.TestCase):
    def test_main_up(self):
        p = page(main={'http_ok': True, 'arp_present': None})
        self.assertEqual(p['key'], 'main_up')
        self.assertFalse(p['button'])
        self.assertEqual(p['message'], 'メイン機は動いています。切り替えは不要です')

    def test_unplug(self):
        p = page(main={'http_ok': False, 'arp_present': True})
        self.assertEqual((p['key'], p['button']), ('unplug', False))
        self.assertEqual(p['message'], 'メイン機の電源を抜いてください')

    def test_ready(self):
        p = page()
        self.assertEqual((p['key'], p['button']), ('ready', True))
        self.assertEqual(p['message'], 'メイン機の電源が抜けていることを確かめてから押してください')
        self.assertIsNone(p['after'])
        self.assertEqual(p['warnings'], [])

    def test_unknown(self):
        p = page(main={'http_ok': False, 'arp_present': None})
        self.assertEqual((p['key'], p['button']), ('unknown', False))
        self.assertEqual(p['message'], 'メイン機の状態を確かめられません。オーナーに連絡してください')

    def test_probe_failed_is_unknown(self):
        p = web.page_state(None, NOW, 5)
        self.assertEqual((p['key'], p['button'], p['snapshot_line'], p['warnings'], p['after']),
                         ('unknown', False, None, [], None))

    def test_active(self):
        p = page(mode='active', active={'since': '2026-12-10T21:06:00+09:00'},
                 failover=PROGRESS_DONE)
        self.assertEqual(p['key'], 'active')
        self.assertEqual(p['message'], '予備機で営業中です（切り替え 21:06）')
        self.assertFalse(p['button'])
        self.assertIsNotNone(p['after'])
        self.assertIsNone(p['snapshot_line'])  # 写し取りは止まっているので「確認中」とは出さない

    def test_active_without_since(self):
        p = page(mode='active', active=None)
        self.assertEqual(p['message'], '予備機で営業中です（切り替え --:--）')

    def test_running(self):
        p = page(failover={'state': 'running', 'steps': [], 'open_tables': [], 'snapshot': None},
                 failover_running=True)
        self.assertEqual((p['key'], p['button']), ('running', False))
        self.assertEqual(p['message'], '切り替えています…（ほかの画面は触らずに待ってください）')
        self.assertFalse(p['after']['done'])
        self.assertIsNone(p['snapshot_line'])

    def test_running_needs_lock(self):
        prog = {'state': 'running', 'error': None, 'open_tables': [], 'snapshot': None,
                'steps': [{'key': 'safety', 'label': 'メイン機がいないことを確かめる', 'status': 'ok', 'at': None},
                          {'key': 'stop_pull', 'label': '写し取りを止める', 'status': 'running', 'at': None},
                          {'key': 'restore', 'label': '最新の写しを戻す', 'status': 'pending', 'at': None}]}
        p = page(failover=prog, failover_running=False)
        self.assertEqual(p['key'], 'ready')
        self.assertEqual(p['warnings'], ['前回の切り替えは失敗しました（写し取りを止める）。オーナーに連絡してください'])

    def test_no_snapshot(self):
        p = page(snapshot=None)
        self.assertEqual((p['key'], p['button'], p['snapshot_line']), ('no_snapshot', False, None))
        self.assertEqual(p['message'], '写しがありません。切り替えできません。オーナーに連絡してください')

    def test_locked(self):
        p = page(pin_locked_until='2026-12-10T21:13:00+09:00')
        self.assertEqual((p['key'], p['button']), ('locked', False))
        self.assertEqual(p['message'], '暗証番号を続けて間違えたため、21:13 まで押せません')

    def test_locked_rounds_up(self):
        p = page(pin_locked_until='2026-12-10T21:13:20+09:00')
        self.assertEqual(p['message'], '暗証番号を続けて間違えたため、21:14 まで押せません')

    def test_lock_in_past_is_ready(self):
        self.assertEqual(page(pin_locked_until='2026-12-10T21:00:00+09:00')['key'], 'ready')

    def test_snapshot_line(self):
        self.assertEqual(page()['snapshot_line'],
                         '最新の写し 12/10 21:05:42（2 分前・1分おきに確認中）')

    def test_snapshot_line_future_is_zero(self):
        p = page(snapshot={'name': 'n', 'taken_at': '2026-12-10T21:30:00+09:00'})
        self.assertIn('（0 分前', p['snapshot_line'])

    def test_quiet_hours_no_stale_warning(self):
        p = page(snapshot={'name': 'n', 'taken_at': '2026-12-10T16:00:00+09:00'},
                 last_pull_ok_at='2026-12-10T21:07:00+09:00')
        self.assertEqual(p['warnings'], [])

    def test_warnings(self):
        failed = {'state': 'failed', 'error': 'restore', 'steps': [], 'open_tables': [], 'snapshot': None}
        p = page(standby_commit=SHA_B, last_pull_ok_at='2026-12-10T21:02:00+09:00', failover=failed)
        self.assertEqual(p['warnings'], [
            '予備機のアプリの版がメイン機と違います（切り替えはできます。あとでオーナーに知らせてください）',
            '写し取りが 6 分間できていません（最新の写しより後の変更は入っていません）',
            '前回の切り替えは失敗しました（最新の写しを戻す）。オーナーに連絡してください',
        ])
        self.assertTrue(p['button'])

    def test_stale_null_not_warned(self):
        self.assertEqual(page(last_pull_ok_at=None)['warnings'], [])

    def test_active_has_no_warnings(self):
        p = page(mode='active', active={'since': '2026-12-10T21:06:00+09:00'},
                 standby_commit=SHA_B, last_pull_ok_at='2026-12-10T10:00:00+09:00')
        self.assertEqual(p['warnings'], [])

    def test_after_lines(self):
        p = page(mode='active', active={'since': '2026-12-10T21:06:00+09:00',
                                        'snapshot_taken_at': '2026-12-10T21:05:42+09:00'},
                 failover=PROGRESS_DONE)
        a = p['after']
        self.assertTrue(a['done'])
        self.assertEqual(a['lines'], [
            'レジ画面を開き直してください',
            '写しの時刻 12/10 21:05:42（この時刻より後の注文・会計は入っていない可能性があります）'])
        self.assertEqual(a['tables'], [{'name': 'カウンター1', 'guests': 2, 'total': 12345,
                                        'last_order': '20:58'}])
        self.assertEqual([s['label'] for s in a['steps']],
                         ['メイン機がいないことを確かめる', 'Discord に知らせる'])
        self.assertEqual(a['steps'][0]['status'], 'ok')

    def test_done_progress_after_demote_has_no_after(self):
        self.assertIsNone(page(failover=PROGRESS_DONE)['after'])


class WebServerTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        tmp = Path(self._td.name)
        self.record = tmp / 'record.jsonl'
        self.probe_json = tmp / 'probe.json'
        self.probe_json.write_text(json.dumps(status()))
        env = mock.patch.dict(os.environ, {
            'FAKE_ROOT_RECORD': str(self.record), 'FAKE_PROBE_JSON': str(self.probe_json)})
        env.start()
        self.addCleanup(env.stop)
        self.cfg = make_config(tmp, web_use_sudo=False, root_helper=FAKE)
        self.srv = web.make_server(self.cfg, '127.0.0.1', 0)
        self.port = self.srv.server_address[1]
        t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def calls(self):
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text().splitlines()]

    def url(self, path):
        return f'http://127.0.0.1:{self.port}{path}'

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url(path), timeout=10) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, dict(e.headers), e.read()

    def post(self, body, ctype='application/json', length=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        req = urllib.request.Request(self.url('/api/failover'), data=data, method='POST')
        if ctype is not None:
            req.add_header('Content-Type', ctype)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read()
                try:
                    return e.code, json.loads(raw)
                except ValueError:
                    return e.code, raw

    def test_index_has_button_and_no_external_urls(self):
        code, _, body = self.get('/')
        text = body.decode()
        self.assertEqual(code, 200)
        self.assertIn('予備機に切り替える', text)
        import re
        for m in re.finditer(r'(?:src|href)\s*=\s*["\']([^"\']*)', text):
            self.assertNotIn('http', m.group(1))
        self.assertNotIn('innerHTML', text)

    def test_post_requires_json(self):
        self.assertEqual(self.post(b'{"pin":"1234"}', ctype='text/plain')[0], 415)
        self.assertEqual(self.post(b'{"pin":"1234"}', ctype=None)[0], 415)
        self.assertEqual(self.calls(), [])

    def test_post_accepts_json_with_charset(self):
        code, body = self.post({'pin': '4321'}, ctype='Application/JSON; charset=utf-8')
        self.assertEqual((code, body), (200, {'accepted': True, 'reason': 'ok'}))

    def test_post_passes_pin_on_stdin_only(self):
        code, body = self.post({'pin': '4321'})
        self.assertEqual((code, body), (200, {'accepted': True, 'reason': 'ok'}))
        (call,) = self.calls()
        self.assertEqual(call['stdin'], '4321\n')
        self.assertEqual(call['argv'], ['root-failover'])

    def test_post_too_large(self):
        code, _ = self.post(b'{"pin":"' + b'1' * 300 + b'"}')
        self.assertEqual(code, 413)
        self.assertEqual(self.calls(), [])

    def test_post_bad_pin_is_400_and_root_not_called(self):
        for body in (b'{"pin":"12ab"}', b'{"pin":""}', b'{"pin":1234}', b'{"pin":"' + b'1' * 17 + b'"}',
                     b'not json', b'[]', b'{"x":"1"}', b'{"pin":"1234\\n"}'):
            code, _ = self.post(body)
            self.assertEqual(code, 400, body)
        self.assertEqual(self.calls(), [])

    def test_post_failure_is_502(self):
        with mock.patch.dict(os.environ, {'FAKE_EXIT': '1'}), \
                self.assertLogs('barstandby.web', 'ERROR'):
            code, body = self.post({'pin': '1234'})
        self.assertEqual((code, body), (502, {'accepted': False, 'reason': 'error'}))

    def test_post_passes_refusal_reason(self):
        out = Path(self._td.name) / 'fo.json'
        out.write_text('{"accepted": false, "reason": "bad_pin"}')
        with mock.patch.dict(os.environ, {'FAKE_FAILOVER_JSON': str(out)}):
            code, body = self.post({'pin': '1234'})
        self.assertEqual((code, body), (200, {'accepted': False, 'reason': 'bad_pin'}))

    def test_status_returns_page_only(self):
        # 生の状態（締め出しの時刻・写しの名前・版など）は LAN に出さない。ページは page だけを使う
        code, _, body = self.get('/api/status')
        data = json.loads(body)
        self.assertEqual(code, 200)
        self.assertEqual(list(data), ['page'])
        self.assertEqual(data['page']['key'], 'ready')
        self.assertEqual(self.calls()[0], {'argv': ['root-probe'], 'stdin': ''})

    def test_status_cached_2s(self):
        self.get('/api/status')
        self.get('/api/status')
        self.assertEqual(len(self.calls()), 1)

    def test_status_single_flight(self):
        results = []
        with mock.patch.dict(os.environ, {'FAKE_DELAY': '1'}):
            ts = [threading.Thread(target=lambda: results.append(self.get('/api/status')[2]))
                  for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(15)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])

    def test_status_probe_failure_is_unknown(self):
        with mock.patch.dict(os.environ, {'FAKE_EXIT': '1'}):
            _, _, body = self.get('/api/status')
            data = json.loads(body)
            self.assertEqual((data['page']['key'], list(data)), ('unknown', ['page']))
            self.get('/api/status')
        self.assertEqual(len(self.calls()), 1)  # 失敗の結果も2秒は控える

    def test_post_clears_status_cache(self):
        self.get('/api/status')
        self.post({'pin': '1234'})
        self.get('/api/status')
        argvs = [c['argv'] for c in self.calls()]
        self.assertEqual(argvs, [['root-probe'], ['root-failover'], ['root-probe']])

    def test_unknown_path_404(self):
        self.assertEqual(self.get('/nope')[0], 404)
        req = urllib.request.Request(self.url('/api/status'), data=b'{}', method='POST',
                                     headers={'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        with cm.exception:
            self.assertEqual(cm.exception.code, 404)

    def test_headers_on_every_response(self):
        for path in ('/', '/api/status', '/nope'):
            _, h, _ = self.get(path)
            self.assertEqual(h['Cache-Control'], 'no-store', path)
            self.assertEqual(h['X-Frame-Options'], 'DENY', path)
            self.assertEqual(h['Content-Security-Policy'],
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'", path)
            self.assertEqual(h['Server'], 'bar-pos-standby')


class RootArgvTest(unittest.TestCase):
    def test_argv(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = make_config(Path(td), web_use_sudo=True, root_helper=Path('/x/helper'))
            self.assertEqual(web.root_argv(cfg, 'root-probe'), ['sudo', '-n', '/x/helper', 'root-probe'])
            cfg = make_config(Path(td), web_use_sudo=False, root_helper=Path('/x/helper'))
            self.assertEqual(web.root_argv(cfg, 'root-failover'), ['/x/helper', 'root-failover'])


if __name__ == '__main__':
    unittest.main()
