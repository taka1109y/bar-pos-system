import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from barstandby import tick
from barstandby.alerts import AlertBook
from barstandby.config import Secrets
from barstandby.runner import Result
from barstandby.state import read_json, write_json
from tests.helpers import FakeRunner, FakeTransport, at, make_config

SHA = 'c3' * 20


class StatusTransport(FakeTransport):
    """FakeTransport に 'status' を足したもの（helpers は変えない）。"""

    def __init__(self, status=None, status_exit=0, **kw):
        super().__init__(**kw)
        self.status = status
        self.status_exit = status_exit

    def call(self, command, timeout=20):
        if command == 'status':
            self.calls.append(command)
            body = b'' if self.status is None else json.dumps(self.status).encode()
            return Result(self.status_exit, body, b'')
        return super().call(command, timeout)


class TickBase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.cfg = make_config(self.tmp)
        self.sent = []
        self.alerts = AlertBook(self.cfg.state_dir / 'alerts.json',
                                lambda m: self.sent.append(m) or True, mention='@m')
        self.http = []
        self.http_result = True
        self.transports = []
        self.transport = StatusTransport(status={'commit': SHA, 'pg_version_num': 160004,
                                                 'disk_free_pct': 50})
        self.arp = {}
        self.journal = b''
        self.git_sha = SHA
        self.pg = b'160004\n'
        self.runner = FakeRunner([
            (['arping'], lambda argv, kw: Result(self.arp.get(argv[-1], 0), b'', b'')),
            (['git'], lambda argv, kw: Result(0, (self.git_sha + '\n').encode(), b'')),
            (['journalctl'], lambda argv, kw: Result(0, self.journal, b'')),
            (['docker'], lambda argv, kw: Result(0, self.pg, b'')),
        ])
        self.secrets = Secrets(None, '', None)

    def http_get(self, url):
        self.http.append(url)
        return self.http_result

    def transport_for(self, active):
        self.transports.append(active)
        return self.transport

    def tk(self, now, **kw):
        args = dict(runner=self.runner, http_get=self.http_get, transport_for=self.transport_for,
                    alerts=self.alerts, now=now, read_text=lambda p: '/dev/x / ext4 rw 0 0\n')
        args.update(kw)
        return tick.run_tick(self.cfg, self.secrets, **args)

    def state(self):
        return read_json(self.cfg.state_dir / 'tick.json', {})


T0 = at(2026, 12, 11, 21, 0)


class MainWatchTest(TickBase):
    def test_main_down_after_three_failures_sends_once(self):
        self.http_result = False
        for i in range(2):
            self.tk(T0 + timedelta(minutes=i))
        self.assertEqual(self.sent, [])
        self.tk(T0 + timedelta(minutes=2))
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.sent[0].startswith('@m '))
        self.assertIn('メイン機のレジが止まっています', self.sent[0])
        self.tk(T0 + timedelta(minutes=3))
        self.assertEqual(len(self.sent), 1)

    def test_main_recovery(self):
        self.http_result = False
        for i in range(3):
            self.tk(T0 + timedelta(minutes=i))
        self.http_result = True
        self.tk(T0 + timedelta(minutes=3))
        self.assertEqual(self.sent[-1], 'メイン機のレジが戻りました（12/11 21:03）。')
        self.assertEqual(self.state()['main_failures'], 0)

    def test_short_blip_no_alert(self):
        self.http_result = False
        self.tk(T0)
        self.tk(T0 + timedelta(minutes=1))
        self.http_result = True
        self.tk(T0 + timedelta(minutes=2))
        self.assertEqual(self.sent, [])

    def test_remind_uses_first_failure_time(self):
        self.http_result = False
        for i in range(3 + 60):
            self.tk(T0 + timedelta(minutes=i))
        self.assertEqual(len(self.sent), 2)
        self.assertIn('まだ止まっています（12/11 21:00 から）', self.sent[1])


class PullTest(TickBase):
    def test_unchanged_for_days_is_not_a_failure(self):
        self.tk(T0)  # 新規の写し
        for d in range(1, 4):
            for m in (0, 1, 30):
                self.tk(T0 + timedelta(days=d, minutes=m))
        self.assertFalse([s for s in self.sent if '写し取り' in s])
        self.assertEqual(self.state()['last_pull_ok_at'][:10], '2026-12-14')

    def test_pull_failing_after_5_minutes(self):
        self.transport.raise_on = {}
        self.transport.call = lambda c, timeout=20: Result(1, b'', b'')
        for i in range(7):
            self.tk(T0 + timedelta(minutes=i))
        failing = [s for s in self.sent if '写し取りが' in s and '失敗' in s]
        self.assertEqual(len(failing), 1)
        self.assertIn('12/11 21:00 から', failing[0])

    def test_pull_failing_not_before_5_minutes(self):
        self.transport.call = lambda c, timeout=20: Result(1, b'', b'')
        for i in range(5):
            self.tk(T0 + timedelta(minutes=i))
        self.assertEqual(self.sent, [])

    def test_pull_recovers(self):
        good = self.transport.call
        self.transport.call = lambda c, timeout=20: Result(1, b'', b'')
        for i in range(6):
            self.tk(T0 + timedelta(minutes=i))
        self.transport.call = good
        self.tk(T0 + timedelta(minutes=6))
        self.assertEqual(self.sent[-1], '予備機への写し取りが戻りました。')


class IsolationTest(TickBase):
    def test_steps_isolated_and_ping_always(self):
        import barstandby.tick as t
        pinged = []
        orig = (t.snapshots.pull_db, t.notify.ping)
        t.snapshots.pull_db = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom'))
        t.notify.ping = lambda url: pinged.append(url) or True
        self.addCleanup(lambda: (setattr(t.snapshots, 'pull_db', orig[0]),
                                 setattr(t.notify, 'ping', orig[1])))
        pruned = []
        orig_prune = t.retention.prune
        t.retention.prune = lambda cfg, now: pruned.append(1) or []
        self.addCleanup(lambda: setattr(t.retention, 'prune', orig_prune))
        with self.assertLogs('barstandby.tick', 'WARNING') as cm:
            res = tick.run_tick(
                self.cfg, Secrets(None, '', 'https://hc-ping.com/x'), runner=self.runner,
                http_get=self.http_get, transport_for=self.transport_for, alerts=self.alerts,
                now=T0, read_text=lambda p: '')
        self.assertIn('RuntimeError', cm.output[0])
        self.assertNotIn('boom', cm.output[0])
        self.assertEqual(res['pull'], 'error')
        self.assertEqual(pruned, [1])
        self.assertEqual(pinged, ['https://hc-ping.com/x'])
        self.assertTrue((self.cfg.state_dir / 'tick.json').exists())


class ActiveTest(TickBase):
    def test_active_mode_uses_local_and_skips_main(self):
        write_json(self.cfg.active_file, {'since': '2026-12-11T20:50:00+09:00',
                                          'snapshot_name': 'x', 'snapshot_taken_at': 'y'})
        self.arp = {self.cfg.main_ip: 0, self.cfg.standby_ip: 0}
        self.http_result = False
        self.tk(T0)
        self.assertEqual(self.http, [])
        self.assertEqual(set(self.transports), {True})
        arp_ips = [c[-1] for c in self.runner.calls if c[0] == 'arping']
        self.assertIn(self.cfg.main_ip, arp_ips)
        self.assertIn(self.cfg.standby_ip, arp_ips)
        self.assertEqual(self.sent, [])  # active_on_standby は初回送らない
        self.assertTrue(self.alerts.is_active('active_on_standby'))
        self.assertNotIn('status', self.transport.calls)  # 本番中はメイン機の様子を見ない
        self.assertEqual(self.state().get('main_failures', 0), 0)

    def test_active_remind_after_24h(self):
        write_json(self.cfg.active_file, {'since': '2026-12-11T20:50:00+09:00'})
        self.tk(T0)
        self.tk(T0 + timedelta(hours=24, minutes=1))
        self.assertEqual(len(self.sent), 1)
        self.assertIn('予備機で営業中です（12/11 20:50 に切り替え）', self.sent[0])


class HealthTest(TickBase):
    def test_version_mismatch_alert(self):
        self.git_sha = 'd4' * 20
        self.tk(T0)
        self.assertEqual(sum('版がメイン機と違います' in s for s in self.sent), 1)
        self.tk(T0 + timedelta(minutes=10))
        self.assertEqual(sum('版がメイン機と違います' in s for s in self.sent), 1)
        self.git_sha = SHA
        self.tk(T0 + timedelta(minutes=20))
        self.assertIn('同じに戻りました', self.sent[-1])

    def test_disk_low_main_and_pg_too_old(self):
        self.transport.status = {'commit': SHA, 'pg_version_num': 170001, 'disk_free_pct': 5}
        self.tk(T0)
        self.assertTrue(any('メイン機のディスクの空きが少なく' in s and '5%' in s for s in self.sent))
        self.assertTrue(any('PostgreSQL がメイン機より古い' in s for s in self.sent))

    def test_status_failure_skips_checks(self):
        self.transport.status_exit = 255
        self.transport.status = None
        res = self.tk(T0)
        self.assertEqual(self.sent, [])
        self.assertNotIn('main_status', self.state())
        self.assertEqual(res['images'], 'ok')  # 画像は続けて行う
        self.assertIn('images-manifest', self.transport.calls)

    def test_image_sync_interval(self):
        self.tk(T0)
        n = self.transport.calls.count('images-manifest')
        self.tk(T0 + timedelta(minutes=1))
        self.assertEqual(self.transport.calls.count('images-manifest'), n)
        self.tk(T0 + timedelta(minutes=9, seconds=40))  # 30秒の余裕
        self.assertEqual(self.transport.calls.count('images-manifest'), n + 1)

    def test_storage_error(self):
        self.journal = b'mmc0: error -110 whilst initialising SD card\n'
        self.tk(T0)
        self.tk(T0 + timedelta(minutes=1))
        self.assertEqual(sum('SD カードに異常' in s for s in self.sent), 1)

    def test_root_readonly_is_storage_error(self):
        self.tk(T0, read_text=lambda p: '/dev/x / ext4 ro,relatime 0 0\n')
        self.assertEqual(sum('SD カードに異常' in s for s in self.sent), 1)

    def test_ip_conflict_and_clear(self):
        self.arp = {self.cfg.standby_ip: 1}
        self.tk(T0)
        self.assertTrue(self.sent[0].startswith('@m '))
        self.assertIn('予備機の IP', self.sent[0])
        self.arp = {self.cfg.standby_ip: 0}
        self.tk(T0 + timedelta(minutes=1))
        self.assertEqual(self.sent[-1], 'IP アドレスのぶつかりが解消しました。')

    def test_ip_unknown_does_nothing(self):
        self.arp = {self.cfg.standby_ip: 2}
        self.tk(T0)
        self.assertEqual(self.sent, [])


if __name__ == '__main__':
    unittest.main()
