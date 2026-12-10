"""結合試験: 既存の bar-pos-postgres に一時 DB（standby_it_*）だけを作り、写し→戻し→読み出しを本物で通す。

BARSTANDBY_IT=1 のときだけ走る。bardb・bardb_check には一切触れない。
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from barstandby import db, snapshots
from barstandby.runner import Runner
from barstandby.transport import LocalTransport
from tests.helpers import at, make_config

REPO = Path(__file__).resolve().parents[3]
SRC = 'standby_it_src'
DST = 'standby_it_dst'
ROLE = 'standby_it_restorer'
CONTAINER = 'bar-pos-postgres'

SEED_SQL = """
INSERT INTO tables (name, table_type, status) VALUES ('IT卓1', 'table', 'occupied'), ('IT卓2', 'table', 'available');
INSERT INTO categories (name, sort_order) VALUES ('ITカテゴリ', 1);
INSERT INTO menu_items (category_id, name, base_price, current_price, min_price, max_price)
  SELECT id, 'ITビール', 600, 600, 600, 600 FROM categories WHERE name = 'ITカテゴリ';
INSERT INTO orders (table_id, status, total_amount, guest_count) SELECT id, 'open', 1500, 2 FROM tables WHERE name = 'IT卓1';
INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price, item_name) SELECT o.id, m.id, 1, 600, 'ITビール' FROM orders o, menu_items m;
INSERT INTO system_settings (key, value) VALUES ('it_marker', '1') ON CONFLICT (key) DO NOTHING;
"""


def _drop(runner, cfg, name):
    # 一時 DB の名前だけを消す（bardb などを消さないための二重の確認）
    assert name.startswith('standby_it_')
    db.psql(runner, cfg, 'postgres', f'DROP DATABASE IF EXISTS {name} WITH (FORCE)')


@unittest.skipUnless(os.environ.get('BARSTANDBY_IT') == '1',
                     'ユーザーの了承後に BARSTANDBY_IT=1 で走らせる')
class PgIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for name in (SRC, DST):
            assert name.startswith('standby_it_')
        running = subprocess.run(
            ['docker', 'inspect', '-f', '{{.State.Running}}', CONTAINER],
            capture_output=True, text=True)
        if running.stdout.strip() != 'true':
            raise unittest.SkipTest('bar-pos-postgres が動いていません')
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.tmp = Path(tmp.name)
        cls.runner = Runner()
        docker = shutil.which('docker')
        assert ROLE.startswith('standby_it_')
        cls.cfg = make_config(cls.tmp, export_script=REPO / 'deploy/standby/main/bar-pos-export',
                              check_role=ROLE)
        cls.settings = cls.tmp / 'export-settings.json'
        cls.settings.write_text(json.dumps({
            'container': CONTAINER, 'db_user': 'bar', 'db_name': SRC, 'docker': docker}))
        db.ensure_role(cls.runner, cls.cfg, ROLE)
        # DB の DROP（後から登録＝先に流れる）のあとに role が消える順にする
        cls.addClassCleanup(db.psql, cls.runner, cls.cfg, 'postgres', f'DROP ROLE IF EXISTS {ROLE}')
        for name in (SRC, DST):
            db.recreate_database(cls.runner, cls.cfg, name)
            # 途中で失敗しても消えるよう、作った直後に登録する
            cls.addClassCleanup(_drop, cls.runner, cls.cfg, name)
        schema = REPO / 'server/db/schema.sql'
        res = cls.runner.run(
            ['docker', 'exec', '-i', CONTAINER, 'psql', '-U', 'bar', '-d', SRC, '-v', 'ON_ERROR_STOP=1'],
            timeout=120, stdin_path=schema)
        assert res.returncode == 0, res.stderr.decode('utf-8', 'replace')
        res = db.psql(cls.runner, cls.cfg, SRC, SEED_SQL)
        assert res.returncode == 0, res.stderr.decode('utf-8', 'replace')

    def setUp(self):
        db.recreate_database(self.runner, self.cfg, DST)
        # 写しの置き場所は試験ごとに分ける（同じ LSN だと 2 回目が unchanged になるため）
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        self.cfg = make_config(d, export_script=REPO / 'deploy/standby/main/bar-pos-export',
                               check_role=ROLE)

    def _pull(self):
        transport = LocalTransport(self.cfg, self.runner, settings_path=self.settings)
        out = snapshots.pull_db(self.cfg, transport, at(2026, 12, 10, 21, 0))
        self.assertEqual(out.kind, 'new', out.reason)
        return snapshots.latest(self.cfg)

    def test_pull_restore_and_read_back(self):
        snap = self._pull()
        res = db.restore_dump(self.runner, self.cfg, snap.path, DST)
        self.assertEqual(res.returncode, 0, res.stderr.decode('utf-8', 'replace'))
        c = db.table_counts(self.runner, self.cfg, DST)
        self.assertEqual((c['tables'], c['orders'], c['order_items'], c['menu_items']), (2, 1, 1, 1))
        self.assertGreaterEqual(c['system_settings'], 1)
        rows = db.open_tables(self.runner, self.cfg, DST)
        self.assertEqual([(r['name'], r['guest_count'], r['total']) for r in rows], [('IT卓1', 2, 1500.0)])
        self.assertRegex(rows[0]['last_order'], r'^\d\d:\d\d$')

    def test_truncated_dump_fails_restore(self):
        snap = self._pull()
        data = snap.path.read_bytes()
        broken = self.tmp / 'broken.dump'
        broken.write_bytes(data[:len(data) // 2])
        res = db.restore_dump(self.runner, self.cfg, broken, DST)
        self.assertNotEqual(res.returncode, 0)

    def test_restricted_restore_reads_back(self):
        snap = self._pull()
        db.recreate_database(self.runner, self.cfg, DST, owner=ROLE)
        res = db.restore_dump(self.runner, self.cfg, snap.path, DST, user=ROLE)
        self.assertEqual(res.returncode, 0, res.stderr.decode('utf-8', 'replace'))
        c = db.table_counts(self.runner, self.cfg, DST, user=ROLE)
        self.assertEqual((c['tables'], c['orders'], c['order_items'], c['menu_items']), (2, 1, 1, 1))
        self.assertGreaterEqual(c['system_settings'], 1)

    def test_superuser_only_object_fails_restricted_restore(self):
        # internal 言語の関数は管理者でしか作れない＝絞ったユーザーの復元では失敗するはず
        res = db.psql(self.runner, self.cfg, SRC,
                      "CREATE FUNCTION standby_it_evil(integer) RETURNS integer "
                      "LANGUAGE internal STRICT AS 'int4abs'")
        self.assertEqual(res.returncode, 0, res.stderr.decode('utf-8', 'replace'))
        self.addCleanup(db.psql, self.runner, self.cfg, SRC,
                        'DROP FUNCTION IF EXISTS standby_it_evil(integer)')
        snap = self._pull()
        db.recreate_database(self.runner, self.cfg, DST, owner=ROLE)
        res = db.restore_dump(self.runner, self.cfg, snap.path, DST, user=ROLE)
        self.assertNotEqual(res.returncode, 0)


if __name__ == '__main__':
    unittest.main()
