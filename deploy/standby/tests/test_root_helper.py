import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from barstandby import clock, failover, messages, pin, root_helper, state
from barstandby.runner import Result
from barstandby.snapshots import Snapshot
from tests.helpers import FakeRunner, at, make_config

SHA_A = 'a' * 40
SHA_B = 'b' * 40
NOW = at(2026, 12, 10, 21, 8)
SNAP = Snapshot('20261210-210542', Path('/x'), at(2026, 12, 10, 21, 5, 42), '0/1')


def runner_for(arp=1, sha=SHA_A, systemctl=0):
    return FakeRunner([
        (['arping'], Result(arp, b'', b'')),
        (['git'], Result(0, (sha + '\n').encode(), b'')),
        (['systemctl'], Result(systemctl, b'', b'')),
    ])


class Base(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.cfg = make_config(Path(self._td.name), pin_file=Path(self._td.name) / 'pin.json')
        self.cfg.state_dir.mkdir(parents=True)
        self.http_calls = []
        p = mock.patch('barstandby.root_helper.snapshots.latest', return_value=SNAP)
        self.latest = p.start()
        self.addCleanup(p.stop)

    def http(self, value):
        def get(url):
            self.http_calls.append(url)
            return value
        return get

    def set_pin(self, value='1234'):
        pin.set_pin(self.cfg.pin_file, value)


class ProbeTest(Base):
    def test_probe_standby(self):
        state.write_json(self.cfg.state_dir / 'tick.json', {
            'last_pull_ok_at': '2026-12-10T21:07:00+09:00',
            'main_status': {'commit': SHA_B, 'pg_version_num': 160014, 'disk_free_pct': 50}})
        state.write_json(self.cfg.state_dir / 'pin_failures.json',
                         {'failures': 0, 'locked_until': clock.iso(at(2026, 12, 10, 21, 13))})
        r = runner_for(arp=0)
        with mock.patch('barstandby.root_helper.failover.lock_held', return_value=True):
            out = root_helper.probe(self.cfg, runner=r, http_get=self.http(False), now=NOW)
        self.assertEqual(out['mode'], 'standby')
        self.assertEqual(out['main'], {'http_ok': False, 'arp_present': False})
        self.assertEqual(out['snapshot'], {'name': SNAP.name, 'taken_at': '2026-12-10T21:05:42+09:00'})
        self.assertEqual(out['last_pull_ok_at'], '2026-12-10T21:07:00+09:00')
        self.assertEqual(out['standby_commit'], SHA_A)
        self.assertEqual(out['main_status']['commit'], SHA_B)
        self.assertEqual(out['pin_locked_until'], '2026-12-10T21:13:00+09:00')
        self.assertIs(out['failover_running'], True)
        self.assertIsNone(out['active'])
        self.assertIsNone(out['failover'])

    def test_probe_active_skips_main(self):
        state.write_json(self.cfg.active_file, {'since': '2026-12-10T21:06:00+09:00'})
        r = runner_for()
        out = root_helper.probe(self.cfg, runner=r, http_get=self.http(True), now=NOW)
        self.assertEqual(out['mode'], 'active')
        self.assertEqual(out['main'], {'http_ok': False, 'arp_present': None})
        self.assertEqual(self.http_calls, [])
        self.assertFalse([c for c in r.calls if c[0] == 'arping'])
        self.assertEqual(out['active']['since'], '2026-12-10T21:06:00+09:00')

    def test_probe_skips_arp_when_main_up(self):
        r = runner_for()
        out = root_helper.probe(self.cfg, runner=r, http_get=self.http(True), now=NOW)
        self.assertEqual(out['main'], {'http_ok': True, 'arp_present': None})
        self.assertFalse([c for c in r.calls if c[0] == 'arping'])
        self.assertEqual(self.http_calls, [self.cfg.main_health_url])

    def test_probe_broken_files_are_none(self):
        # UTF-8 でないバイトは、壊れた JSON と同じく「無い」として読む（警告も出さない）
        (self.cfg.state_dir / 'tick.json').write_bytes(b'\xff\xfe\x00')
        (self.cfg.state_dir / 'pin_failures.json').write_bytes(b'\xff\xfe')
        self.cfg.run_dir.mkdir(parents=True)
        failover.progress_path(self.cfg).write_bytes(b'\xff')
        state.write_json(self.cfg.active_file, {})
        self.cfg.active_file.write_bytes(b'\xff')
        with self.assertNoLogs('barstandby.root_helper', 'WARNING'):
            out = root_helper.probe(self.cfg, runner=runner_for(), http_get=self.http(True), now=NOW)
        self.assertEqual(out['mode'], 'active')
        self.assertIsNone(out['active'])
        self.assertIsNone(out['last_pull_ok_at'])
        self.assertIsNone(out['main_status'])
        self.assertIsNone(out['pin_locked_until'])
        self.assertIsNone(out['failover'])

    def test_probe_unreadable_file_is_none_with_type_name(self):
        # 読めない（権限・フォルダなど）ときは、その項目だけ None にして型名だけ残す
        (self.cfg.state_dir / 'tick.json').mkdir()
        with self.assertLogs('barstandby.root_helper', 'WARNING') as cm:
            out = root_helper.probe(self.cfg, runner=runner_for(arp=0), http_get=self.http(False), now=NOW)
        self.assertIn('IsADirectoryError', '\n'.join(cm.output))
        self.assertIsNone(out['last_pull_ok_at'])


class SentBook:
    """send_now だけを持つ通知の控え。fail=True なら送るときに例外を出す。"""

    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send_now(self, message, *, mention=False):
        if self.fail:
            raise RuntimeError('送れない')
        self.sent.append((message, mention))
        return True


class RequestTest(Base):
    def req(self, attempt='1234', *, runner=None, http=False, alerts=None):
        r = runner or runner_for(arp=0)
        kw = {} if alerts is None else {'alerts': alerts}
        return root_helper.request_failover(self.cfg, runner=r, http_get=self.http(http),
                                            attempt=attempt, now=NOW, **kw), r

    def test_lockout_answers_bad_pin_and_notifies_once_with_mention(self):
        # 締め出しが始まった試しだけを知らせる（店の人でなければ、店の LAN に不審な端末がいる）
        self.set_pin()
        book = SentBook()
        for _ in range(4):
            out, _ = self.req('0000', alerts=book)
            self.assertEqual(out, {'accepted': False, 'reason': 'bad_pin'})
        self.assertEqual(book.sent, [])
        out, r = self.req('0000', alerts=book)
        self.assertEqual(out, {'accepted': False, 'reason': 'bad_pin'})
        self.assertEqual(book.sent, [(messages.pin_lockout(NOW + timedelta(minutes=5)), True)])
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])
        out, _ = self.req('1234', alerts=book)
        self.assertEqual(out, {'accepted': False, 'reason': 'locked'})
        self.assertEqual(len(book.sent), 1)  # 締め出し中の試しでは送らない

    def test_lockout_notice_failure_keeps_answer_and_lock(self):
        self.set_pin()
        book = SentBook(fail=True)
        for _ in range(4):
            self.req('0000', alerts=book)
        with self.assertLogs('barstandby.root_helper', level='WARNING'):
            out, _ = self.req('0000', alerts=book)
        self.assertEqual(out, {'accepted': False, 'reason': 'bad_pin'})
        self.assertEqual(pin.locked_until(self.cfg.state_dir / 'pin_failures.json', NOW),
                         NOW + timedelta(minutes=5))

    def test_already_active_does_not_count_pin(self):
        self.set_pin()
        state.write_json(self.cfg.active_file, {'since': 'x'})
        out, r = self.req('0000')
        self.assertEqual(out, {'accepted': False, 'reason': 'already_active'})
        self.assertFalse((self.cfg.state_dir / 'pin_failures.json').exists())
        self.assertEqual(r.calls, [])

    def test_request_refused_when_in_progress(self):
        self.set_pin()
        with mock.patch('barstandby.root_helper.failover.lock_held', return_value=True):
            out, r = self.req()
        self.assertEqual(out['reason'], 'in_progress')
        self.assertEqual(r.calls, [])

    def test_main_up_neither_checks_nor_counts_pin(self):
        # メイン機が動いているあいだは照合も数えもしない（番号の正否が分からない・締め出しを続けられない）
        self.set_pin()
        for attempt in ('0000', '1234', '0000', '0000', '0000', '0000', '0000'):
            with self.subTest(attempt=attempt):
                out, r = self.req(attempt, http=True)
                self.assertEqual(out, {'accepted': False, 'reason': 'main_up'})
                self.assertEqual(r.calls, [])
        self.assertFalse((self.cfg.state_dir / 'pin_failures.json').exists())

    def test_main_present_or_unknown_neither_checks_nor_counts_pin(self):
        self.set_pin()
        for arp, reason in ((1, 'main_present'), (2, 'main_unknown')):
            for attempt in ('0000', '1234'):
                with self.subTest(arp=arp, attempt=attempt):
                    out, r = self.req(attempt, runner=runner_for(arp=arp))
                    self.assertEqual(out, {'accepted': False, 'reason': reason})
                    self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])
        self.assertFalse((self.cfg.state_dir / 'pin_failures.json').exists())

    def test_bad_pin_counts_when_main_down(self):
        # メイン機が止まっている（HTTP も ARP も無い）ときは今までどおり数え、5回で締め出す
        self.set_pin()
        out, r = self.req('0000')
        self.assertEqual(out, {'accepted': False, 'reason': 'bad_pin'})
        self.assertEqual(state.read_json(self.cfg.state_dir / 'pin_failures.json', {})['failures'], 1)
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])
        for _ in range(4):
            self.req('0000')
        out, r = self.req('1234')
        self.assertEqual(out, {'accepted': False, 'reason': 'locked'})
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])

    def test_locked_and_not_set(self):
        out, _ = self.req()
        self.assertEqual(out['reason'], 'not_set')
        self.set_pin()
        state.write_json(self.cfg.state_dir / 'pin_failures.json',
                         {'failures': 0, 'locked_until': clock.iso(at(2026, 12, 10, 21, 30))})
        out, _ = self.req()
        self.assertEqual(out['reason'], 'locked')

    def test_main_up_refused(self):
        self.set_pin()
        out, r = self.req(http=True)
        self.assertEqual(out, {'accepted': False, 'reason': 'main_up'})
        self.assertEqual(r.calls, [])

    def test_main_present(self):
        self.set_pin()
        out, r = self.req(runner=runner_for(arp=1))
        self.assertEqual(out['reason'], 'main_present')
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])

    def test_main_unknown(self):
        self.set_pin()
        out, r = self.req(runner=runner_for(arp=2))
        self.assertEqual(out['reason'], 'main_unknown')
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])

    def test_no_snapshot(self):
        self.set_pin()
        self.latest.return_value = None
        out, r = self.req()
        self.assertEqual(out['reason'], 'no_snapshot')
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])

    def test_ok_starts_unit_without_pin_in_argv(self):
        self.set_pin()
        out, r = self.req()
        self.assertEqual(out, {'accepted': True, 'reason': 'ok'})
        self.assertEqual(r.calls[-1], ['systemctl', 'start', '--no-block',
                                       'bar-pos-standby-failover.service'])
        for argv in r.calls:
            self.assertNotIn('1234', ' '.join(argv))

    def test_start_failed(self):
        self.set_pin()
        out, _ = self.req(runner=runner_for(arp=0, systemctl=1))
        self.assertEqual(out, {'accepted': False, 'reason': 'start_failed'})

    def test_broken_bytes_failure_record_does_not_block_right_pin(self):
        self.set_pin()
        (self.cfg.state_dir / 'pin_failures.json').write_bytes(b'{"failures": "\xff"}')
        out, r = self.req('1234')
        self.assertEqual(out, {'accepted': True, 'reason': 'ok'})
        self.assertEqual(r.calls[-1][:2], ['systemctl', 'start'])
        self.assertEqual(state.read_json(self.cfg.state_dir / 'pin_failures.json', None),
                         {'failures': 0, 'locked_until': None})

    def test_pin_error_is_refused(self):
        self.set_pin()
        r = runner_for(arp=0)
        with mock.patch('barstandby.root_helper.pin.check_pin', side_effect=OSError('x')), \
                self.assertLogs('barstandby.root_helper', 'ERROR'):
            out, _ = self.req(runner=r)
        self.assertEqual(out, {'accepted': False, 'reason': 'error'})
        self.assertFalse([c for c in r.calls if c[0] == 'systemctl'])


if __name__ == '__main__':
    unittest.main()
