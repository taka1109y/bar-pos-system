"""メイン機側の写し出しスクリプト bar-pos-export のテスト（偽の docker と一時の git リポジトリを使う）。"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'main' / 'bar-pos-export'
FAKE_DOCKER = ROOT / 'tests' / 'fakes' / 'fake_docker.py'


class ExportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.uploads = self.tmp / 'uploads'
        self.uploads.mkdir()
        self.repo = self.tmp / 'repo'
        self.repo.mkdir()
        # 全体の git 設定を変えずに、一時リポジトリへ空コミットを1つ作る
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        subprocess.run(
            ['git', '-C', str(self.repo), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
             'commit', '--allow-empty', '-q', '-m', 'init'], check=True)
        self.head = subprocess.run(
            ['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
            check=True, capture_output=True, text=True).stdout.strip()
        settings = self.tmp / 'settings.json'
        settings.write_text(json.dumps({
            'docker': str(FAKE_DOCKER), 'repo_dir': str(self.repo), 'disk_path': str(self.tmp)}))
        self.env = dict(os.environ, BARPOS_EXPORT_SETTINGS=str(settings), FAKE_UPLOADS=str(self.uploads))
        self.env.pop('FAKE_FAIL', None)
        self.env.pop('FAKE_DUMP', None)

    def export(self, *args, env=None):
        p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, env=env or self.env)
        return p.returncode, p.stdout, p.stderr.decode('utf-8', 'replace')

    def test_db_streams_dump_with_ok_trailer(self):
        rc, out, err = self.export('db')
        self.assertEqual((rc, out), (0, b'PGDMP-fake'))
        self.assertIn(f'BARPOS-EXPORT-OK sha256={hashlib.sha256(b"PGDMP-fake").hexdigest()} bytes=10 lsn=0/16B3748', err)
        self.assertTrue(err.rstrip('\n').splitlines()[-1].startswith('BARPOS-EXPORT-OK'))

    def test_db_large_dump_hash_matches(self):
        # Linux は環境変数1本の長さに上限（128KiB）があるので、64KiB を超え上限未満にする
        data = 'x' * 100000
        rc, out, err = self.export('db', env=dict(self.env, FAKE_DUMP=data))
        self.assertEqual((rc, out), (0, data.encode()))
        self.assertIn(f'sha256={hashlib.sha256(data.encode()).hexdigest()} bytes=100000 ', err)

    def test_db_failure_has_no_ok_trailer(self):
        rc, out, err = self.export('db', env=dict(self.env, FAKE_FAIL='pg_dump'))
        self.assertEqual(rc, 1)
        self.assertNotIn('BARPOS-EXPORT-OK', err)

    def test_lsn(self):
        rc, out, err = self.export('lsn')
        self.assertEqual((rc, out), (0, b'0/16B3748\n'))

    def test_status(self):
        rc, out, err = self.export('status')
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(d['commit'], self.head)
        self.assertEqual(d['pg_version_num'], 160014)
        self.assertTrue(0 <= d['disk_free_pct'] <= 100)
        self.assertEqual(out.count(b'\n'), 1)

    def test_status_fails_without_partial_json(self):
        settings = self.tmp / 'bad.json'
        settings.write_text(json.dumps({'docker': str(FAKE_DOCKER), 'repo_dir': str(self.tmp / 'nogit'),
                                        'disk_path': str(self.tmp)}))
        rc, out, err = self.export('status', env=dict(self.env, BARPOS_EXPORT_SETTINGS=str(settings)))
        self.assertEqual((rc, out), (1, b''))

    def test_manifest_lists_safe_regular_files_only(self):
        (self.uploads / 'beer.jpg').write_bytes(b'abc')
        (self.uploads / 'ビール_1.png').write_bytes(b'12345')
        (self.uploads / '.hidden').write_bytes(b'h')
        os.symlink(self.uploads / 'beer.jpg', self.uploads / 'link.jpg')
        (self.uploads / 'subdir').mkdir()
        rc, out, err = self.export('images-manifest')
        self.assertEqual(rc, 0)
        rows = [json.loads(line) for line in out.decode().splitlines()]
        self.assertEqual([r['name'] for r in rows], ['beer.jpg', 'ビール_1.png'])
        self.assertEqual([r['size'] for r in rows], [3, 5])
        for r in rows:
            self.assertIsInstance(r['mtime'], int)

    def test_image_streams_file_with_trailer(self):
        (self.uploads / 'beer.jpg').write_bytes(b'abc')
        rc, out, err = self.export('image beer.jpg')
        self.assertEqual((rc, out), (0, b'abc'))
        self.assertIn(f'BARPOS-EXPORT-OK sha256={hashlib.sha256(b"abc").hexdigest()} bytes=3', err)

    def test_image_rejects_traversal_and_symlink(self):
        (self.uploads / 'beer.jpg').write_bytes(b'abc')
        os.symlink(self.uploads / 'beer.jpg', self.uploads / 'link.jpg')
        (self.uploads / '.hidden').write_bytes(b'h')
        for cmd in ('image ../etc/passwd', 'image link.jpg', 'image a/b.jpg', 'image .hidden', 'image '):
            with self.subTest(cmd=cmd):
                rc, out, err = self.export(cmd)
                self.assertEqual(out, b'')
                # シンボリックリンクも「受け付けない」（2）。brief のテストどおり
                self.assertEqual(rc, 2)

    def test_unknown_commands_rejected(self):
        for cmd in ('', 'bash', 'db; rm -rf /', 'db;', 'lsn extra', 'status x', 'images-manifest x', 'DB',
                    'lsn ', 'db ', 'status ', 'images-manifest '):
            with self.subTest(cmd=cmd):
                rc, out, err = self.export(cmd)
                self.assertEqual((rc, out), (2, b''))

    def test_image_missing_file_is_failure(self):
        rc, out, err = self.export('image nothing.jpg')
        self.assertEqual((rc, out), (1, b''))

    def test_wrong_argument_count_rejected(self):
        self.assertEqual(self.export()[0], 2)
        self.assertEqual(self.export('lsn', 'lsn')[0], 2)

    def test_import_has_no_side_effects(self):
        loader = importlib.machinery.SourceFileLoader('bar_pos_export_mod', str(SCRIPT))
        spec = importlib.util.spec_from_loader('bar_pos_export_mod', loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        self.assertTrue(mod.safe_name('ビール_1.png'))
        for bad in ('', '.x', 'a/b', 'a\x00b', 'a\nb', 'a\x7fb', 'あ' * 90):
            self.assertFalse(mod.safe_name(bad), repr(bad))
        self.assertTrue(mod.safe_name('a' * 255))
        self.assertFalse(mod.safe_name('a' * 256))

    def test_script_is_executable_with_shebang(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertEqual(SCRIPT.read_text().splitlines()[0], '#!/usr/bin/python3')
        self.assertTrue(os.access(FAKE_DOCKER, os.X_OK))

    def test_examples(self):
        ak = (ROOT / 'main' / 'authorized_keys.example').read_text().splitlines()
        self.assertEqual(ak, ['from="STANDBY_IP",restrict,command="sudo -n /usr/local/sbin/bar-pos-export '
                              '\\"$SSH_ORIGINAL_COMMAND\\"" ssh-ed25519 <予備機の公開鍵> bar-pos-standby'])
        lines = [x for x in (ROOT / 'main' / 'sudoers.example').read_text().splitlines()
                 if x.strip() and not x.lstrip().startswith('#')]
        self.assertEqual(lines, ['<export-user> ALL=(root) NOPASSWD: /usr/local/sbin/bar-pos-export'])


if __name__ == '__main__':
    unittest.main()
