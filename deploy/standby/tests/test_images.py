"""メニュー画像の差分。危ない名前は受け取らず、失敗しても手元の画像は壊さない。"""
import importlib.machinery
import importlib.util
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from barstandby import images, names
from barstandby.runner import Result
from tests.helpers import FakeTransport, make_config

EXPORT = Path(__file__).resolve().parent.parent / 'main' / 'bar-pos-export'


def _load_export():
    loader = importlib.machinery.SourceFileLoader('bar_pos_export_under_test', str(EXPORT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def entry(name, body, mtime):
    return {'name': name, 'size': len(body), 'mtime': mtime}


class ImagesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cfg = make_config(self.tmp)

    def put(self, name, body, mtime):
        self.cfg.uploads_dir.mkdir(parents=True, exist_ok=True)
        p = self.cfg.uploads_dir / name
        p.write_bytes(body)
        os.utime(p, (mtime, mtime))
        return p

    def test_safe_name_matches_export(self):
        export = _load_export()
        table = [('beer.jpg', True), ('ビール_1.png', True), ('', False), ('.x', False),
                 ('a/b', False), ('../x', False), ('a\x00b', False), ('a\nb', False),
                 ('a\x7fb', False), ('x' * 255, True), ('x' * 256, False),
                 ('あ' * 86, False), ('\ud800', False)]
        for name, expected in table:
            with self.subTest(name=name):
                self.assertEqual(names.safe_name(name), expected)
                self.assertEqual(export.safe_name(name), expected)

    def test_fetches_missing_and_changed_only(self):
        self.put('a.jpg', b'AAA', 1000)
        self.put('c.jpg', b'old', 1000)
        files = {'b.jpg': b'BBBB', 'c.jpg': b'CCCCC'}
        t = FakeTransport(manifest=[entry('a.jpg', b'AAA', 1000), entry('b.jpg', files['b.jpg'], 2000),
                                    entry('c.jpg', files['c.jpg'], 3000)], files=files)
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.fetched, ['b.jpg', 'c.jpg'])
        self.assertEqual(out.failed, [])
        self.assertEqual(out.rejected, [])
        self.assertEqual(int((self.cfg.uploads_dir / 'b.jpg').stat().st_mtime), 2000)
        self.assertEqual((self.cfg.uploads_dir / 'c.jpg').read_bytes(), b'CCCCC')
        self.assertNotIn('image a.jpg', t.calls)
        self.assertEqual(list(self.cfg.incoming_dir.glob('*.part')), [])
        self.assertEqual(stat.S_IMODE((self.cfg.uploads_dir / 'b.jpg').stat().st_mode), 0o644)
        self.assertEqual(stat.S_IMODE(self.cfg.uploads_dir.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(self.cfg.incoming_dir.stat().st_mode), 0o700)

    def test_same_size_different_mtime_is_fetched(self):
        self.put('a.jpg', b'AAA', 1000)
        t = FakeTransport(manifest=[entry('a.jpg', b'BBB', 1001)], files={'a.jpg': b'BBB'})
        self.assertEqual(images.sync_images(self.cfg, t).fetched, ['a.jpg'])

    def test_hostile_names_rejected(self):
        bad = ['../evil', '/etc/passwd', 'a/b.jpg', '.x']
        t = FakeTransport(manifest=[{'name': n, 'size': 1, 'mtime': 1} for n in bad]
                          + [entry('ok.jpg', b'x', 5)], files={'ok.jpg': b'x'})
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.rejected, bad)
        self.assertEqual(out.fetched, ['ok.jpg'])
        self.assertFalse([c for c in t.calls if c.startswith('image ') and c != 'image ok.jpg'])
        # uploads_dir・incoming_dir の外（data_dir 直下など）に何もできていない
        data = self.cfg.uploads_dir.parent
        self.assertEqual(sorted(p.name for p in data.iterdir()),
                         sorted([self.cfg.uploads_dir.name, self.cfg.incoming_dir.name]))
        self.assertFalse((self.tmp / 'evil').exists())
        self.assertEqual([p.name for p in self.cfg.uploads_dir.iterdir()], ['ok.jpg'])
        self.assertEqual(list(self.cfg.incoming_dir.iterdir()), [])

    def test_duplicate_name_handled_once(self):
        t = FakeTransport(manifest=[entry('a.jpg', b'A', 1), entry('a.jpg', b'A', 1)], files={'a.jpg': b'A'})
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.fetched, ['a.jpg'])
        self.assertEqual(t.calls.count('image a.jpg'), 1)

    def test_failed_fetch_keeps_old_file(self):
        self.put('a.jpg', b'old', 1000)
        self.put('b.jpg', b'old', 1000)
        files = {'a.jpg': b'NEWA', 'b.jpg': b'NEWB', 'c.jpg': b'C'}
        m = [entry(n, files[n], 2000) for n in ('a.jpg', 'b.jpg', 'c.jpg')]
        t = FakeTransport(manifest=m, files=files, corrupt={'image a.jpg'},
                          raise_on={'image b.jpg': OSError(28, 'No space')})
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.failed, ['a.jpg', 'b.jpg'])
        self.assertEqual(out.fetched, ['c.jpg'])
        self.assertEqual((self.cfg.uploads_dir / 'a.jpg').read_bytes(), b'old')
        self.assertEqual((self.cfg.uploads_dir / 'b.jpg').read_bytes(), b'old')
        self.assertEqual(list(self.cfg.incoming_dir.glob('*.part')), [])

    def test_replace_failure_removes_part(self):
        files = {'a.jpg': b'A'}
        t = FakeTransport(manifest=[entry('a.jpg', b'A', 1)], files=files)
        real = os.replace

        def boom(src, dst):
            raise OSError(5, 'io')
        os.replace = boom
        try:
            out = images.sync_images(self.cfg, t)
        finally:
            os.replace = real
        self.assertEqual(out.failed, ['a.jpg'])
        self.assertEqual(list(self.cfg.incoming_dir.glob('*.part')), [])

    def test_never_deletes_local_files(self):
        self.put('gone.jpg', b'old', 1)
        self.put('a.jpg', b'A', 1)
        t = FakeTransport(manifest=[entry('a.jpg', b'A', 1)])
        images.sync_images(self.cfg, t)
        self.assertTrue((self.cfg.uploads_dir / 'gone.jpg').exists())
        # 目録が空でも消さない
        images.sync_images(self.cfg, FakeTransport(manifest=[]))
        self.assertTrue((self.cfg.uploads_dir / 'gone.jpg').exists())
        self.assertTrue((self.cfg.uploads_dir / 'a.jpg').exists())

    def test_manifest_failure_fetches_nothing(self):
        class Bad(FakeTransport):
            def call(self, command, timeout=20):
                self.calls.append(command)
                return Result(*self.reply)
        cases = [(1, b'', b''), (0, b'not json\n', b''), (0, b'\xff\xfe\n', b''), (0, b'[1]\n', b''),
                 (0, b'{"name": 1, "size": 1, "mtime": 1}\n', b''),
                 (0, b'{"name": "a", "size": -1, "mtime": 1}\n', b''),
                 (0, b'{"name": "a", "size": true, "mtime": 1}\n', b''),
                 (0, b'{"name": "a", "size": 1, "mtime": 1.5}\n', b'')]
        for reply in cases:
            with self.subTest(reply=reply):
                t = Bad(files={'a': b'x'})
                t.reply = reply
                out = images.sync_images(self.cfg, t)
                self.assertEqual((out.fetched, out.failed, out.rejected), ([], ['images-manifest'], []))
                self.assertEqual(t.calls, ['images-manifest'])

    def test_manifest_split_only_on_newline(self):
        # 実機の bar-pos-export は ensure_ascii=False で出すので、生の U+2028 が stdout に来る。
        # splitlines() だとここで割れて目録全体が壊れた扱いになる
        weird = 'a\u2028b.jpg'

        class Raw(FakeTransport):
            def call(self, command, timeout=20):
                self.calls.append(command)
                lines = [json.dumps(m, ensure_ascii=False) for m in self.manifest]
                return Result(0, ('\n'.join(lines) + '\n').encode('utf-8'), b'')
        t = Raw(manifest=[entry(weird, b'A', 1), entry('b.jpg', b'B', 2)],
                files={weird: b'A', 'b.jpg': b'B'})
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.fetched, [weird, 'b.jpg'])
        self.assertEqual(out.failed, [])

    def test_huge_numbers_are_broken_rows(self):
        for field in ('mtime', 'size'):
            with self.subTest(field=field):
                row = {'name': 'a.jpg', 'size': 1, 'mtime': 1}
                row[field] = 2 ** 40
                t = FakeTransport(manifest=[entry('ok.jpg', b'x', 1), row], files={'ok.jpg': b'x'})
                out = images.sync_images(self.cfg, t)
                self.assertEqual((out.fetched, out.failed, out.rejected), ([], ['images-manifest'], []))
                self.assertEqual(t.calls, ['images-manifest'])

    def test_just_below_limit_is_accepted(self):
        t = FakeTransport(manifest=[{'name': 'a.jpg', 'size': 1, 'mtime': 2 ** 40 - 1}],
                          files={'a.jpg': b'x'})
        out = images.sync_images(self.cfg, t)
        self.assertEqual(out.fetched, ['a.jpg'])

    def test_deadline_stops_new_fetches(self):
        # 締め切りを過ぎたら新しい画像は取りに行かない（残りは次の回）。手元で最新のものは数えない
        self.put('old.jpg', b'O', 5)
        files = {'a.jpg': b'A', 'b.jpg': b'B', 'c.jpg': b'C'}
        t = FakeTransport(manifest=[entry('old.jpg', b'O', 5)] + [entry(n, files[n], 1) for n in files], files=files)
        times = iter([100.0, 140.5, 141.0])
        out = images.sync_images(self.cfg, t, deadline=140.0, monotonic=lambda: next(times))
        self.assertEqual(out.fetched, ['a.jpg'])
        self.assertEqual(out.deferred, ['b.jpg', 'c.jpg'])
        self.assertEqual(out.failed, [])
        self.assertEqual([c for c in t.calls if c.startswith('image ')], ['image a.jpg'])
        self.assertFalse((self.cfg.uploads_dir / 'b.jpg').exists())
        self.assertEqual(list(self.cfg.incoming_dir.glob('*.part')), [])

    def test_no_deadline_fetches_all(self):
        files = {'a.jpg': b'A', 'b.jpg': b'B'}
        t = FakeTransport(manifest=[entry(n, files[n], 1) for n in files], files=files)
        out = images.sync_images(self.cfg, t)
        self.assertEqual((out.fetched, out.deferred), (['a.jpg', 'b.jpg'], []))

    def test_utime_overflow_is_a_failure_not_a_crash(self):
        # 32ビット time_t の機械などで、上限の内側でも OverflowError になりうる
        files = {'a.jpg': b'A', 'b.jpg': b'B'}
        t = FakeTransport(manifest=[entry('a.jpg', b'A', 1), entry('b.jpg', b'B', 2)], files=files)
        real = os.utime
        state = {'n': 0}

        def flaky(path, times):
            state['n'] += 1
            if state['n'] == 1:
                raise OverflowError('too big')
            return real(path, times)
        os.utime = flaky
        try:
            out = images.sync_images(self.cfg, t)
        finally:
            os.utime = real
        self.assertEqual(out.failed, ['a.jpg'])
        self.assertEqual(out.fetched, ['b.jpg'])
        self.assertEqual(list(self.cfg.incoming_dir.glob('*.part')), [])


if __name__ == '__main__':
    unittest.main()
