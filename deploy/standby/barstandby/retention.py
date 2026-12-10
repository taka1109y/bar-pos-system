"""写しの世代。直近は細かく、古いほど粗く残し、それより古いものを消す。"""
from datetime import datetime, timedelta

from barstandby.clock import JST
from barstandby.snapshots import list_snapshots


def keep_set(times: list[datetime], now: datetime, *, all_hours: int, hourly_hours: int,
             daily_days: int, day_boundary_hour: int) -> set[datetime]:
    if not times:
        return set()
    keep = {max(times)}  # 切り替えで戻す元になるので、一番新しいものは何日経っても残す
    all_from = now - timedelta(hours=all_hours)
    hourly_from = now - timedelta(hours=hourly_hours)
    daily_from = now - timedelta(days=daily_days)
    newest_hour: dict = {}
    newest_day: dict = {}
    for t in times:
        if t > all_from:
            keep.add(t)
        j = t.astimezone(JST)
        if t > hourly_from:
            k = (j.year, j.month, j.day, j.hour)
            if k not in newest_hour or t > newest_hour[k]:
                newest_hour[k] = t
        if t > daily_from:
            # 深夜営業のため、区切りの時刻より前は前の日の営業日に数える
            k = (j - timedelta(hours=day_boundary_hour)).date()
            if k not in newest_day or t > newest_day[k]:
                newest_day[k] = t
    keep.update(newest_hour.values())
    keep.update(newest_day.values())
    return keep


def prune(cfg, now: datetime) -> list[str]:
    snaps = list_snapshots(cfg)
    keep = keep_set([s.taken_at for s in snaps], now, all_hours=cfg.keep_all_hours,
                    hourly_hours=cfg.keep_hourly_hours, daily_days=cfg.keep_daily_days,
                    day_boundary_hour=cfg.day_boundary_hour)
    removed = []
    for s in snaps:
        if s.taken_at not in keep:
            s.path.unlink(missing_ok=True)
            removed.append(s.name)
    return removed
