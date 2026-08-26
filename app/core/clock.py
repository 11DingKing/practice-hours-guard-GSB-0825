from __future__ import annotations

import calendar
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LESSON_SECONDS = 2700


class TimezoneError(ValueError):
    pass


def validate_timezone(tzname: str) -> str:
    try:
        ZoneInfo(tzname)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise TimezoneError(f"unknown IANA timezone: {tzname!r}") from exc
    return tzname


def epoch_seconds(dt: datetime) -> int:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return calendar.timegm(dt.astimezone(timezone.utc).utctimetuple())


def utc_datetime(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


def iso_utc(seconds: int) -> str:
    return utc_datetime(seconds).isoformat()


def local_datetime(seconds: int, tzname: str) -> datetime:
    return datetime.fromtimestamp(seconds, tz=ZoneInfo(tzname))


def iso_local(seconds: int, tzname: str) -> str:
    return local_datetime(seconds, tzname).isoformat()


def split_by_school_day(start_epoch: int, end_epoch: int, tzname: str) -> list[dict]:
    """Split an absolute interval into pieces attributed to each local school day.

    The school day is decided by the local date in the plan's IANA timezone.
    Elapsed seconds are always the real (absolute) duration, so DST transitions
    are handled correctly: the piece boundaries are local midnights, but the
    seconds count comes from the absolute epoch difference.
    """
    if end_epoch <= start_epoch:
        return []
    tz = ZoneInfo(tzname)
    pieces: list[dict] = []
    cursor = start_epoch
    current_date = datetime.fromtimestamp(cursor, tz).date()
    while cursor < end_epoch:
        boundary = datetime.combine(current_date + timedelta(days=1), time.min, tzinfo=tz)
        boundary_epoch = epoch_seconds(boundary)
        piece_end = min(end_epoch, boundary_epoch)
        pieces.append(
            {
                "date": current_date.isoformat(),
                "start": cursor,
                "end": piece_end,
                "seconds": piece_end - cursor,
            }
        )
        cursor = piece_end
        current_date = current_date + timedelta(days=1)
    return pieces


def union_intervals(segments: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Union of half-open [start, end) epoch intervals. Overlaps never double count."""
    ordered = sorted((s, e) for s, e in segments if e > s)
    merged: list[list[int]] = []
    for s, e in ordered:
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1][1] = e
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def merge_segments_with_sources(items: list[tuple[int, int, str]]) -> list[dict]:
    ordered = sorted(items, key=lambda x: (x[0], x[1], x[2]))
    merged: list[list] = []
    for s, e, source in ordered:
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1][1] = e
            merged[-1][2].add(source)
        else:
            merged.append([s, e, {source}])
    return [
        {
            "start": s,
            "end": e,
            "seconds": e - s,
            "source_event_ids": sorted(sources),
        }
        for s, e, sources in merged
    ]


def subtract_interval(segment: tuple[int, int], removal: tuple[int, int]) -> list[tuple[int, int]]:
    s, e = segment
    rs, re_ = removal
    out: list[tuple[int, int]] = []
    if rs > s:
        out.append((s, min(e, rs)))
    if re_ < e:
        out.append((max(s, re_), e))
    return [(a, b) for a, b in out if b > a]


def intersect(a: tuple[int, int], b: tuple[int, int]) -> tuple[int, int] | None:
    s = max(a[0], b[0])
    e = min(a[1], b[1])
    return (s, e) if e > s else None


def lesson_units(seconds: int) -> int:
    return seconds // LESSON_SECONDS
