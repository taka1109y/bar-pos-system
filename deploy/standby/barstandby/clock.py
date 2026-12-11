"""時計。時刻はすべて JST（Asia/Tokyo）の aware な datetime で扱う。"""
from datetime import datetime, timedelta, timezone

# 日本は夏時間が無いので固定オフセットでよい（tzdata が無い環境でも動く）
JST = timezone(timedelta(hours=9), 'JST')


def now() -> datetime:
    return datetime.now(JST)


def md_hm(dt: datetime) -> str:
    return f'{dt.month}/{dt.day} {dt:%H:%M}'


def md_hms(dt: datetime) -> str:
    return f'{dt.month}/{dt.day} {dt:%H:%M:%S}'


def hm(dt: datetime) -> str:
    return f'{dt:%H:%M}'


def iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec='seconds')


def parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    # 時差の無い文字列は JST とみなす
    return dt.replace(tzinfo=JST) if dt.tzinfo is None else dt.astimezone(JST)
