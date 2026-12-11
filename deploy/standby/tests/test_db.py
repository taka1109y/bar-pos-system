"""予備機の DB 操作（db.py）と、写しを戻して確かめる処理（restorecheck.py）の単体テスト。"""
import dataclasses
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import barstandby.__main__ as cli_main
from barstandby import db, restorecheck, snapshots
from barstandby.alerts import AlertBook
from barstandby.runner import Result
from barstandby.state import read_json, write_json
from tests.helpers import FakeRunner, at, make_config

T0 = at(2026, 12, 10, 21, 30)
OK = Result(0, b'', b'')
COUNTS = {'tables': 3, 'menu_items': 5, 'orders': 2, 'order_items': 4, 'system_settings': 6}


def counts_reply(counts):
    return Result(0, (json.dumps(counts) + '\n').encode(), b'')


class DbFunctionsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = make_config(Path(tmp.name))

    def test_recreate_uses_force_and_owner(self):
        r = FakeRunner([(['docker'], OK)])
        db.recreate_database(r, self.cfg, 'bardb_check')
        self.assertEqual(r.calls[0][-1], 'DROP DATABASE IF EXISTS bardb_check WITH (FORCE)')
        self.assertEqual(r.calls[1][-1], 'CREATE DATABASE bardb_check OWNER bar')
        self.assertEqual(r.calls[0][:8], ['docker', 'exec', '-i', 'bar-pos-postgres', 'psql', '-U', 'bar', '-d'])
        self.assertEqual(r.calls[0][8], 'postgres')

    def test_recreate_rejects_bad_name(self):
        r = FakeRunner([(['docker'], OK)])
        with self.assertRaises(ValueError):
            db.recreate_database(r, self.cfg, 'x; drop')
        self.assertEqual(r.calls, [])

    def test_recreate_rejects_bad_user(self):
        import dataclasses
        cfg = dataclasses.replace(self.cfg, db_user='bar; drop')
        r = FakeRunner([(['docker'], OK)])
        with self.assertRaises(ValueError):
            db.recreate_database(r, cfg, 'bardb_check')
        self.assertEqual(r.calls, [])

    def test_ensure_role_two_statements(self):
        r = FakeRunner([(['docker'], OK)])
        db.ensure_role(r, self.cfg, 'barstandby_check')
        self.assertEqual(len(r.calls), 2)
        self.assertIn('CREATE ROLE barstandby_check LOGIN', r.calls[0][-1])
        self.assertIn('pg_roles', r.calls[0][-1])
        self.assertEqual(r.calls[1][-1], 'ALTER ROLE barstandby_check LOGIN NOSUPERUSER NOCREATEDB '
                                         'NOCREATEROLE NOREPLICATION NOBYPASSRLS')
        self.assertEqual(r.calls[0][r.calls[0].index('-d') + 1], 'postgres')
        self.assertEqual(r.calls[0][r.calls[0].index('-U') + 1], 'bar')

    def test_ensure_role_rejects_bad_name_and_failure(self):
        r = FakeRunner([(['docker'], OK)])
        with self.assertRaises(ValueError):
            db.ensure_role(r, self.cfg, "x'; drop")
        self.assertEqual(r.calls, [])
        r = FakeRunner([(['docker'], Result(1, b'', b''))])
        with self.assertRaises(db.DbError):
            db.ensure_role(r, self.cfg, 'barstandby_check')

    def test_recreate_with_owner_and_restricted_restore(self):
        r = FakeRunner([(['docker'], OK)])
        db.recreate_database(r, self.cfg, 'bardb_check', owner='barstandby_check')
        self.assertEqual(r.calls[1][-1], 'CREATE DATABASE bardb_check OWNER barstandby_check')
        with self.assertRaises(ValueError):
            db.recreate_database(r, self.cfg, 'bardb_check', owner='x; drop')
        db.restore_dump(r, self.cfg, Path('/x/a.dump'), 'bardb_check', user='barstandby_check')
        self.assertEqual(r.calls[-1], ['docker', 'exec', '-i', 'bar-pos-postgres', 'pg_restore', '-U',
                                       'barstandby_check', '-d', 'bardb_check', '--no-owner',
                                       '--no-privileges', '--exit-on-error'])

    def test_names_with_trailing_garbage_are_rejected(self):
        # re.match と $ だと末尾の改行が通る（'bardb_check\n'）。名前全体で確かめる
        r = FakeRunner([(['docker'], OK)])
        for bad in ('bardb_check\n', 'barstandby_check\n', 'bardb_check\nx', 'bardb_check '):
            with self.subTest(name=bad):
                with self.assertRaises(ValueError):
                    db.recreate_database(r, self.cfg, bad)
                with self.assertRaises(ValueError):
                    db.recreate_database(r, self.cfg, 'bardb_check', owner=bad)
                with self.assertRaises(ValueError):
                    db.ensure_role(r, self.cfg, bad)
        self.assertEqual(r.calls, [])

    def test_recreate_failure_raises(self):
        r = FakeRunner([(['docker'], Result(1, b'', b'boom'))])
        with self.assertRaises(db.DbError):
            db.recreate_database(r, self.cfg, 'bardb_check')

    def test_restore_streams_file(self):
        r = FakeRunner([(['docker'], OK)])
        dump = Path('/x/a.dump')
        db.restore_dump(r, self.cfg, dump, 'bardb_check')
        self.assertEqual(r.calls[0][-1], '--exit-on-error')
        self.assertEqual(r.kwargs[-1]['stdin_path'], dump)
        self.assertEqual(r.kwargs[-1]['timeout'], 600)

    def test_wait_ready_true_then_false(self):
        r = FakeRunner([(['docker'], OK)])
        self.assertTrue(db.wait_ready(r, self.cfg, sleep=lambda s: None))
        r = FakeRunner([(['docker'], Result(2, b'', b''))])
        self.assertFalse(db.wait_ready(r, self.cfg, timeout_s=6, sleep=lambda s: None))
        self.assertLessEqual(len(r.calls), 4)

    def test_table_counts_requires_all_keys(self):
        r = FakeRunner([(['docker'], counts_reply(COUNTS))])
        self.assertEqual(db.table_counts(r, self.cfg, 'x'), COUNTS)
        r = FakeRunner([(['docker'], counts_reply({'tables': 1}))])
        with self.assertRaises(db.DbError):
            db.table_counts(r, self.cfg, 'x')
        r = FakeRunner([(['docker'], Result(0, b'garbage', b''))])
        with self.assertRaises(db.DbError):
            db.table_counts(r, self.cfg, 'x')

    def test_open_tables_excludes_red_slips(self):
        # 赤伝票（再発行待ち）は status='open' のまま元の卓に残る。レジの卓一覧（server/routes/orders.js）と同じく
        # receipt_type が 'normal' か NULL のものだけを数える
        r = FakeRunner([(['docker'], Result(0, b'[]', b''))])
        self.assertEqual(db.open_tables(r, self.cfg, 'x'), [])
        sql = r.calls[0][-1]
        self.assertIn("WHERE o.status = 'open'", sql)
        self.assertIn("AND (o.receipt_type = 'normal' OR o.receipt_type IS NULL)", sql)

    def test_open_tables_and_version(self):
        rows = [{'id': 1, 'name': 'A', 'guest_count': 2, 'total': 1500.0, 'last_order': '21:05'}]
        r = FakeRunner([(['docker'], Result(0, json.dumps(rows).encode(), b''))])
        self.assertEqual(db.open_tables(r, self.cfg, 'x'), rows)
        r = FakeRunner([(['docker'], Result(0, b'160004\n', b''))])
        self.assertEqual(db.server_version_num(r, self.cfg), 160004)
        r = FakeRunner([(['docker'], Result(0, b'abc', b''))])
        self.assertIsNone(db.server_version_num(r, self.cfg))
        r = FakeRunner([(['docker'], Result(1, b'', b''))])
        self.assertIsNone(db.server_version_num(r, self.cfg))


class RestoreCheckTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = make_config(self.tmp)
        self.sent = []
        self.alerts = AlertBook(self.tmp / 'alerts.json', lambda t: self.sent.append(t) or True)
        self.counts = dict(COUNTS)
        self.restore_rc = 0

    def snap(self, name='20261210T210000_0-1000.dump'):
        self.cfg.snapshots_dir.mkdir(parents=True, exist_ok=True)
        (self.cfg.snapshots_dir / name).write_bytes(b'PGDMP')
        return name

    def runner(self):
        def psql(argv, kw):
            if 'json_build_object' in argv[-1]:
                return counts_reply(self.counts)
            return OK
        return FakeRunner([
            (['docker'], OK),
            (['docker', 'exec', '-i', 'bar-pos-postgres', 'psql'], psql),
            (['docker', 'exec', '-i', 'bar-pos-postgres', 'pg_restore'],
             lambda a, k: Result(self.restore_rc, b'', b'')),
        ])

    def check(self, now=T0, runner=None):
        return restorecheck.run_restore_check(self.cfg, runner or self.runner(), self.alerts, now)

    def state(self):
        return read_json(self.cfg.state_dir / 'restorecheck.json', {})

    def test_no_snapshot_skipped(self):
        o = self.check()
        self.assertEqual((o.kind, o.reason), ('skipped', 'no-snapshot'))
        self.assertEqual(self.state(), {})

    def test_check_ok_clears_alert(self):
        self.snap()
        self.alerts.fire('restore_check_failed', 'x', T0)
        self.sent.clear()
        o = self.check()
        self.assertEqual(o.kind, 'ok')
        self.assertEqual(o.counts, COUNTS)
        self.assertFalse(self.alerts.is_active('restore_check_failed'))
        self.assertEqual(self.sent, ['予備機の写しを戻す確認が通りました。'])
        st = self.state()
        self.assertEqual((st['last_checked_name'], st['last_result']), ('20261210T210000_0-1000.dump', 'ok'))
        self.assertEqual(st['counts'], COUNTS)

    def test_check_failed_fires_once(self):
        self.snap()
        self.restore_rc = 1
        o = self.check()
        self.assertEqual((o.kind, o.reason), ('failed', 'restore:exit:1'))
        self.check(T0 + timedelta(hours=1))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.state()['last_result'], 'failed')

    def test_check_skipped_when_already_checked(self):
        name = self.snap()
        self.check()
        r = self.runner()
        o = self.check(T0 + timedelta(hours=1), r)
        self.assertEqual((o.kind, o.name, o.reason), ('skipped', name, 'already-checked'))
        self.assertEqual(r.calls, [])

    def test_check_retries_same_snapshot_after_failure(self):
        name = self.snap()
        self.restore_rc = 1
        self.assertEqual(self.check().kind, 'failed')
        self.restore_rc = 0
        o = self.check(T0 + timedelta(hours=1))
        self.assertEqual((o.kind, o.name), ('ok', name))

    def test_check_runs_on_new_snapshot_59_minutes_later(self):
        self.snap()
        self.check()
        new = self.snap('20261210T213000_0-2000.dump')
        o = self.check(T0 + timedelta(minutes=59))
        self.assertEqual((o.kind, o.name), ('ok', new))

    def test_check_uses_restricted_role(self):
        self.snap()
        r = self.runner()
        self.assertEqual(self.check(runner=r).kind, 'ok')
        sqls = [c[-1] for c in r.calls]
        self.assertTrue(sqls[0].startswith('DO $$'))
        self.assertTrue(sqls[1].startswith('ALTER ROLE barstandby_check'))
        self.assertIn('CREATE DATABASE bardb_check OWNER barstandby_check', sqls)
        restore = [c for c in r.calls if 'pg_restore' in c][0]
        self.assertEqual(restore[restore.index('-U') + 1], 'barstandby_check')
        self.assertIn('--no-owner', restore)
        self.assertIn('--no-privileges', restore)
        counts = [c for c in r.calls if 'json_build_object' in c[-1]][0]
        self.assertEqual(counts[counts.index('-U') + 1], 'barstandby_check')

    def test_check_role_failure(self):
        self.snap()
        r = FakeRunner([(['docker'], Result(1, b'', b'down'))])
        o = self.check(runner=r)
        self.assertEqual((o.kind, o.reason), ('failed', 'role'))

    def test_check_requires_rows(self):
        self.snap()
        self.counts['tables'] = 0
        o = self.check()
        self.assertEqual((o.kind, o.reason), ('failed', 'empty'))
        self.counts.update(tables=1, system_settings=0)
        self.assertEqual(self.check().reason, 'empty')

    def test_check_counts_unreadable(self):
        self.snap()
        self.counts = {'tables': 1}
        self.assertEqual(self.check().reason, 'counts')

    def test_active_skips_without_touching_db(self):
        # 本番中は、営業中の postgres の上で戻さない（ランナーを呼ばない・知らせも記録も変えない）
        self.snap()
        self.restore_rc = 1
        self.check()  # 前の回の失敗が残っている
        before, sent_before = self.state(), list(self.sent)
        write_json(self.cfg.active_file, {'since': '2026-12-10T21:00:00+09:00'})
        r = FakeRunner([])  # 何か呼べば AssertionError
        o = restorecheck.run_restore_check(self.cfg, r, self.alerts, T0 + timedelta(hours=1))
        self.assertEqual((o.kind, o.reason), ('skipped', 'active'))
        self.assertEqual(r.calls, [])
        self.assertEqual(self.state(), before)
        self.assertTrue(self.alerts.is_active('restore_check_failed'))
        self.assertEqual(self.sent, sent_before)
        # 待機へ戻ったら、また確かめる
        self.cfg.active_file.unlink()
        self.restore_rc = 0
        self.assertEqual(self.check(T0 + timedelta(hours=2)).kind, 'ok')

    def test_restore_check_command_exits_zero_when_active(self):
        # 本物の docker を呼ばないよう、Runner と通知先を差し替えてコマンドの関数を呼ぶ
        self.snap()
        write_json(self.cfg.active_file, {'since': '2026-12-10T21:00:00+09:00'})
        r = FakeRunner([])
        with mock.patch.object(cli_main, 'Runner', return_value=r), \
                mock.patch.object(cli_main, '_notifier', return_value=(None, self.alerts)):
            rc = cli_main.cmd_restore_check(self.cfg, None)
        self.assertEqual(rc, 0)
        self.assertEqual(r.calls, [])
        self.assertEqual(self.sent, [])

    def test_unsafe_names_touch_no_db(self):
        # 設定の読み込みを通らない形（dataclasses.replace）でも、本番の DB・管理者には一切触らない
        name = self.snap()
        for over in ({'check_db_name': 'bardb'}, {'check_role': 'bar'}, {'check_role': 'postgres'}):
            with self.subTest(**over):
                cfg = dataclasses.replace(self.cfg, **over)
                r = FakeRunner([(['docker'], OK)])
                o = restorecheck.run_restore_check(cfg, r, self.alerts, T0)
                self.assertEqual((o.kind, o.name, o.reason), ('failed', name, 'unsafe_names'))
                self.assertEqual(r.calls, [])
        # 失敗として扱う（記録して知らせる）
        self.assertEqual(self.state()['last_result'], 'failed')
        self.assertTrue(self.alerts.is_active('restore_check_failed'))
        self.assertEqual(len(self.sent), 1)

    def test_check_recreate_failure(self):
        self.snap()
        # role の用意は通り、DB の作り直しだけ失敗する
        r = FakeRunner([(['docker'], lambda a, k: Result(1, b'', b'down') if 'DATABASE' in a[-1] else OK)])
        o = self.check(runner=r)
        self.assertEqual((o.kind, o.reason), ('failed', 'recreate'))


if __name__ == '__main__':
    unittest.main()
