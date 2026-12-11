"""土台（設定・秘密・状態ファイル・外部コマンド・時計）の単体テスト。"""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from barstandby import state
from barstandby.clock import md_hm
from barstandby.config import ConfigError, load_config, load_secrets
from barstandby.runner import Runner
from tests.helpers import at

EXAMPLE = Path(__file__).resolve().parent.parent / 'standby.conf.example'


class FoundationTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.addCleanup(self._td.cleanup)

    def _secrets(self, text, mode=0o600):
        p = self.tmp / 'secrets.conf'
        p.write_text(text)
        os.chmod(p, mode)
        return p

    def test_example_config_loads(self):
        c = load_config(EXAMPLE)
        self.assertEqual((c.main_ip, c.ssh_user, c.standby_ip), ('MAIN_IP', '<export-user>', 'STANDBY_IP'))
        self.assertEqual((c.keep_all_hours, c.keep_hourly_hours, c.keep_daily_days, c.day_boundary_hour), (2, 48, 30, 9))
        self.assertEqual((c.main_down_after, c.remind_minutes, c.pull_stale_minutes, c.disk_free_min_pct), (3, 60, 5, 15))
        self.assertEqual((c.pin_max_failures, c.pin_lock_minutes, c.web_port), (5, 5, 8080))
        self.assertEqual(c.main_health_url, 'http://MAIN_IP/api/tables')

    def test_missing_required_key(self):
        p = self.tmp / 'c.conf'
        p.write_text('[main]\nssh_user = u\n[standby]\nip = S\n')
        with self.assertRaises(ConfigError) as cm:
            load_config(p)
        self.assertEqual(cm.exception.key, 'main.ip')

    def test_check_names_must_not_be_production(self):
        # 毎時の確認は check_db_name を消して作り直し、check_role の権限を絞る。本番と同じ名前は受け付けない
        db_same = '確認用の DB 名（check_db_name）が本番の DB 名（db_name）と同じです'
        role_same = '確認用の DB ユーザー（check_role）が本番の DB ユーザーか postgres と同じです'
        cases = [
            ('check_db_name = bardb\n', db_same, 'standby.check_db_name', 'bardb'),
            ('db_name = shopdb\ncheck_db_name = shopdb\n', db_same, 'standby.check_db_name', 'shopdb'),
            ('check_role = bar\n', role_same, 'standby.check_role', None),
            ('db_user = owner1\ncheck_role = owner1\n', role_same, 'standby.check_role', 'owner1'),
            ('check_role = postgres\n', role_same, 'standby.check_role', None),
        ]
        p = self.tmp / 'c.conf'
        for extra, message, key, value in cases:
            with self.subTest(extra=extra):
                p.write_text('[main]\nip = MAIN_IP\nssh_user = <export-user>\n[standby]\nip = STANDBY_IP\n' + extra)
                with self.assertRaises(ConfigError) as cm:
                    load_config(p)
                self.assertEqual(str(cm.exception), message)  # 文に値は入れない
                self.assertEqual(cm.exception.key, key)
                if value:
                    self.assertNotIn(value, str(cm.exception))
        # 別の名前なら通る
        p.write_text('[main]\nip = MAIN_IP\nssh_user = <export-user>\n[standby]\nip = STANDBY_IP\n'
                     'db_name = shopdb\ncheck_db_name = bardb\ndb_user = owner1\ncheck_role = bar\n')
        c = load_config(p)
        self.assertEqual((c.check_db_name, c.check_role), ('bardb', 'bar'))

    def test_secrets_must_be_private(self):
        p = self._secrets('[discord]\nwebhook_url =\n', 0o640)
        with self.assertRaises(ConfigError):
            load_secrets(p)

    def test_secrets_bad_url_not_echoed(self):
        p = self._secrets('[discord]\nwebhook_url = https://evil.example/x?t=SECRETTOKEN\n')
        with self.assertRaises(ConfigError) as cm:
            load_secrets(p)
        self.assertNotIn('SECRETTOKEN', str(cm.exception))
        self.assertNotIn('SECRETTOKEN', cm.exception.key)

    def test_secrets_valid(self):
        p = self._secrets('[discord]\nwebhook_url = https://discord.com/api/webhooks/1/abc\nmention = <@1>\n'
                          '[healthcheck]\nping_url = https://hc-ping.com/uuid\n')
        s = load_secrets(p)
        self.assertEqual(s.discord_webhook_url, 'https://discord.com/api/webhooks/1/abc')
        self.assertEqual(s.healthcheck_ping_url, 'https://hc-ping.com/uuid')
        self.assertEqual(s.discord_mention, '<@1>')

    def test_secrets_empty_is_none(self):
        s = load_secrets(self._secrets('[discord]\nwebhook_url =\n'))
        self.assertIsNone(s.discord_webhook_url)
        self.assertIsNone(s.healthcheck_ping_url)

    def test_write_json_is_atomic(self):
        p = self.tmp / 'sub' / 'a.json'
        state.write_json(p, {'a': 1})
        with mock.patch('barstandby.state.json.dump', side_effect=RuntimeError('途中で失敗')):
            with self.assertRaises(RuntimeError):
                state.write_json(p, {'a': 2})
        self.assertEqual(json.loads(p.read_text()), {'a': 1})
        self.assertEqual([x.name for x in p.parent.iterdir()], ['a.json'])
        self.assertEqual(state.read_json(self.tmp / 'none.json', 'd'), 'd')

    def test_read_json_broken_bytes_is_default(self):
        # UTF-8 でないバイト（UnicodeDecodeError）も、壊れた JSON と同じく「無い」として扱う
        p = self.tmp / 'broken.json'
        for raw in (b'\xff\xfe\x00', b'{"a": "\xff"}', b'{broken'):
            with self.subTest(raw=raw):
                p.write_bytes(raw)
                self.assertEqual(state.read_json(p, 'd'), 'd')

    def test_runner_timeout_is_124(self):
        self.assertEqual(Runner().run(['sleep', '5'], timeout=0.2).returncode, 124)

    def test_runner_missing_command_is_127(self):
        self.assertEqual(Runner().run(['/nonexistent/cmd-xyz'], timeout=1).returncode, 127)

    def test_runner_env_adds_to_environment(self):
        r = Runner().run(['sh', '-c', 'echo "$FOO-$HOME"'], timeout=5, env={'FOO': 'bar'})
        self.assertTrue(r.stdout.decode().startswith('bar-'))
        self.assertGreater(len(r.stdout.decode().strip()), 4)

    def test_runner_clean_env(self):
        # clean_env=True は渡した env だけで動かす（呼び出し元の環境変数を子へ漏らさない）
        code = 'import os;print(os.environ.get("BARSTANDBY_TEST_LEAK"), os.environ.get("BARSTANDBY_KEEP"))'
        with mock.patch.dict(os.environ, {'BARSTANDBY_TEST_LEAK': '1'}):
            clean = Runner().run([sys.executable, '-c', code], timeout=10, clean_env=True,
                                 env={'PATH': os.environ['PATH'], 'BARSTANDBY_KEEP': '1'})
            inherit = Runner().run([sys.executable, '-c', code], timeout=10,
                                   env={'BARSTANDBY_KEEP': '1'})
        self.assertEqual(clean.stdout.decode().strip(), 'None 1')
        self.assertEqual(inherit.stdout.decode().strip(), '1 1')

    def test_runner_run_to_file(self):
        dest = self.tmp / 'out.bin'
        r = Runner().run_to_file(['sh', '-c', 'echo hi; echo err >&2'], dest, timeout=5)
        self.assertEqual((r.returncode, dest.read_bytes(), r.stderr), (0, b'hi\n', b'err\n'))

    def test_runner_run_to_file_is_0600(self):
        # 写しは DB 丸ごと。作った時点から自分だけが読める権限にする（既存ファイルも締め直す）
        dest = self.tmp / 'new.bin'
        Runner().run_to_file([sys.executable, '-c', 'print(1)'], dest, timeout=10)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o600)
        old = self.tmp / 'old.bin'
        old.write_bytes(b'x')
        os.chmod(old, 0o644)
        Runner().run_to_file([sys.executable, '-c', 'print(1)'], old, timeout=10)
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o600)

    def test_md_hm(self):
        self.assertEqual(md_hm(at(2026, 12, 10, 21, 6)), '12/10 21:06')


if __name__ == '__main__':
    unittest.main()
