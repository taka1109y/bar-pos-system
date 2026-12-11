import json
import logging
import os
import signal
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from barstandby import failover
from barstandby.__main__ import boot_and_notify, install_sigterm_as_exception
from barstandby.alerts import AlertBook
from barstandby.runner import Result
from barstandby.state import read_json
from tests.helpers import FakeRunner, at, make_config

OK = Result(0, b'', b'')
NOW = at(2026, 12, 10, 21, 30)
PSQL = ['docker', 'exec', '-i', 'bar-pos-postgres', 'psql']
RESTORE = ['docker', 'exec', '-i', 'bar-pos-postgres', 'pg_restore']
NAMES = ['20261210T200000_0-1000.dump', '20261210T210000_0-2000.dump']


class Base(unittest.TestCase):
    def setUp(self):
        # 警告ログが端末に出ないよう、受け皿を付ける（assertLogs は自分の受け皿で受ける）
        quiet = logging.NullHandler()
        logging.getLogger('barstandby.failover').addHandler(quiet)
        self.addCleanup(logging.getLogger('barstandby.failover').removeHandler, quiet)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = make_config(self.tmp)
        self.sent = []
        self.alerts = AlertBook(self.cfg.state_dir / 'alerts.json',
                                lambda t: self.sent.append(t) or True, mention='<@x>')
        self.arp = 0           # arping -D の終了コード
        self.ip_show = b''     # ip -o -4 addr show の出力
        self.restore_rc = [0, 0, 0, 0]
        self.compose_fail = None   # この語を含む compose 呼び出しは失敗
        self.systemctl_fail = False
        self.health = True
        self.ip_del_rc = 0
        self.stop_rc = 0
        self.raise_in = None
        self.compose_hook = None   # 指定すると compose の呼び出しの前に (argv) で呼ぶ
        self.arp_seq = None    # 指定すると arping -D の終了コードを順に返す

    def snaps(self, names=NAMES):
        self.cfg.snapshots_dir.mkdir(parents=True, exist_ok=True)
        for n in names:
            (self.cfg.snapshots_dir / n).write_bytes(b'PGDMP')

    def runner(self):
        def psql(argv, kw):
            if 'row_to_json' in argv[-1]:
                if self.raise_in == 'open_tables':
                    raise OSError('x')
                return Result(0, json.dumps([{'id': 1, 'name': 'A1'}]).encode(), b'')
            return OK

        def restore(argv, kw):
            return Result(self.restore_rc.pop(0), b'', b'')

        def compose(argv, kw):
            if self.compose_hook:
                self.compose_hook(argv)
            if self.compose_fail and self.compose_fail in argv:
                return Result(1, b'', b'')
            return OK

        def systemctl(argv, kw):
            if self.raise_in == 'systemctl':
                raise RuntimeError('boom')
            if self.systemctl_fail and argv[1] == 'start':
                return Result(1, b'', b'')
            return OK

        return FakeRunner([
            (['arping', '-D'], lambda a, k: Result(self.arp_seq.pop(0) if self.arp_seq else self.arp, b'', b'')),
            (['arping', '-U'], OK), (['arping', '-A'], OK),
            (['systemctl'], systemctl),
            (['docker', 'compose'], compose),
            (['docker', 'exec', 'bar-pos-postgres', 'pg_isready'], OK),
            (PSQL, psql), (RESTORE, restore),
            (['ip', '-o'], lambda a, k: Result(0, self.ip_show, b'')),
            (['ip', 'addr', 'add'], OK),
            (['ip', 'addr', 'del'], lambda a, k: Result(self.ip_del_rc, b'', b'')),
        ])

    def http(self):
        self.http_calls = []

        def get(url):
            self.http_calls.append(url)
            return self.health
        return get

    def go(self, runner=None):
        r = runner or self.runner()
        self.r = r
        res = failover.run_failover(self.cfg, runner=r, http_get=self.http(), alerts=self.alerts,
                                    now_fn=lambda: NOW, sleep=lambda s: None)
        return res

    def kinds(self):
        return [' '.join(c[:3]) for c in self.r.calls]


class FailoverTest(Base):
    def test_success_runs_steps_in_order(self):
        self.snaps()
        p = self.go()
        self.assertEqual(p['state'], 'done')
        c = self.r.calls
        idx = lambda pred: next(i for i, a in enumerate(c) if pred(a))  # noqa: E731
        order = [
            idx(lambda a: a[:2] == ['arping', '-D']),
            idx(lambda a: a[:2] == ['systemctl', 'stop']),
            idx(lambda a: a[-3:] == ['up', '-d', 'postgres']),
            idx(lambda a: 'pg_isready' in a),
            idx(lambda a: a[-1].startswith('DROP DATABASE')),
            idx(lambda a: a[-1].startswith('CREATE DATABASE')),
            idx(lambda a: 'pg_restore' in a),
            idx(lambda a: 'row_to_json' in a[-1]),
            max(i for i, a in enumerate(c) if a[:2] == ['arping', '-D'] and i < idx(lambda a: a[:3] == ['ip', '-o', '-4'])),
            idx(lambda a: a[:3] == ['ip', '-o', '-4']),
            idx(lambda a: a[:3] == ['ip', 'addr', 'add']),
            idx(lambda a: a[:2] == ['arping', '-U']),
            idx(lambda a: a[:2] == ['arping', '-A']),
            idx(lambda a: a[-4:] == ['up', '-d', '--no-build', 'server'] or a[-2:] == ['server', 'client']),
            idx(lambda a: a[:2] == ['systemctl', 'start']),
        ]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(order)), len(order))
        self.assertEqual(sum(1 for a in c if a[:2] == ['arping', '-D']), 2)
        self.assertIn(['systemctl', 'stop', 'bar-pos-standby-tick.timer', 'bar-pos-standby-tick.service',
                       'bar-pos-standby-restorecheck.timer', 'bar-pos-standby-restorecheck.service'], c)
        self.assertIn(['ip', 'addr', 'add', 'MAIN_IP/24', 'dev', 'eth0'], c)
        self.assertEqual([s['status'] for s in p['steps']], ['ok'] * 7)
        self.assertEqual([s['key'] for s in p['steps']], [k for k, _ in failover.STEPS])
        self.assertEqual(p['snapshot']['name'], NAMES[1])
        self.assertEqual(p['open_tables'], [{'id': 1, 'name': 'A1'}])
        self.assertIsNone(p['error'])
        act = read_json(self.cfg.active_file, None)
        self.assertEqual(act['snapshot_name'], NAMES[1])
        self.assertTrue(act['since'].startswith('2026-12-10T21:30'))
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertEqual(read_json(failover.progress_path(self.cfg), None), p)
        self.assertEqual(failover.read_progress(self.cfg), p)
        self.assertEqual(self.http_calls[0], 'http://127.0.0.1/api/tables')

    def test_aborts_when_main_answers_arp(self):
        self.snaps()
        self.arp = 1
        p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'safety'))
        self.assertEqual(self.r.calls, [self.r.calls[0]])
        self.assertEqual(self.r.calls[0][0], 'arping')
        self.assertEqual([s['status'] for s in p['steps']], ['failed'] + ['pending'] * 6)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertFalse(self.cfg.active_file.exists())

    def test_aborts_when_arp_unknown(self):
        self.snaps()
        self.arp = 2
        p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'safety'))
        self.assertFalse(any(c[0] == 'ip' for c in self.r.calls))
        self.assertFalse(any(c[:2] == ['arping', '-U'] for c in self.r.calls))

    def test_refuses_when_active(self):
        self.cfg.state_dir.mkdir(parents=True)
        self.cfg.active_file.write_text('{}')
        r = self.runner()
        p = self.go(r)
        self.assertEqual(p, {'error': 'already_active'})
        self.assertEqual(r.calls, [])
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertIsNone(failover.read_progress(self.cfg))

    def test_second_run_refused_while_locked(self):
        lock = failover.lock_path(self.cfg)
        lock.parent.mkdir(parents=True)
        lock.write_text(str(os.getpid()))  # 生きているプロセス（自分）
        r = self.runner()
        p = self.go(r)
        self.assertEqual(p, {'error': 'in_progress'})
        self.assertEqual(r.calls, [])
        self.assertTrue(lock.exists())
        self.assertTrue(failover.lock_held(self.cfg))

    def test_stale_lock_is_removed_and_run_proceeds(self):
        self.snaps()
        lock = failover.lock_path(self.cfg)
        lock.parent.mkdir(parents=True)
        lock.write_text('999999999')  # いるはずのない PID
        self.assertFalse(failover.lock_held(self.cfg))
        p = self.go()
        self.assertEqual(p['state'], 'done')
        self.assertFalse(lock.exists())

    def test_unreadable_lock_is_in_progress(self):
        lock = failover.lock_path(self.cfg)
        lock.parent.mkdir(parents=True)
        lock.write_text('')
        self.assertTrue(failover.lock_held(self.cfg))
        self.assertEqual(self.go(), {'error': 'in_progress'})
        self.assertTrue(lock.exists())

    def test_lock_held_false_without_lock(self):
        self.assertFalse(failover.lock_held(self.cfg))

    def test_restore_falls_back_to_previous(self):
        self.snaps()
        self.restore_rc = [1, 0]
        p = self.go()
        self.assertEqual(p['state'], 'done')
        self.assertEqual(p['snapshot']['name'], NAMES[0])
        self.assertEqual(sum(1 for c in self.r.calls if 'pg_restore' in c), 2)

    def test_restore_fails_when_no_snapshot(self):
        p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'restore'))
        self.assertFalse(any(c[:2] == ['ip', 'addr'] for c in self.r.calls))

    def test_restore_fails_after_three_snapshots(self):
        self.snaps(['20261210T1%d0000_0-100%d.dump' % (i, i) for i in range(4)])
        self.restore_rc = [1, 1, 1, 1]
        p = self.go()
        self.assertEqual(p['error'], 'restore')
        self.assertEqual(sum(1 for c in self.r.calls if 'pg_restore' in c), 3)

    def test_open_tables_failure_does_not_stop(self):
        self.snaps()
        self.raise_in = 'open_tables'
        p = self.go()
        self.assertEqual(p['state'], 'done')
        self.assertEqual(p['open_tables'], [])

    def test_does_not_add_ip_when_already_held(self):
        self.snaps()
        self.ip_show = b'2: eth0    inet MAIN_IP/24 brd x scope global eth0\n'
        p = self.go()
        self.assertEqual(p['state'], 'done')
        self.assertFalse(any(c[:3] == ['ip', 'addr', 'add'] for c in self.r.calls))
        self.assertTrue(any(c[:2] == ['arping', '-U'] for c in self.r.calls))

    def test_app_not_healthy_fails_and_notifies(self):
        self.snaps()
        self.health = False
        p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'start_app'))
        self.assertEqual([s['status'] for s in p['steps']][4:], ['failed', 'pending', 'pending'])
        self.assertLessEqual(len(self.http_calls), 61)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertIn('レジを起動する', self.sent[0])
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertFalse(self.cfg.active_file.exists())

    def test_compose_up_failure_in_start_app(self):
        self.snaps()
        self.compose_fail = 'server'
        p = self.go()
        self.assertEqual(p['error'], 'start_app')
        self.assertEqual(self.http_calls, [])

    def test_mark_active_systemctl_failure(self):
        self.snaps()
        self.systemctl_fail = True
        p = self.go()
        self.assertEqual(p['error'], 'mark_active')

    def test_exception_in_step_clears_lock_and_notifies(self):
        self.snaps()
        self.raise_in = 'systemctl'
        p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'stop_pull'))
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertEqual(p['steps'][1]['status'], 'failed')

    def test_done_even_if_notify_fails(self):
        self.snaps()
        self.alerts.send = lambda t: False
        p = self.go()
        self.assertEqual(p['state'], 'done')

    def test_read_progress_broken(self):
        failover.progress_path(self.cfg).parent.mkdir(parents=True)
        failover.progress_path(self.cfg).write_text('{broken')
        self.assertIsNone(failover.read_progress(self.cfg))

    def test_read_progress_broken_bytes(self):
        failover.progress_path(self.cfg).parent.mkdir(parents=True)
        failover.progress_path(self.cfg).write_bytes(b'{"state": "\xff"}')
        self.assertIsNone(failover.read_progress(self.cfg))


TIMERS_START = ['systemctl', 'start', 'bar-pos-standby-tick.timer', 'bar-pos-standby-restorecheck.timer']
COMPOSE_STOP = ['stop', 'server', 'client']


class RollbackTest(Base):
    def has(self, pred):
        return any(pred(c) for c in self.r.calls)

    def test_recheck_arp_true_fails_takeover(self):
        self.snaps()
        self.arp_seq = [0, 1]
        with self.assertLogs('barstandby.failover', level='WARNING') as lg:
            p = self.go()
        self.assertEqual((p['state'], p['error']), ('failed', 'takeover_ip'))
        self.assertFalse(self.has(lambda c: c[:3] == ['ip', 'addr', 'add']))
        self.assertFalse(self.has(lambda c: c[:2] == ['arping', '-U']))
        self.assertIn(TIMERS_START, self.r.calls)
        self.assertEqual(len(self.sent), 1)

    def test_start_app_failure_rolls_back(self):
        self.snaps()
        self.health = False
        self.ip_show = b'inet MAIN_IP/24'
        p = self.go()
        self.assertEqual(p['error'], 'start_app')
        self.assertTrue(self.has(lambda c: c[-3:] == COMPOSE_STOP))
        self.assertIn(['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0'], self.r.calls)
        self.assertIn(TIMERS_START, self.r.calls)
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertFalse(self.cfg.active_file.exists())
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])

    def test_sigterm_during_http_get_still_rolls_back(self):
        # systemd の時間切れ（SIGTERM）が「例外を握る所」の最中に来ても、握りつぶされず巻き戻しに進む
        self.snaps()
        self.ip_show = b'inet MAIN_IP/24'
        timers = []

        def slow_get(url):
            timers.append(threading.Timer(0.3, os.kill, (os.getpid(), signal.SIGTERM)))
            timers[0].start()
            try:
                time.sleep(5)
            except Exception:  # noqa: BLE001 probe.http_ok と同じ広い except の形
                return False
            return True

        previous = install_sigterm_as_exception()
        self.addCleanup(signal.signal, signal.SIGTERM, previous)
        r = self.runner()
        self.r = r
        p = failover.run_failover(self.cfg, runner=r, http_get=slow_get, alerts=self.alerts,
                                  now_fn=lambda: NOW, sleep=lambda s: None)
        self.assertEqual(len(timers), 1)  # 握りつぶされず、1回目で手順が失敗扱いになる
        self.assertEqual((p['state'], p['error']), ('failed', 'start_app'))
        self.assertTrue(self.has(lambda c: c[-3:] == COMPOSE_STOP))
        self.assertIn(['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0'], r.calls)
        self.assertIn(TIMERS_START, r.calls)
        self.assertLess(r.calls.index(['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0']),
                        next(i for i, c in enumerate(r.calls) if c[-3:] == COMPOSE_STOP))
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertIn('レジを起動する', self.sent[0])
        self.assertFalse(self.cfg.active_file.exists())
        self.assertFalse(failover.lock_path(self.cfg).exists())

    def _sigterm_later(self, delay=0.3):
        t = threading.Timer(delay, os.kill, (os.getpid(), signal.SIGTERM))
        self.addCleanup(t.cancel)
        t.start()

    def _install_sigterm(self):
        previous = install_sigterm_as_exception()
        self.addCleanup(signal.signal, signal.SIGTERM, previous)

    def test_sigterm_during_rollback_still_cleans_up(self):
        # 普通の失敗のあとの巻き戻しの最中に止められても、IP の解除・タイマーの再開・失敗の通知を済ませる
        self.snaps()
        self.health = False
        self.ip_show = b'inet MAIN_IP/24'

        def hook(argv):
            if argv[-3:] == COMPOSE_STOP:
                self._sigterm_later()
                time.sleep(5)
        self.compose_hook = hook
        self._install_sigterm()
        p = self.go()
        c = self.r.calls
        self.assertEqual((p['state'], p['error']), ('failed', 'start_app'))
        delc = ['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0']
        self.assertIn(delc, c)
        self.assertLess(c.index(delc), next(i for i, x in enumerate(c) if x[-3:] == COMPOSE_STOP))
        self.assertIn(TIMERS_START, c)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertFalse(failover.lock_path(self.cfg).exists())
        self.assertFalse(self.cfg.active_file.exists())

    def test_save_failure_between_steps_rolls_back(self):
        # takeover_ip のあとの手順の「実行中」の印を保存できなくても、その手順の失敗として巻き戻す
        self.snaps()
        self.ip_show = b'inet MAIN_IP/24'
        real = failover.state.write_json

        def flaky(path, obj, *a, **kw):
            if Path(path) == failover.progress_path(self.cfg):
                steps = {x['key']: x['status'] for x in obj['steps']}
                if steps.get('start_app') == 'running' and obj['state'] == 'running':
                    raise OSError('disk full')
            return real(path, obj, *a, **kw)
        with mock.patch.object(failover.state, 'write_json', flaky):
            p = self.go()
        c = self.r.calls
        self.assertEqual(p['state'], 'failed')
        self.assertIn(['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0'], c)
        self.assertTrue(any(x[-3:] == COMPOSE_STOP for x in c))
        self.assertIn(TIMERS_START, c)
        self.assertEqual(len(self.sent), 1)
        self.assertIn('<@x>', self.sent[0])
        self.assertFalse(self.cfg.active_file.exists())

    def test_failed_notice_resent_after_sigterm(self):
        self.snaps()
        self.health = False
        self._install_sigterm()
        got = []

        def send(text):
            if not got and not getattr(self, '_slept', False):
                self._slept = True
                self._sigterm_later(0.2)
                time.sleep(5)  # ここで止められる
            got.append(text)
            return True
        self.alerts = AlertBook(self.cfg.state_dir / 'alerts.json', send, mention='<@x>')
        p = self.go()
        self.assertEqual(p['state'], 'failed')
        self.assertEqual(len(got), 1)
        self.assertIn('<@x>', got[0])
        self.assertIn('レジを起動する', got[0])

    def test_rollback_failure_does_not_stop(self):
        self.snaps()
        self.health = False
        self.ip_show = b'inet MAIN_IP/24'
        self.ip_del_rc = 1
        self.compose_fail = 'stop'
        with self.assertLogs('barstandby.failover', level='WARNING') as lg:
            p = self.go()
        self.assertEqual(p['state'], 'failed')
        self.assertIn(TIMERS_START, self.r.calls)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(any('巻き戻し' in m for m in lg.output))

    def test_restore_failure_only_restarts_timers(self):
        p = self.go()  # 写しが無い
        self.assertEqual(p['error'], 'restore')
        self.assertFalse(self.has(lambda c: c[-3:] == COMPOSE_STOP))
        self.assertFalse(self.has(lambda c: c[:3] == ['ip', 'addr', 'del']))
        self.assertIn(TIMERS_START, self.r.calls)

    def test_safety_failure_does_no_rollback(self):
        self.arp = 1
        p = self.go()
        self.assertEqual(p['error'], 'safety')
        self.assertEqual(len(self.r.calls), 1)
        self.assertNotIn(TIMERS_START, self.r.calls)

    def test_mark_active_failure_keeps_ip_and_app(self):
        self.snaps()
        self.systemctl_fail = True
        p = self.go()
        self.assertEqual(p['error'], 'mark_active')
        self.assertTrue(self.cfg.active_file.exists())
        self.assertFalse(self.has(lambda c: c[-3:] == COMPOSE_STOP))
        self.assertFalse(self.has(lambda c: c[:3] == ['ip', 'addr', 'del']))

    def test_failure_is_logged_with_key_and_reason_only(self):
        self.snaps()
        self.health = False
        with self.assertLogs('barstandby.failover', level='WARNING') as lg:
            self.go()
        text = '\n'.join(lg.output)
        self.assertIn('start_app', text)
        self.assertIn('app not healthy', text)
        for secret in ('MAIN_IP', 'docker', '/api/tables'):
            self.assertNotIn(secret, text)

    def test_step_exception_logs_type_name(self):
        self.snaps()
        self.raise_in = 'systemctl'
        with self.assertLogs('barstandby.failover', level='WARNING') as lg:
            self.go()
        self.assertIn('RuntimeError', '\n'.join(lg.output))
        self.assertNotIn('boom', '\n'.join(lg.output))

    def test_restore_snapshot_failure_logged(self):
        self.snaps()
        self.restore_rc = [1, 0]
        with self.assertLogs('barstandby.failover', level='WARNING') as lg:
            self.go()
        self.assertIn(NAMES[1], '\n'.join(lg.output))
        self.assertIn('exit:1', '\n'.join(lg.output))


class BootBase(Base):
    def setUp(self):
        super().setUp()
        self.sleeps = []           # 偽の sleep に渡された秒
        self.carrier = ['1']       # 読むたびに先頭から返す（最後の1つは返し続ける）。例外を入れると投げる
        self.carrier_paths = []

    def read_text(self, path):
        self.carrier_paths.append(path)
        v = self.carrier.pop(0) if len(self.carrier) > 1 else self.carrier[0]
        if isinstance(v, BaseException):
            raise v
        return v

    def boot(self, r=None):
        self.r = r or self.runner()
        return failover.run_boot(self.cfg, runner=self.r, alerts=self.alerts, now=NOW,
                                 sleep=self.sleeps.append, read_text=self.read_text)

    def activate(self):
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.active_file.write_text('{}')

    def arp_d(self):
        return [a for a in self.r.calls if a[:2] == ['arping', '-D']]


class BootTest(BootBase):
    def test_standby_when_not_active(self):
        self.assertEqual(self.boot(), 'standby')
        self.assertEqual(self.r.calls, [])
        self.assertEqual((self.carrier_paths, self.sleeps), ([], []))

    def test_boot_restores_when_main_absent(self):
        self.activate()
        self.assertEqual(self.boot(), 'restored')
        c = self.r.calls
        self.assertIn(['ip', 'addr', 'add', 'MAIN_IP/24', 'dev', 'eth0'], c)
        self.assertTrue(any(a[:2] == ['arping', '-U'] for a in c))
        self.assertEqual(c[-1][-3:], ['up', '-d', '--no-build'])
        self.assertEqual(len(self.arp_d()), 2)  # 「いない」が2回続いてから名乗る
        self.assertEqual(self.sleeps, [5])
        self.assertEqual(self.sent, [])

    def test_boot_does_not_add_ip_twice(self):
        self.activate()
        self.ip_show = b'inet MAIN_IP/24'
        self.assertEqual(self.boot(), 'restored')
        self.assertFalse(any(a[:3] == ['ip', 'addr', 'add'] for a in self.r.calls))

    def test_boot_waits_for_carrier_before_arp(self):
        self.activate()
        self.carrier = ['0\n', '0\n', '1\n']
        self.assertEqual(self.boot(), 'restored')
        self.assertEqual(self.carrier_paths, ['/sys/class/net/eth0/carrier'] * 3)
        self.assertEqual(self.sleeps, [2, 2, 5])  # リンクを2秒おきに待ってから、ARP を5秒おきに

    def test_boot_carrier_wait_is_at_most_30s(self):
        self.activate()
        self.carrier = ['0\n']
        self.assertEqual(self.boot(), 'restored')
        self.assertEqual(self.sleeps, [2] * 15 + [5])
        self.assertEqual(len(self.carrier_paths), 16)

    def test_boot_unreadable_carrier_goes_on(self):
        self.activate()
        self.carrier = [OSError(22, 'Invalid argument')]
        self.assertEqual(self.boot(), 'restored')
        self.assertEqual(len(self.carrier_paths), 1)
        self.assertEqual(self.sleeps, [5])

    def test_boot_unknown_then_absent_twice_restores(self):
        # 最後の確認の担当の試しと同じ流れ（最初は確かめられず、次から「いない」）
        self.activate()
        self.arp_seq = [2, 0, 0]
        self.assertEqual(self.boot(), 'restored')
        self.assertEqual(len(self.arp_d()), 3)
        self.assertEqual(self.sleeps, [5, 5])
        self.assertIn(['ip', 'addr', 'add', 'MAIN_IP/24', 'dev', 'eth0'], self.r.calls)
        self.assertEqual(self.r.calls[-1][-3:], ['up', '-d', '--no-build'])

    def test_boot_absent_must_be_twice_in_a_row(self):
        self.activate()
        self.arp_seq = [0, 2, 0, 0]
        self.assertEqual(self.boot(), 'restored')
        self.assertEqual(len(self.arp_d()), 4)

    def test_boot_does_not_take_ip_when_main_present(self):
        self.activate()
        self.arp = 1
        self.assertEqual(self.boot(), 'conflict')
        self.assertFalse(any(a[:2] == ['ip', 'addr'] for a in self.r.calls))
        self.assertEqual(len(self.arp_d()), 1)  # 1回でもいれば止める
        self.assertEqual(self.sent, ['<@x> 店内で IP アドレスがぶつかっています（メイン機の IP）。オーナーに連絡してください。'])
        self.assertTrue(self.alerts.is_active('ip_conflict'))

    def test_boot_absent_then_present_does_not_take_ip(self):
        self.activate()
        self.arp_seq = [0, 1]
        self.assertEqual(self.boot(), 'conflict')
        self.assertFalse(any(a[0] == 'ip' for a in self.r.calls))
        self.assertFalse(any(a[:2] == ['docker', 'compose'] for a in self.r.calls))
        self.assertTrue(self.alerts.is_active('ip_conflict'))

    def test_boot_unknown_six_times_is_unknown_without_conflict(self):
        self.activate()
        self.arp = 2
        self.assertEqual(self.boot(), 'unknown')
        self.assertEqual(len(self.arp_d()), 6)
        self.assertEqual(self.sleeps, [5] * 5)
        self.assertFalse(any(a[0] == 'ip' for a in self.r.calls))
        self.assertFalse(any(a[:2] == ['docker', 'compose'] for a in self.r.calls))
        self.assertEqual(self.sent, [])  # 確かめられないことを「ぶつかっています」とは言わない
        self.assertFalse(self.alerts.is_active('ip_conflict'))


BOOT_FAILED = '<@x> 予備機を再起動しましたが、レジを戻せませんでした。オーナーに連絡してください。'


class BootNoticeTest(BootBase):
    """bar-pos-standby boot の知らせの部分（最後の確認の A4）。"""

    def run_cli_boot(self):
        self.r = self.runner()
        return boot_and_notify(self.cfg, runner=self.r, alerts=self.alerts, now=NOW,
                               sleep=self.sleeps.append, read_text=self.read_text)

    def test_exception_sends_one_mention_notice(self):
        self.activate()
        self.compose_fail = 'up'
        with self.assertLogs('barstandby.cli', 'ERROR') as lg:
            code = self.run_cli_boot()
        self.assertEqual(code, 1)
        self.assertEqual(self.sent, [BOOT_FAILED])
        text = '\n'.join(lg.output)
        self.assertIn('RuntimeError', text)
        self.assertNotIn('レジの起動に失敗しました', text)  # 例外の文面は出さない（型名だけ）

    def test_ip_failure_is_also_notified(self):
        self.activate()
        r = self.runner()
        r.rules = [(p, x) for p, x in r.rules if p != ['ip', '-o']] + [(['ip', '-o'], Result(1, b'', b''))]
        self.r = r
        with self.assertLogs('barstandby.cli', 'ERROR'):
            code = boot_and_notify(self.cfg, runner=r, alerts=self.alerts, now=NOW,
                                   sleep=self.sleeps.append, read_text=self.read_text)
        self.assertEqual(code, 1)
        self.assertEqual(self.sent, [BOOT_FAILED])

    def test_unknown_and_restored_are_zero_and_silent(self):
        self.activate()
        self.arp = 2
        self.assertEqual(self.run_cli_boot(), 0)
        self.arp = 0
        self.assertEqual(self.run_cli_boot(), 0)
        self.assertEqual(self.sent, [])

    def test_conflict_is_zero(self):
        self.activate()
        self.arp = 1
        self.assertEqual(self.run_cli_boot(), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn('レジを戻せませんでした', self.sent[0])


class DemoteTest(Base):
    def demote(self):
        self.r = self.runner()
        return failover.run_demote(self.cfg, runner=self.r, alerts=self.alerts, now=NOW)

    def activate(self):
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        self.cfg.active_file.write_text('{}')
        self.alerts.fire('active_on_standby', 'x', NOW)
        self.sent.clear()

    def test_demote(self):
        self.activate()
        self.ip_show = b'inet MAIN_IP/24'
        self.demote()
        c = self.r.calls
        self.assertEqual(c[0][-3:], ['stop', 'server', 'client'])
        self.assertIn(['ip', 'addr', 'del', 'MAIN_IP/24', 'dev', 'eth0'], c)
        self.assertFalse(self.cfg.active_file.exists())
        self.assertTrue((self.cfg.state_dir / 'active.json.ended-20261210T213000').exists())
        self.assertFalse(self.alerts.is_active('active_on_standby'))
        self.assertEqual(len(self.sent), 1)

    def test_demote_skips_del_when_ip_not_held(self):
        self.activate()
        self.demote()
        self.assertFalse(any(a[:3] == ['ip', 'addr', 'del'] for a in self.r.calls))
        self.assertFalse(self.cfg.active_file.exists())

    def test_demote_requires_active(self):
        self.r = self.runner()
        with self.assertRaises(RuntimeError):
            failover.run_demote(self.cfg, runner=self.r, alerts=self.alerts, now=NOW)
        self.assertEqual(self.r.calls, [])

    def test_demote_stop_failure_keeps_active(self):
        self.activate()
        self.compose_fail = 'stop'
        with self.assertRaises(RuntimeError):
            self.demote()
        self.assertTrue(self.cfg.active_file.exists())
        self.assertFalse(any(a[:2] == ['ip', 'addr'] for a in self.r.calls))

    def test_demote_ip_del_failure_keeps_active(self):
        self.activate()
        self.ip_show = b'inet MAIN_IP/24'
        self.ip_del_rc = 2
        with self.assertRaises(RuntimeError):
            self.demote()
        self.assertTrue(self.cfg.active_file.exists())
        self.assertTrue(self.alerts.is_active('active_on_standby'))


if __name__ == '__main__':
    unittest.main()
