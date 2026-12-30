"""Interval arithmetic for depot schedules and bay occupancy.

Windows are half-open throughout the service: a window ending at 08:30
and another starting at 08:30 sit side by side without overlapping.
These helpers power occupancy reports and maintenance planning.
"""

from datetime import datetime, timedelta, timezone


def parse_instant(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def make_window(start, end):
    start_dt = parse_instant(start)
    end_dt = parse_instant(end)
    if end_dt <= start_dt:
        raise ValueError("window end must be after window start")
    return (start_dt, end_dt)


def duration_minutes(window):
    start, end = window
    return round((end - start).total_seconds() / 60.0, 3)


def overlaps(first, second):
    return first[0] < second[1] and second[0] < first[1]


def contains(window, instant):
    moment = parse_instant(instant)
    return window[0] <= moment < window[1]


def merge_windows(windows):
    """Merge overlapping or touching windows into a sorted cover."""
    ordered = sorted((parse_instant(s), parse_instant(e)) for s, e in windows)
    merged = []
    for start, end in ordered:
        if end <= start:
            raise ValueError("window end must be after window start")
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def free_gaps(windows, horizon_start, horizon_end, min_minutes=0.0):
    """List unoccupied gaps inside a horizon, longest last."""
    horizon = make_window(horizon_start, horizon_end)
    busy = merge_windows(windows)
    gaps = []
    cursor = horizon[0]
    for start, end in busy:
        if end <= horizon[0] or start >= horizon[1]:
            continue
        clipped_start = max(start, horizon[0])
        if clipped_start > cursor:
            gaps.append((cursor, clipped_start))
        cursor = max(cursor, min(end, horizon[1]))
    if cursor < horizon[1]:
        gaps.append((cursor, horizon[1]))
    rows = [
        {"start": s.isoformat(), "end": e.isoformat(),
         "minutes": duration_minutes((s, e))}
        for s, e in gaps
    ]
    return [row for row in rows if row["minutes"] >= min_minutes]


def utilisation(windows, horizon_start, horizon_end):
    """Fraction of a horizon covered by the given windows."""
    horizon = make_window(horizon_start, horizon_end)
    total = duration_minutes(horizon)
    busy_minutes = 0.0
    for start, end in merge_windows(windows):
        clipped = (max(start, horizon[0]), min(end, horizon[1]))
        if clipped[1] > clipped[0]:
            busy_minutes += duration_minutes(clipped)
    return {
        "horizon_minutes": total,
        "busy_minutes": round(busy_minutes, 3),
        "free_minutes": round(total - busy_minutes, 3),
        "utilisation_pct": round(100.0 * busy_minutes / total, 3) if total else 0.0,
    }


def shift_window(window, minutes):
    delta = timedelta(minutes=float(minutes))
    return (window[0] + delta, window[1] + delta)


def split_by_hour(window):
    """Split a window at hour boundaries for occupancy histograms."""
    start, end = window
    parts = []
    cursor = start
    while cursor < end:
        next_hour = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        segment_end = min(end, next_hour)
        parts.append({
            "hour": cursor.hour,
            "minutes": duration_minutes((cursor, segment_end)),
        })
        cursor = segment_end
    return parts


def business_day_window(day_text, open_hour=6, close_hour=22):
    """Build the depot business window for one calendar day."""
    if not 0 <= open_hour < close_hour <= 24:
        raise ValueError("business hours must satisfy 0 <= open < close <= 24")
    day = parse_instant(day_text + "T00:00:00Z")
    start = day.replace(hour=open_hour, minute=0, second=0, microsecond=0)
    end = day.replace(hour=close_hour % 24, minute=0, second=0, microsecond=0)
    if close_hour == 24:
        end = end + timedelta(days=1)
    return make_window(start, end)


def next_business_open(instant, open_hour=6, close_hour=22):
    """Return the next depot opening at or after an instant."""
    moment = parse_instant(instant)
    window = business_day_window(
        moment.date().isoformat(), open_hour, close_hour)
    if moment < window[0]:
        return window[0].isoformat()
    if moment < window[1]:
        return moment.isoformat()
    following = moment + timedelta(days=1)
    return business_day_window(
        following.date().isoformat(), open_hour, close_hour)[0].isoformat()


def clip_to_business_hours(window, open_hour=6, close_hour=22):
    """Clip a window to depot business hours on its start day."""
    start, end = make_window(window[0], window[1])
    bounds = business_day_window(
        start.date().isoformat(), open_hour, close_hour)
    clipped_start = max(start, bounds[0])
    clipped_end = min(end, bounds[1])
    if clipped_end <= clipped_start:
        return None
    return make_window(clipped_start, clipped_end)
