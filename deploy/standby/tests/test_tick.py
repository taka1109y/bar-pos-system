import json
import os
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
    """FakeTransport に 'status' を足したもの（helpers は変えない）。受け取った時間切れは timeouts に残す。"""

    def __init__(self, status=None, status_exit=0, **kw):
        super().__init__(**kw)
        self.status = status
        self.status_exit = status_exit
        self.timeouts = []

    def call(self, command, timeout=20):
        self.timeouts.append((command, timeout))
        if command == 'status':
            self.calls.append(command)
            body = b'' if self.status is None else json.dumps(self.status).encode()
            return Result(self.status_exit, body, b'')
        return super().call(command, timeout)

    def fetch_to_file(self, command, dest, timeout=50):
        self.timeouts.append((command, timeout))
        return super().fetch_to_file(command, dest, timeout)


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
        self.ip_show = b''     # ip -o -4 addr show の出力（既定は MAIN_IP を持っていない）
        self.ip_rc = 0
        self.runner = FakeRunner([
            (['arping'], lambda argv, kw: Result(self.arp.get(argv[-1], 0), b'', b'')),
            (['git'], lambda argv, kw: Result(0, (self.git_sha + '\n').encode(), b'')),
            (['journalctl'], lambda argv, kw: Result(0, self.journal, b'')),
            (['docker'], lambda argv, kw: Result(0, self.pg, b'')),
            (['ip'], lambda argv, kw: Result(self.ip_rc, self.ip_show, b'')),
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


class Abort(BaseException):
    """systemd の時間切れで止められた代わり（_guard の except Exception では受けない）。"""


class TimeBudgetTest(TickBase):
    """TimeoutStartSec=55 で止められても、終わった手順の結果を残す（最後の確認の E）。"""

    def setUp(self):
        super().setUp()
        self.mono = 1000.0

    def clock(self):
        return self.mono

    def tk(self, now, **kw):
        kw.setdefault('monotonic', self.clock)
        return super().tk(now, **kw)

    def advance_on(self, command, seconds):
        """transport の command（'lsn'・'status' など。'image ' は画像の取り込み）で時計を進める。"""
        call, fetch = self.transport.call, self.transport.fetch_to_file

        def timed_call(c, timeout=20):
            if c == command:
                self.mono += seconds
            return call(c, timeout)

        def timed_fetch(c, dest, timeout=50):
            if c.startswith(command):
                self.mono += seconds
            return fetch(c, dest, timeout)
        self.transport.call, self.transport.fetch_to_file = timed_call, timed_fetch

    def test_step1_state_kept_even_if_later_step_aborts(self):
        import barstandby.tick as t
        self.http_result = False
        self.tk(T0)
        orig = t.snapshots.pull_db
        t.snapshots.pull_db = lambda *a, **k: (_ for _ in ()).throw(Abort())
        self.addCleanup(setattr, t.snapshots, 'pull_db', orig)
        with self.assertRaises(Abort):
            self.tk(T0 + timedelta(minutes=1))
        self.assertEqual(self.state()['main_failures'], 2)
        t.snapshots.pull_db = orig
        self.tk(T0 + timedelta(minutes=2))
        self.assertEqual(len([s for s in self.sent if 'メイン機のレジが止まっています' in s]), 1)

    def test_main_down_skips_status_and_images(self):
        self.http_result = False
        res = self.tk(T0)
        self.assertEqual(res['images'], 'skipped')
        self.assertNotIn('status', self.transport.calls)
        self.assertNotIn('images-manifest', self.transport.calls)
        self.assertNotIn('last_image_sync_at', self.state())
        self.http_result = True  # 戻ったら次の回にやる
        self.tk(T0 + timedelta(minutes=1))
        self.assertIn('status', self.transport.calls)
        self.assertIn('images-manifest', self.transport.calls)

    def test_step3_skipped_after_25_seconds(self):
        self.advance_on('lsn', 26)
        res = self.tk(T0)
        self.assertEqual(res['images'], 'skipped')
        self.assertNotIn('status', self.transport.calls)
        self.assertNotIn('images-manifest', self.transport.calls)
        self.assertNotIn('last_image_sync_at', self.state())
        self.assertEqual((res['prune'], res['health']), ('ok', 'ok'))  # 後ろの手順は続く

    def test_step3_runs_within_25_seconds(self):
        self.advance_on('lsn', 25)
        res = self.tk(T0)
        self.assertEqual(res['images'], 'ok')
        self.assertIn('status', self.transport.calls)

    def test_images_stop_fetching_after_deadline(self):
        files = {f'{n}.jpg': n.encode() for n in 'abc'}
        self.transport.manifest = [{'name': k, 'size': len(v), 'mtime': 1} for k, v in files.items()]
        self.transport.files = files
        self.advance_on('image ', 25)  # 1枚に25秒かかる
        res = self.tk(T0)
        self.assertEqual(res['images'], 'deferred')
        self.assertEqual([c for c in self.transport.calls if c.startswith('image ')], ['image a.jpg', 'image b.jpg'])
        # 時間切れは締め切り（始めてから40秒）までの残りに絞る: a は残り40秒、b は残り15秒
        self.assertEqual([x for x in self.transport.timeouts if x[0].startswith('image ')],
                         [('image a.jpg', 40), ('image b.jpg', 15)])
        self.assertFalse((self.cfg.uploads_dir / 'c.jpg').exists())
        # 残りは次の回（画像の間隔のあと）に取る
        self.tk(T0 + timedelta(minutes=10))
        self.assertEqual((self.cfg.uploads_dir / 'c.jpg').read_bytes(), b'c')

    def test_status_and_manifest_timeouts_shrink_to_time_left(self):
        self.advance_on('lsn', 22)     # 手順3は22秒目に始まる（25秒以内なので飛ばさない）
        self.advance_on('status', 14)  # 様子に14秒かかると、目録の前の残りは4秒
        res = self.tk(T0)
        self.assertIn(('status', 18), self.transport.timeouts)  # 締め切りまで残り18秒（既定の20より短い）
        self.assertNotIn('images-manifest', self.transport.calls)  # 残りが5秒より少ないので呼ばない
        self.assertEqual(res['images'], 'deferred')
        self.assertEqual(self.state()['last_image_sync_at'], '2026-12-11T21:00:00+09:00')  # 次の画像の回に
        self.assertEqual((res['prune'], res['health']), ('ok', 'ok'))

    def test_status_uses_default_timeout_with_time_to_spare(self):
        self.tk(T0)
        self.assertIn(('status', 20), self.transport.timeouts)
        self.assertIn(('images-manifest', 20), self.transport.timeouts)

    def test_status_not_called_with_little_time_left(self):
        import barstandby.tick as t
        st = {}
        out = t._status_checks(self.cfg, st, self.transport, self.runner, self.alerts, T0,
                               deadline=1040.0, monotonic=lambda: 1035.5)
        self.assertEqual(out, 'deferred')
        self.assertEqual(self.transport.calls, [])
        self.assertNotIn('main_status', st)
        out = t._status_checks(self.cfg, st, self.transport, self.runner, self.alerts, T0,
                               deadline=1040.0, monotonic=lambda: 1033.0)
        self.assertEqual(out, 'ok')
        self.assertEqual(self.transport.timeouts, [('status', 7)])

    def test_image_round_is_saved_before_calling_main(self):
        # 様子見の最中に止められても、画像の回の印は残る（毎分メイン機を叩き直して止められ続けない）
        call = self.transport.call

        def abort_on_status(c, timeout=20):
            if c == 'status':
                raise Abort()
            return call(c, timeout)
        self.transport.call = abort_on_status
        with self.assertRaises(Abort):
            self.tk(T0)
        self.assertEqual(self.state()['last_image_sync_at'], '2026-12-11T21:00:00+09:00')
        self.assertIn('last_pull_ok_at', self.state())


class BrokenStateTest(TickBase):
    def test_broken_bytes_tick_json_does_not_stop_tick(self):
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg.state_dir / 'tick.json').write_bytes(b'\xff\xfe{"main_failures": 2}')
        self.http_result = False
        res = self.tk(T0)
        self.assertEqual((res['main'], res['pull'], res['prune']), ('down', 'new', 'ok'))
        self.assertEqual(self.state()['main_failures'], 1)  # 壊れた中身は無いものとして数え直す
        self.assertIn('last_pull_ok_at', self.state())

    def test_broken_bytes_active_json_still_reminds(self):
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.active_file.write_bytes(b'\xff\xfe')
        res = self.tk(T0)
        self.assertEqual(res['active'], 'ok')
        self.assertTrue(self.alerts.is_active('active_on_standby'))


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


HELD = b'2: eth0    inet MAIN_IP/24 brd X scope global eth0\n'
MISSING = ('@m 予備機で営業中ですが、予備機がメイン機の IP を持っていません（店の端末がレジにつながりません）。'
           'メイン機が LAN から外れていることを確かめてから、予備機の電源を抜いて挿し直してください。')
HELD_AGAIN = '予備機がメイン機の IP を持ちました（店の端末がレジにつながります）。'
STILL_HELD = ('@m 予備機は待機中ですが、メイン機の IP を持ったままです（メイン機とぶつかります）。'
              'オーナーは手順書の「切り替えが失敗したとき」を見て外してください。')
RELEASED = '予備機がメイン機の IP を外しました。'


class HoldIpTest(TickBase):
    """予備機が MAIN_IP を持っているか（最後の確認の A1・A2）。"""

    def activate(self):
        write_json(self.cfg.active_file, {'since': '2026-12-11T20:50:00+09:00'})

    def minutes(self, *ms):
        for m in ms:
            self.tk(T0 + timedelta(minutes=m))

    def ip_calls(self):
        return [c for c in self.runner.calls if c[0] == 'ip']

    def test_active_ip_missing_on_third_tick_with_reminder(self):
        self.activate()
        self.minutes(0, 1)
        self.assertEqual(self.sent, [])  # 起動直後に boot がまだ IP を足していない間は知らせない
        self.minutes(2)
        self.assertEqual(self.sent, [MISSING])
        self.minutes(3, 61)
        self.assertEqual(self.sent, [MISSING])
        self.minutes(62)  # remind_minutes（60分）ごとに念押し
        self.assertEqual(self.sent, [MISSING, MISSING])
        self.assertEqual(self.ip_calls()[0], ['ip', '-o', '-4', 'addr', 'show'])  # どのインターフェースでも

    def test_ip_conflict_not_cleared_while_ip_missing(self):
        self.activate()
        self.alerts.fire('ip_conflict', 'ぶつかり', T0 - timedelta(minutes=5), mention=True)
        self.sent.clear()
        self.arp = {self.cfg.main_ip: 0, self.cfg.standby_ip: 0}  # ARP は全部「いない」
        self.minutes(0, 1, 2)
        self.assertTrue(self.alerts.is_active('ip_conflict'))
        self.assertNotIn('IP アドレスのぶつかりが解消しました。', self.sent)
        self.assertEqual(self.sent, [MISSING])

    def test_ip_back_clears_and_resets_count(self):
        self.activate()
        self.alerts.fire('ip_conflict', 'ぶつかり', T0 - timedelta(minutes=5), mention=True)
        self.sent.clear()
        self.minutes(0, 1, 2)
        self.ip_show = HELD
        self.minutes(3)
        self.assertEqual(self.sent, [MISSING, HELD_AGAIN, 'IP アドレスのぶつかりが解消しました。'])
        self.assertFalse(self.alerts.is_active('active_ip_missing'))
        self.assertEqual(self.state()['active_ip_missing_count'], 0)
        # 数は0に戻っている（また2回持っていなくても知らせない）
        self.ip_show = b''
        self.minutes(4, 5)
        self.assertEqual(self.sent.count(MISSING), 1)

    def test_active_ip_check_failure_changes_nothing(self):
        self.activate()
        self.minutes(0, 1)
        self.ip_rc = 1  # ip が失敗＝わからない回は、数も知らせも変えない
        self.minutes(2, 3, 4)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()['active_ip_missing_count'], 2)
        self.ip_rc = 0
        self.minutes(5)
        self.assertEqual(self.sent, [MISSING])

    def test_hold_check_exception_does_not_stop_tick(self):
        self.activate()
        self.alerts.fire('ip_conflict', 'ぶつかり', T0 - timedelta(minutes=5))
        self.sent.clear()

        def boom(argv, kw):
            raise RuntimeError('secret-ish')
        self.runner.rules = [(p, r) for p, r in self.runner.rules if p != ['ip']] + [(['ip'], boom)]
        with self.assertLogs('barstandby.tick', 'WARNING') as cm:
            res = self.tk(T0)
        self.assertIn('RuntimeError', '\n'.join(cm.output))
        self.assertNotIn('secret-ish', '\n'.join(cm.output))
        self.assertEqual(res['health'], 'error')
        self.assertTrue(any(c[0] == 'arping' for c in self.runner.calls))  # ARP の見張りは続く
        self.assertTrue(self.alerts.is_active('ip_conflict'))  # 持っているか分からないので消さない
        self.assertEqual(res['active'], 'ok')

    def test_standby_holds_ip_on_third_tick(self):
        self.ip_show = HELD
        self.minutes(0, 1)
        self.assertEqual(self.sent, [])
        self.minutes(2)
        self.assertEqual(self.sent, [STILL_HELD])
        self.minutes(62)
        self.assertEqual(self.sent, [STILL_HELD, STILL_HELD])
        self.ip_show = b''
        self.minutes(63)
        self.assertEqual(self.sent[-1], RELEASED)
        self.assertFalse(self.alerts.is_active('standby_holds_ip'))
        self.assertEqual(self.state()['standby_holds_ip_count'], 0)

    def test_standby_not_counted_while_failover_running(self):
        from barstandby import failover
        self.ip_show = HELD
        lock = failover.lock_path(self.cfg)
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(str(os.getpid()))  # 生きている持ち主＝切り替え中
        self.minutes(0, 1, 2, 3, 4)
        self.assertEqual(self.sent, [])
        lock.unlink()
        self.minutes(5, 6)
        self.assertEqual(self.sent, [])
        self.minutes(7)
        self.assertEqual(self.sent, [STILL_HELD])

    def test_standby_ip_check_failure_changes_nothing(self):
        self.ip_show = HELD
        self.minutes(0, 1)
        self.ip_rc = 2
        self.minutes(2, 3)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state()['standby_holds_ip_count'], 2)

    def test_counts_do_not_carry_over_between_modes(self):
        # 待機中に2回持っていた → 切り替えて本番中 → 待機へ戻す。前の形の数・知らせは持ち越さない
        self.ip_show = HELD
        self.minutes(0, 1)
        self.activate()
        self.ip_show = b''
        self.minutes(2, 3)
        self.cfg.active_file.unlink()
        self.ip_show = HELD
        self.minutes(4, 5)
        self.assertEqual(self.sent, [])
        self.minutes(6)
        self.assertEqual(self.sent, [STILL_HELD])


if __name__ == '__main__':
    unittest.main()
