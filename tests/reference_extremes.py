# Copyright (C) 2026 Patrick Okermüller – GPL-3.0-or-later, see LICENSE
"""Reference implementation: brute force, without any optimisation or cache.

Reads all archive values and applies the definitions literally (calendar day = local
date of the record time). Used by check_extremes.py to verify climate_extremes.
"""
import datetime
from collections import defaultdict

LOOKBACK_DAYS = 30


def reference(rows, now_ts, hot_c=30.0, trop_c=20.0, min_len=3, night=(22, 6),
              date_format="%d.%m.%Y", sep=","):
    """rows: [(dateTime, outTemp_F)] of all records with outTemp, ascending."""
    TEMP_THRESHOLD_F_TROP = trop_c * 9 / 5 + 32
    TEMP_THRESHOLD_F_HOT = hot_c * 9 / 5 + 32
    MIN_STREAK_LEN = min_len

    def fmt_temp_c(temp_f):
        temp_c = round((temp_f - 32) * 5 / 9, 1)
        return f"{temp_c:.1f}".replace(".", sep)

    rows = [(ts, t) for ts, t in rows if ts <= now_ts]
    now = datetime.datetime.fromtimestamp(now_ts)
    today = now.date()
    local_date = lambda ts: datetime.datetime.fromtimestamp(ts).date()  # local calendar day
    unix = lambda d: int(datetime.datetime.combine(d, datetime.time()).timestamp())  # local midnight

    # --- tropical nights ---
    start_day = local_date(rows[0][0])
    end_day = today if now.time() >= datetime.time(night[1], 0) else today - datetime.timedelta(days=1)
    tropnight = []  # (night_date, min_temp, is_trop)
    day = start_day
    while day <= end_day:
        d = datetime.datetime.combine(day, datetime.time())
        s = int((d - datetime.timedelta(days=1)).replace(hour=night[0]).timestamp())
        e = int(d.replace(hour=night[1]).timestamp())
        vals = [t for ts, t in rows if s < ts < e]
        if vals:
            tropnight.append((day, min(vals), 1 if min(vals) >= TEMP_THRESHOLD_F_TROP else 0))
        day += datetime.timedelta(days=1)

    # --- heatwaves (up to yesterday) ---
    daily_max = defaultdict(lambda: None)
    for ts, t in rows:
        d = local_date(ts)
        daily_max[d] = t if daily_max[d] is None else max(daily_max[d], t)
    yesterday = today - datetime.timedelta(days=1)
    hw_rows = sorted((d, m) for d, m in daily_max.items() if d <= yesterday)

    events, cs, ce, cm, cl = [], None, None, None, 0
    for d, m in hw_rows:
        hot = m is not None and m >= TEMP_THRESHOLD_F_HOT
        cons = ce is not None and d == ce + datetime.timedelta(days=1)
        if hot and cons:
            ce, cl, cm = d, cl + 1, max(cm, m)
        elif hot:
            if cl >= MIN_STREAK_LEN:
                events.append((cs, ce, cl, cm))
            cs, ce, cl, cm = d, d, 1, m
        else:
            if cl >= MIN_STREAK_LEN:
                events.append((cs, ce, cl, cm))
            cs = ce = cm = None
            cl = 0
    if cl >= MIN_STREAK_LEN:
        events.append((cs, ce, cl, cm))

    # --- formatted results ---
    years = [n[0].year for n in tropnight] + [e[0].year for e in events]
    trop, heatwave_count = {}, {}
    if years:
        for yr in range(min(years), max(years) + 1):
            trop[str(yr)] = 0
            heatwave_count[str(yr)] = 0
    for n in tropnight:
        if n[2]:
            trop[str(n[0].year)] += 1
    for e in events:
        heatwave_count[str(e[0].year)] += 1

    warmest_night = {"date": None, "temp_c": None}
    if tropnight:
        n = max(tropnight, key=lambda x: x[1])  # first maximum = earliest night on a tie
        warmest_night = {"date": n[0].strftime(date_format), "temp_c": fmt_temp_c(n[1])}

    longest_heatwave = {"start_date": None, "end_date": None, "length_days": None, "max_temp_c": None}
    if events:
        e = sorted(events, key=lambda x: (-x[2], -x[3]))[0]
        longest_heatwave = {"start_date": e[0].strftime(date_format), "end_date": e[1].strftime(date_format),
                            "length_days": e[2], "max_temp_c": fmt_temp_c(e[3])}

    current = {"active": False, "start_date": None, "length_days": None, "max_temp_c": None, "today_included": False}
    lookback = [(d, m) for d, m in daily_max.items()
                if unix(today - datetime.timedelta(days=LOOKBACK_DAYS)) <= unix(d) < unix(today)]
    confirmed, expected = [], yesterday
    for d, m in sorted(lookback, reverse=True):
        if d != expected or m is None or m < TEMP_THRESHOLD_F_HOT:
            break
        confirmed.append((d, m))
        expected = d - datetime.timedelta(days=1)
    today_vals = [t for ts, t in rows if ts >= unix(today)]
    today_max = max(today_vals) if today_vals else None
    today_hot = today_max is not None and today_max >= TEMP_THRESHOLD_F_HOT
    total = len(confirmed) + (1 if today_hot else 0)
    if total >= MIN_STREAK_LEN:
        vals = [m for _, m in confirmed] + ([today_max] if today_hot else [])
        start = confirmed[-1][0] if confirmed else today
        current = {"active": True, "start_date": start.strftime(date_format), "length_days": total,
                   "max_temp_c": fmt_temp_c(max(vals)), "today_included": today_hot}

    return {"trop": trop, "heatwave_count": heatwave_count, "warmest_night": warmest_night,
            "longest_heatwave": longest_heatwave, "current_heatwave": current}
