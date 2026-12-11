import errno
import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path

from barstandby.runner import Result
from barstandby.snapshots import (PullOutcome, list_snapshots, latest, parse_snapshot_name,
                                  pull_db, snapshot_name)
from barstandby.transport import Fetched, LocalTransport, SshTransport, parse_trailer, verify
from tests.helpers import FakeRunner, FakeTransport, at, make_config

NOW = at(2026, 12, 10, 21, 6, 0)


def trailer(body: bytes, **kw) -> bytes:
    sha = kw.get('sha', hashlib.sha256(body).hexdigest())
    n = kw.get('n', len(body))
    return f'BARPOS-EXPORT-OK sha256={sha} bytes={n}\n'.encode()


class TransportTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.cfg = make_config(self.tmp)

    def test_ssh_argv(self):
        argv = SshTransport(self.cfg, FakeRunner([])).argv('db')
        self.assertEqual(argv, [
            'ssh', '-i', str(self.cfg.ssh_key), '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
            '-o', 'StrictHostKeyChecking=yes', '-o', f'UserKnownHostsFile={self.cfg.known_hosts}',
            '-o', 'ConnectTimeout=5', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
            f'{self.cfg.ssh_user}@{self.cfg.main_ip}', 'db'])

    def test_local_argv_and_env(self):
        import sys
        r = FakeRunner([([sys.executable], Result(0, b'1/2\n', b''))])
        t = LocalTransport(self.cfg, r, settings_path=Path('/x/s.json'))
        self.assertEqual(t.argv('lsn'), [sys.executable, str(self.cfg.export_script), 'lsn'])
        t.call('lsn')
        self.assertEqual(r.kwargs[0]['env'], {'BARPOS_EXPORT_SETTINGS': '/x/s.json'})

    def test_parse_trailer(self):
        sha = 'a' * 64
        self.assertEqual(parse_trailer(f'x\nBARPOS-EXPORT-OK sha256={sha} bytes=5 lsn=0/1A\n\n'.encode()),
                         {'sha256': sha, 'bytes': 5, 'lsn': '0/1A'})
        self.assertEqual(parse_trailer(f'BARPOS-EXPORT-OK sha256={sha} bytes=5'.encode())['lsn'], None)
        self.assertIsNone(parse_trailer(f'BARPOS-EXPORT-OK sha256={sha} bytes=5\nlate'.encode()))
        self.assertIsNone(parse_trailer(b'BARPOS-EXPORT-OK sha256=zz bytes=5'))

    def test_verify_rejects(self):
        dest = self.tmp / 'd'
        body = b'hello'
        dest.write_bytes(body)
        self.assertEqual(verify(Result(1, b'', trailer(body)), dest).reason, 'exit:1')
        self.assertEqual(verify(Result(0, b'', b'nothing\n'), dest).reason, 'no-trailer')
        self.assertEqual(verify(Result(0, b'', trailer(body, n=9)), dest).reason, 'size')
        self.assertEqual(verify(Result(0, b'', trailer(body, sha='b' * 64)), dest).reason, 'hash')
        ok = verify(Result(0, b'', trailer(body)), dest)
        self.assertEqual((ok.ok, ok.reason, ok.nbytes), (True, None, 5))

    def test_ssh_fetch_disk_error(self):
        def boom(argv, kwargs):
            raise OSError(errno.ENOSPC, 'No space left')
        t = SshTransport(self.cfg, FakeRunner([(['ssh'], boom)]))
        dest = self.tmp / 'x.part'
        self.assertEqual(t.fetch_to_file('db', dest), Fetched(False, 'disk'))
        self.assertFalse(dest.exists())

    def test_ssh_fetch_ok_and_failure_removes_dest(self):
        body = b'PGDMP'
        err = trailer(body).replace(b'\n', b' lsn=0/9\n')
        r = FakeRunner([(['ssh'], Result(0, body, err))])
        dest = self.tmp / 'y.part'
        f = SshTransport(self.cfg, r).fetch_to_file('db', dest)
        self.assertTrue(f.ok)
        self.assertEqual(f.lsn, '0/9')
        r2 = FakeRunner([(['ssh'], Result(255, body, b'ssh: fail'))])
        f2 = SshTransport(self.cfg, r2).fetch_to_file('db', dest)
        self.assertEqual(f2.reason, 'exit:255')
        self.assertFalse(dest.exists())


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.cfg = make_config(self.tmp)

    def parts(self):
        d = self.cfg.incoming_dir
        return sorted(p.name for p in d.iterdir()) if d.exists() else []

    def test_snapshot_name_roundtrip(self):
        self.assertEqual(snapshot_name(at(2026, 12, 10, 21, 6, 0), '0/16B3748'),
                         '20261210T210600_0-16B3748.dump')
        self.assertEqual(parse_snapshot_name('20261210T210600_0-16B3748.dump'),
                         (at(2026, 12, 10, 21, 6, 0), '0/16B3748'))
        self.assertIsNone(parse_snapshot_name('20261210T210600_0-16B3748.dump.part'))
        self.assertIsNone(parse_snapshot_name('memo.txt'))

    def test_list_snapshots_sorted_ignores_others(self):
        d = self.cfg.snapshots_dir
        d.mkdir(parents=True)
        for n in ('20261210T220000_0-2.dump', '20261210T210000_0-1.dump', 'x.part', 'memo.txt'):
            (d / n).write_bytes(b'')
        got = list_snapshots(self.cfg)
        self.assertEqual([s.lsn for s in got], ['0/1', '0/2'])
        self.assertEqual(latest(self.cfg).lsn, '0/2')

    def test_latest_none(self):
        self.assertIsNone(latest(self.cfg))

    def test_pull_new(self):
        out = pull_db(self.cfg, FakeTransport(), NOW)
        self.assertEqual(out, PullOutcome('new', '20261210T210600_0-16B3748.dump'))
        self.assertEqual(len(list_snapshots(self.cfg)), 1)
        self.assertEqual(self.parts(), [])
        self.assertEqual(latest(self.cfg).path.read_bytes(), b'PGDMP-fake')

    def test_pull_permissions(self):
        pull_db(self.cfg, FakeTransport(), NOW)
        mode = lambda p: stat.S_IMODE(p.stat().st_mode)
        self.assertEqual(mode(self.cfg.incoming_dir), 0o700)
        self.assertEqual(mode(self.cfg.snapshots_dir), 0o700)
        self.assertEqual(mode(latest(self.cfg).path), 0o600)

    def test_pull_tightens_existing_dirs(self):
        self.cfg.snapshots_dir.mkdir(parents=True)
        os.chmod(self.cfg.snapshots_dir, 0o755)
        pull_db(self.cfg, FakeTransport(), NOW)
        self.assertEqual(stat.S_IMODE(self.cfg.snapshots_dir.stat().st_mode), 0o700)

    def test_pull_unchanged_when_lsn_same(self):
        pull_db(self.cfg, FakeTransport(), NOW)
        t = FakeTransport()
        out = pull_db(self.cfg, t, at(2026, 12, 10, 21, 7, 0))
        self.assertEqual(out.kind, 'unchanged')
        self.assertEqual(t.calls, ['lsn'])
        self.assertEqual(len(list_snapshots(self.cfg)), 1)

    def test_pull_failed_removes_part(self):
        out = pull_db(self.cfg, FakeTransport(corrupt=('db',)), NOW)
        self.assertEqual((out.kind, out.reason), ('failed', 'hash'))
        self.assertEqual(self.parts(), [])
        self.assertEqual(list_snapshots(self.cfg), [])

    def test_pull_disk_full_removes_part(self):
        t = FakeTransport(raise_on={'db': OSError(errno.ENOSPC, 'full')})
        out = pull_db(self.cfg, t, NOW)
        self.assertEqual((out.kind, out.reason), ('failed', 'disk'))
        self.assertEqual(self.parts(), [])
        self.assertEqual(list_snapshots(self.cfg), [])

    def test_pull_lsn_failures(self):
        class T:
            def __init__(s, res): s.res = res; s.calls = []
            def call(s, c, timeout=20): s.calls.append(c); return s.res
        out = pull_db(self.cfg, T(Result(255, b'', b'')), NOW)
        self.assertEqual((out.kind, out.reason), ('failed', 'lsn:exit:255'))
        out = pull_db(self.cfg, T(Result(0, b'garbage\n', b'')), NOW)
        self.assertEqual((out.kind, out.reason), ('failed', 'lsn:bad-output'))

    def test_pull_removes_stale_parts(self):
        d = self.cfg.incoming_dir
        d.mkdir(parents=True)
        old, recent = d / 'old.part', d / 'recent.part'
        old.write_bytes(b'x')
        recent.write_bytes(b'x')
        os.utime(old, ((NOW.timestamp() - 2 * 86400),) * 2)
        os.utime(recent, ((NOW.timestamp() - 600),) * 2)
        pull_db(self.cfg, FakeTransport(), NOW)
        self.assertEqual(self.parts(), ['recent.part'])


if __name__ == '__main__':
    unittest.main()
