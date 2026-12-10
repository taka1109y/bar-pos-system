import tempfile
import unittest
from pathlib import Path

from barstandby import monitor, probe
from barstandby.runner import Result
from tests.helpers import FakeRunner, make_config


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.cfg = make_config(Path(self._td.name))

    def test_arping_exit_codes(self):
        # iputils の arping -D: 0＝重複なし（いない）・1＝重複あり（いる）・ほか＝わからない
        for code, want in ((0, False), (1, True), (2, None), (127, None)):
            r = FakeRunner([(['arping'], Result(code, b'', b''))])
            self.assertIs(probe.arp_present(r, self.cfg, 'X'), want)
            self.assertEqual(r.calls[0], ['arping', '-D', '-q', '-c', '2', '-w', '3',
                                          '-I', self.cfg.interface, 'X'])

    def test_announce_ip(self):
        r = FakeRunner([(['arping'], Result(0, b'', b''))])
        probe.announce_ip(r, self.cfg, 'X')
        self.assertEqual(r.calls, [['arping', '-U', '-c', '3', '-I', self.cfg.interface, 'X'],
                                   ['arping', '-A', '-c', '3', '-I', self.cfg.interface, 'X']])

    def test_standby_commit(self):
        sha = 'a1' * 20
        r = FakeRunner([(['git'], Result(0, (sha + '\n').encode(), b''))])
        self.assertEqual(probe.standby_commit(r, self.cfg), sha)
        self.assertEqual(r.calls[0], ['git', '-c', f'safe.directory={self.cfg.repo_dir}',
                                      '-C', str(self.cfg.repo_dir), 'rev-parse', 'HEAD'])
        for res in (Result(1, sha.encode(), b''), Result(0, b'not-a-sha\n', b''), Result(0, b'', b'')):
            self.assertIsNone(probe.standby_commit(FakeRunner([(['git'], res)]), self.cfg))
        sha64 = 'b2' * 32
        self.assertEqual(probe.standby_commit(FakeRunner([(['git'], Result(0, sha64.encode(), b''))]),
                                              self.cfg), sha64)

    def test_http_ok_unreachable_is_false(self):
        self.assertFalse(probe.http_ok('http://127.0.0.1:9/', timeout=1))


class MonitorTest(unittest.TestCase):
    def test_root_readonly(self):
        self.assertTrue(monitor.root_readonly('/dev/mmcblk0p2 / ext4 ro,relatime 0 0\n'))
        self.assertFalse(monitor.root_readonly('/dev/mmcblk0p2 / ext4 rw,relatime 0 0\n'))
        # /boot の ro は関係ない・/ の行が無ければ False
        self.assertFalse(monitor.root_readonly('/dev/a /boot vfat ro 0 0\n/dev/b / ext4 rw 0 0\n'))
        self.assertFalse(monitor.root_readonly(''))

    def test_storage_errors(self):
        text = 'ok line\nmmc0: error -110 whilst initialising SD card\nblk_update_request: I/O error, dev x\nEXT4-fs error (device b)\n'
        self.assertEqual(len(monitor.storage_errors(text)), 3)
        self.assertEqual(monitor.storage_errors('nothing\n'), [])

    def test_disk_free_pct(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(0 <= monitor.disk_free_pct(Path(d)) <= 100)


if __name__ == '__main__':
    unittest.main()
