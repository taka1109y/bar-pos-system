"""写しの世代（直近2時間はすべて・48時間は1時間ごと・30日は営業日ごと）のテスト。"""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from barstandby.retention import keep_set, prune
from barstandby.snapshots import snapshot_name
from tests.helpers import at, make_config

NOW = at(2026, 12, 10, 22, 0)
KW = dict(all_hours=2, hourly_hours=48, daily_days=30, day_boundary_hour=9)


class KeepSetTest(unittest.TestCase):
    def test_all_within_2_hours(self):
        times = [NOW - timedelta(minutes=i) for i in range(120)]
        self.assertEqual(keep_set(times, NOW, **KW), set(times))

    def test_newest_per_hour_within_48_hours(self):
        a, b = at(2026, 12, 10, 17, 5), at(2026, 12, 10, 17, 50)
        self.assertEqual(keep_set([a, b], NOW, **KW), {b})

    def test_business_day_boundary(self):
        early, mid, late = at(2026, 12, 5, 8, 30), at(2026, 12, 5, 9, 30), at(2026, 12, 5, 23, 0)
        self.assertEqual(keep_set([early, mid, late], NOW, **KW), {early, late})

    def test_older_than_30_days_deleted(self):
        old1, old2, new = NOW - timedelta(days=40), NOW - timedelta(days=35), NOW - timedelta(days=3)
        self.assertEqual(keep_set([old1, old2, new], NOW, **KW), {new})

    def test_long_closure_keeps_latest(self):
        only = NOW - timedelta(days=40)
        self.assertEqual(keep_set([only], NOW, **KW), {only})

    def test_empty(self):
        self.assertEqual(keep_set([], NOW, **KW), set())

    def test_latest_kept_in_any_order(self):
        times = [NOW - timedelta(days=50), NOW - timedelta(days=41), NOW - timedelta(days=45)]
        for order in (times, times[::-1], [times[1], times[0], times[2]]):
            self.assertIn(NOW - timedelta(days=41), keep_set(order, NOW, **KW))


class PruneTest(unittest.TestCase):
    def test_prune_deletes_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_config(Path(tmp))
            cfg.snapshots_dir.mkdir(parents=True)
            old1, old2, new = NOW - timedelta(days=40), NOW - timedelta(days=35), NOW - timedelta(days=3)
            names = [snapshot_name(t, '0/1') for t in (old1, old2, new)]
            for n in names:
                (cfg.snapshots_dir / n).write_bytes(b'x')
            junk = cfg.snapshots_dir / 'x.dump.part'
            junk.write_bytes(b'x')
            self.assertEqual(prune(cfg, NOW), names[:2])
            self.assertEqual(sorted(p.name for p in cfg.snapshots_dir.iterdir()),
                             sorted([names[2], junk.name]))


if __name__ == '__main__':
    unittest.main()
