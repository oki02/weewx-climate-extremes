"""weewx extension "climate-extremes": hot days, heatwaves, tropical nights and last rain.

Copyright (C) 2026 Patrick Okermüller

This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. This program is distributed in the hope that it
will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
FITNESS FOR A PARTICULAR PURPOSE. See the file LICENSE for details.

Two search list extensions for Cheetah skins (skin.conf, section [CheetahGenerator]):

    search_list_extensions = user.climate_extremes.ClimateExtremes, user.climate_extremes.LastRain

Everything is computed through the regular weewx database connection (SQLite or MySQL/MariaDB):
no passwords, no extra tables, no cron jobs.

Definitions (ClimateExtremes; thresholds, night window and output format can be changed in
skin.conf, section [ClimateExtremes], see class Settings and the README):
  Hot day           Calendar day (local time, [00:00, 24:00)) with MAX(outTemp) >= 30 °C.
  Heatwave          >= 3 consecutive hot days (a day without data breaks the run).
                    Only completed days (up to yesterday). Year = year of the first day.
  Current heatwave  Hot days counted backwards from yesterday (max. 30 days), plus today
                    if today's maximum so far is already >= 30 °C. Active from 3 days on.
  Tropical night    Night before day D = (D-1 22:00, D 06:00), boundaries excluded.
                    Tropical if MIN(outTemp) in that window >= 20 °C. A night counts
                    once D 06:00 has been reached. Year = year of D.

Behaviour:
  * "Now" is the time of the report (timespan.stop), not the wall clock, so reports
    are reproducible (tests, regenerating old reports).
  * Warmest night with exactly the same minimum: the earlier night wins.
  * Values of completed days/nights are cached in memory and in a small file
    (climate_extremes_cache.json in the SQLITE_ROOT directory of weewx; can be changed
    with skin.conf [ClimateExtremes] cache_file). A report that runs as its own process
    every minute (weectl report run) therefore only queries the last few days.
    Delete the file to recompute everything once.
  * Nothing is computed until a template actually uses one of the tags.

Speed: the daily summaries (archive_day_outTemp) are used as a pre-filter only. Their
maximum is >= every archive value (it may include LOOP peaks), so a day or night whose
summary maximum is too low can be skipped safely. All candidates are computed exactly
from the archive table.

Tags of ClimateExtremes (formatted strings: German number/date format, e.g. "22,4", "11.07.2025"):
  $trop, $heatwave_count, $warmest_night, $longest_heatwave, $current_heatwave
Plain numbers and ISO dates (e.g. for JSON):
  $extremes
Tags of LastRain:
  $last_rain             Time of the last archive record with rain > 0 (ValueHelper, group_time)
  $time_since_last_rain  Time from then until the report time (ValueHelper, group_deltatime)

Installation: weectl extension install <directory, zip or URL of this repository>
"""

import datetime
import json
import logging
import os
import tempfile
import time

import weewx.units
from weewx.cheetahgenerator import SearchList
from weewx.units import ValueHelper, ValueTuple

VERSION = "1.1.0"

log = logging.getLogger(__name__)

LOOKBACK_DAYS = 30  # a current heatwave is followed back at most this many days


class Settings:
    """Thresholds and output format; defaults match the definitions in the module docstring.

    Set in skin.conf, section [ClimateExtremes] (see README):
      hot_day = 30            # °C, or e.g. "86, degree_F"
      tropical_night = 20     # °C, or e.g. "68, degree_F"
      heatwave_min_days = 3
      night_start = 22        # hour on the previous evening (12..23)
      night_end = 6           # hour in the morning (1..12)
      date_format = %d.%m.%Y  # formatted tags only
      decimal_separator = ,   # formatted tags only
    """

    def __init__(self, hot_day_c=30.0, tropical_night_c=20.0, heatwave_min_days=3,
                 night_start=22, night_end=6, date_format="%d.%m.%Y", decimal_separator=","):
        if not 12 <= night_start <= 23 or not 1 <= night_end <= 12:
            raise ValueError("night_start must be 12..23 and night_end 1..12")
        if heatwave_min_days < 1:
            raise ValueError("heatwave_min_days must be >= 1")
        self.hot_day_c = float(hot_day_c)
        self.tropical_night_c = float(tropical_night_c)
        self.heatwave_min_days = int(heatwave_min_days)
        self.night_start = int(night_start)
        self.night_end = int(night_end)
        self.date_format = date_format
        self.decimal_separator = decimal_separator

    @property
    def night_kind(self):
        """Cache key of the night minimum; depends on the night window."""
        if (self.night_start, self.night_end) == (22, 6):
            return "night_min"
        return "night_min_%d_%d" % (self.night_start, self.night_end)

    def fmt_temp(self, temp_c):
        return ("%.1f" % temp_c).replace(".", self.decimal_separator)

    def fmt_date(self, day):
        return day.strftime(self.date_format)

    @classmethod
    def from_skin(cls, opts):
        """Settings from the [ClimateExtremes] section; invalid values are logged and ignored."""
        def temp_c(value, default):
            if value is None:
                return default
            if isinstance(value, (list, tuple)):
                return weewx.units.convert((float(value[0]), value[1], "group_temperature"), "degree_C")[0]
            return float(value)

        kwargs = {}
        for key, name, conv in (("hot_day", "hot_day_c", lambda v: temp_c(v, 30.0)),
                                ("tropical_night", "tropical_night_c", lambda v: temp_c(v, 20.0)),
                                ("heatwave_min_days", "heatwave_min_days", int),
                                ("night_start", "night_start", int), ("night_end", "night_end", int),
                                ("date_format", "date_format", str),
                                ("decimal_separator", "decimal_separator",
                                 # an unquoted "," is read by configobj as a list
                                 lambda v: "," if isinstance(v, (list, tuple)) else str(v))):
            if key in opts:
                try:
                    kwargs[name] = conv(opts[key])
                except Exception as e:
                    log.error("climate_extremes: invalid %s = %r (%s), using the default", key, opts[key], e)
        try:
            return cls(**kwargs)
        except ValueError as e:
            log.error("climate_extremes: %s, using the defaults", e)
            return cls()


DEFAULTS = Settings()

# Cache of completed days/nights; lives as long as the process (weewxd or weectl).
# Key: (database id, kind, date) -> value in database units
_CACHE = {}
_DISK_VERSION = 1
_disk_loaded = set()


def _disk_key(db_id, unit):
    return "%s|%s|%s" % (db_id[0], db_id[1], unit)


def _load_disk(path, db_id, unit):
    """Load values of completed days from the cache file into _CACHE (once per process)."""
    if not path or (path, db_id) in _disk_loaded:
        return
    _disk_loaded.add((path, db_id))
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") != _DISK_VERSION:
            return
        entry = data.get("entries", {}).get(_disk_key(db_id, unit), {})
        for kind, values in entry.items():
            for day, v in values.items():
                _CACHE.setdefault((db_id, kind, datetime.date.fromisoformat(day)),
                                  tuple(v) if kind.startswith("night_min") else v)
    except FileNotFoundError:
        pass
    except Exception as e:  # broken file: simply recompute
        log.info("climate_extremes: ignoring cache file %s: %s", path, e)


def _save_disk(path, db_id, unit):
    """Write _CACHE (completed days only) atomically to the cache file."""
    if not path:
        return
    try:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") != _DISK_VERSION:
                data = {}
        except Exception:
            data = {}
        entry = {}
        for (dbid, kind, day), v in _CACHE.items():
            if dbid == db_id:
                entry.setdefault(kind, {})[day.isoformat()] = list(v) if isinstance(v, tuple) else v
        data = {"version": _DISK_VERSION, "entries": dict(data.get("entries", {}), **{_disk_key(db_id, unit): entry})}
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".climate_extremes.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception as e:  # never abort the report
        log.info("climate_extremes: cache file %s not written: %s", path, e)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _midnight_ts(day):
    """Unix time of local midnight of the date."""
    return int(time.mktime(day.timetuple()))


def _at_ts(day, hour):
    return int(time.mktime(datetime.datetime.combine(day, datetime.time(hour)).timetuple()))


def find_heatwaves(days, min_len=3):
    """Heatwaves from [(date, is_hot_day, day_max)] (sorted ascending).

    Returns [(start, end, length, max)] of runs with at least min_len hot days.
    """
    events = []
    start = end = cur_max = None
    length = 0
    for day, hot, day_max in days:
        consecutive = end is not None and day == end + datetime.timedelta(days=1)
        if hot and consecutive:
            end = day
            length += 1
            cur_max = max(cur_max, day_max)
        else:
            if length >= min_len:
                events.append((start, end, length, cur_max))
            if hot:
                start = end = day
                length = 1
                cur_max = day_max
            else:
                start = end = cur_max = None
                length = 0
    if length >= min_len:
        events.append((start, end, length, cur_max))
    return events


# --------------------------------------------------------------------------
# Computation
# --------------------------------------------------------------------------

class _Calculator:
    def __init__(self, dbm, now_ts, settings=DEFAULTS):
        self.dbm = dbm
        self.settings = settings
        self.now_ts = now_ts
        self.today = datetime.date.fromtimestamp(now_ts)
        self.db_id = (getattr(dbm, "database_name", None), dbm.table_name)

        unit = weewx.units.getStandardUnitType(dbm.std_unit_system, "outTemp")[0]
        self.unit = unit
        self.hot = self._from_c(settings.hot_day_c)
        self.tropical = self._from_c(settings.tropical_night_c)

        # Pre-filter: maximum per local calendar day from the daily summary
        self.summary_max = {}
        for ts, mx in dbm.genSql("SELECT dateTime, max FROM archive_day_outTemp WHERE max IS NOT NULL"):
            self.summary_max[datetime.date.fromtimestamp(ts)] = mx

    # Units ----------------------------------------------------------------
    def _from_c(self, value_c):
        return weewx.units.convert((value_c, "degree_C", "group_temperature"), self.unit)[0]

    def to_c(self, value):
        return weewx.units.convert((value, self.unit, "group_temperature"), "degree_C")[0]

    # Exact values from the archive (cached for completed periods) ---------
    def _cached(self, kind, day, complete, fn):
        key = (self.db_id, kind, day)
        if key in _CACHE:
            return _CACHE[key]
        value = fn()
        if complete:
            _CACHE[key] = value
        return value

    def day_max(self, day):
        """MAX(outTemp) in the local calendar day [00:00, 24:00), or until now."""
        start = _midnight_ts(day)
        stop = min(_midnight_ts(day + datetime.timedelta(days=1)), self.now_ts + 1)
        complete = day < self.today - datetime.timedelta(days=1)
        return self._cached("day_max", day, complete, lambda: self.dbm.getSql(
            "SELECT MAX(outTemp) FROM archive WHERE dateTime >= ? AND dateTime < ? AND outTemp IS NOT NULL",
            (start, stop))[0])

    def night_min(self, day):
        """(MIN(outTemp), count) in (D-1 night_start, D night_end), default (D-1 22:00, D 06:00)."""
        start = _at_ts(day - datetime.timedelta(days=1), self.settings.night_start)
        stop = _at_ts(day, self.settings.night_end)
        complete = day < self.today - datetime.timedelta(days=1)
        return self._cached(self.settings.night_kind, day, complete, lambda: tuple(self.dbm.getSql(
            "SELECT MIN(outTemp), COUNT(*) FROM archive WHERE dateTime > ? AND dateTime < ? AND outTemp IS NOT NULL",
            (start, stop))))

    def upper_bound(self, *days):
        """Upper bound for all archive values of the calendar days `days`.

        In weewx the record stamped 00:00 belongs to the summary of the previous day,
        while a calendar day here starts at 00:00, so the previous day is always included.
        """
        values = [self.summary_max.get(d - datetime.timedelta(days=k)) for d in days for k in (0, 1)]
        values = [v for v in values if v is not None]
        return max(values) if values else None

    def is_hot(self, day):
        """(is_hot_day, exact_max). Pre-filtered with the daily summary."""
        smax = self.upper_bound(day)
        if smax is None or smax < self.hot:
            return False, None
        mx = self.day_max(day)
        return (mx is not None and mx >= self.hot), mx

    # Results --------------------------------------------------------------
    def heatwaves(self):
        yesterday = self.today - datetime.timedelta(days=1)
        days = []
        all_days = set(self.summary_max) | {d + datetime.timedelta(days=1) for d in self.summary_max}
        for day in sorted(d for d in all_days if d <= yesterday):
            hot, mx = self.is_hot(day)
            days.append((day, hot, mx))
        return find_heatwaves(days, self.settings.heatwave_min_days)

    def current_heatwave(self):
        confirmed = []
        day = self.today - datetime.timedelta(days=1)
        for _ in range(LOOKBACK_DAYS):
            hot, mx = self.is_hot(day)
            if not hot:
                break
            confirmed.append((day, mx))
            day -= datetime.timedelta(days=1)

        today_hot, today_max = self.is_hot(self.today)
        total = len(confirmed) + (1 if today_hot else 0)
        if total < self.settings.heatwave_min_days:
            return None
        values = [mx for _, mx in confirmed] + ([today_max] if today_hot else [])
        return {
            "start": confirmed[-1][0] if confirmed else self.today,
            "days": total,
            "max": max(values),
            "today_included": today_hot,
        }

    def nights(self):
        """Tropical nights per year and the warmest night.

        Upper bound of a night = largest daily maximum of the days it touches (the night
        minimum cannot be higher). Nights are computed exactly in descending order of their
        upper bound until the bound allows neither a tropical night nor a new warmest night.
        """
        if not self.summary_max:
            return {}, None
        first = min(self.summary_max)
        last = self.today if self.now_ts >= _at_ts(self.today, self.settings.night_end) else self.today - datetime.timedelta(days=1)

        candidates = []
        day = first
        while day <= last:
            upper = self.upper_bound(day - datetime.timedelta(days=1), day)
            if upper is not None:
                candidates.append((upper, day))
            day += datetime.timedelta(days=1)
        candidates.sort(key=lambda c: (-c[0], c[1]))

        count = {}
        warmest = None  # (min, date)
        for upper, day in candidates:
            if upper < self.tropical and warmest is not None and upper < warmest[0]:
                break
            mn, cnt = self.night_min(day)
            if not cnt or mn is None:
                continue
            if mn >= self.tropical:
                count[day.year] = count.get(day.year, 0) + 1
            # Tie: the earlier night wins
            if warmest is None or mn > warmest[0] or (mn == warmest[0] and day < warmest[1]):
                warmest = (mn, day)

        for year in range(first.year, last.year + 1):
            count.setdefault(year, 0)
        return count, warmest


def compute(dbm, now_ts, cache_file=None, settings=DEFAULTS):
    """Compute all values. Returns the search list dict."""
    calc = _Calculator(dbm, now_ts, settings)
    _load_disk(cache_file, calc.db_id, calc.unit)
    cached_before = len(_CACHE)
    nights, warmest = calc.nights()
    events = calc.heatwaves()
    current = calc.current_heatwave()
    if len(_CACHE) != cached_before:
        _save_disk(cache_file, calc.db_id, calc.unit)

    years = set(nights)
    if events:
        years |= set(range(min(e[0].year for e in events), max(e[0].year for e in events) + 1))
    heat_count = {y: 0 for y in years}
    for start, _end, _len, _mx in events:
        heat_count[start.year] += 1

    longest = max(events, key=lambda e: (e[2], e[3]), default=None)
    c = calc.to_c

    # --- Formatted tags (German number/date format) ---
    legacy = {
        "trop": {str(y): nights.get(y, 0) for y in sorted(years)},
        "heatwave_count": {str(y): heat_count[y] for y in sorted(years)},
        "warmest_night": {"date": None, "temp_c": None},
        "longest_heatwave": {"start_date": None, "end_date": None, "length_days": None, "max_temp_c": None},
        "current_heatwave": {"active": False, "start_date": None, "length_days": None,
                             "max_temp_c": None, "today_included": False},
    }
    if warmest:
        legacy["warmest_night"] = {"date": settings.fmt_date(warmest[1]), "temp_c": settings.fmt_temp(round(c(warmest[0]), 1))}
    if longest:
        legacy["longest_heatwave"] = {
            "start_date": settings.fmt_date(longest[0]), "end_date": settings.fmt_date(longest[1]),
            "length_days": longest[2], "max_temp_c": settings.fmt_temp(round(c(longest[3]), 1)),
        }
    if current:
        legacy["current_heatwave"] = {
            "active": True, "start_date": settings.fmt_date(current["start"]),
            "length_days": current["days"], "max_temp_c": settings.fmt_temp(round(c(current["max"]), 1)),
            "today_included": current["today_included"],
        }

    # --- Plain numbers and ISO dates (e.g. for JSON) ---
    legacy["extremes"] = {
        "tropical_nights": {str(y): nights.get(y, 0) for y in sorted(years)},
        "heatwave_count": {str(y): heat_count[y] for y in sorted(years)},
        "heatwaves": [
            {"start": s.isoformat(), "end": e.isoformat(), "days": n, "max_c": round(c(mx), 1)}
            for s, e, n, mx in events
        ],
        "warmest_night": None if not warmest else {"date": warmest[1].isoformat(), "min_c": round(c(warmest[0]), 1)},
        "longest_heatwave": None if not longest else {
            "start": longest[0].isoformat(), "end": longest[1].isoformat(),
            "days": longest[2], "max_c": round(c(longest[3]), 1)},
        "current_heatwave": None if not current else {
            "start": current["start"].isoformat(), "days": current["days"],
            "max_c": round(c(current["max"]), 1), "today_included": current["today_included"]},
    }
    return legacy


def _empty():
    return {
        "trop": {}, "heatwave_count": {},
        "warmest_night": {"date": None, "temp_c": None},
        "longest_heatwave": {"start_date": None, "end_date": None, "length_days": None, "max_temp_c": None},
        "current_heatwave": {"active": False, "start_date": None, "length_days": None,
                             "max_temp_c": None, "today_included": False},
        "extremes": {"tropical_nights": {}, "heatwave_count": {}, "heatwaves": [], "warmest_night": None,
                     "longest_heatwave": None, "current_heatwave": None},
    }


TAGS = ("trop", "heatwave_count", "warmest_night", "longest_heatwave", "current_heatwave", "extremes")


class _LazyResult(dict):
    """Behaves like the result dict for Cheetah, but computes only on first access to a tag."""

    def __init__(self, load):
        dict.__init__(self)
        self._load = load
        self._done = False

    def _ensure(self):
        if not self._done:
            self._done = True
            dict.update(self, self._load())

    def __getitem__(self, key):
        if key not in TAGS:
            raise KeyError(key)
        self._ensure()
        return dict.__getitem__(self, key)

    def __contains__(self, key):
        return key in TAGS

    def has_key(self, key):
        return key in TAGS

    def get(self, key, default=None):
        return self[key] if key in TAGS else default

    def keys(self):
        return list(TAGS)

    def items(self):
        self._ensure()
        return dict.items(self)

    def values(self):
        self._ensure()
        return dict.values(self)

    def __iter__(self):
        return iter(TAGS)

    def __len__(self):
        return len(TAGS)


def _default_cache_file(config_dict):
    """climate_extremes_cache.json in the SQLITE_ROOT directory (writable by weewx), else WEEWX_ROOT, else the temp directory."""
    try:
        root = config_dict.get("WEEWX_ROOT", "")
        sqlite_root = config_dict.get("DatabaseTypes", {}).get("SQLite", {}).get("SQLITE_ROOT", "")
        for d in (os.path.join(root, sqlite_root) if sqlite_root else None, root, tempfile.gettempdir()):
            if d and os.path.isdir(d) and os.access(d, os.W_OK):
                return os.path.join(d, "climate_extremes_cache.json")
    except Exception:
        pass
    return None


class ClimateExtremes(SearchList):
    """Hot days, heatwaves and tropical nights (tags: see module docstring)."""

    def __init__(self, generator):
        SearchList.__init__(self, generator)
        self._result = None
        self._stop = None
        opts = generator.skin_dict.get("ClimateExtremes", {}) if hasattr(generator, "skin_dict") else {}
        self._cache_file = opts.get("cache_file") or _default_cache_file(getattr(generator, "config_dict", {}))
        self._settings = Settings.from_skin(opts)

    def get_extension_list(self, timespan, db_lookup):
        # Called once per template: compute only once per report time, and only when a
        # template uses one of the tags
        if self._stop != timespan.stop:
            stop = timespan.stop

            def load():
                t0 = time.time()
                try:
                    result = compute(db_lookup(), stop, self._cache_file, self._settings)
                    log.debug("climate_extremes: computed in %.2f s", time.time() - t0)
                    return result
                except Exception as e:  # never abort the whole report
                    log.error("climate_extremes: computation failed: %s", e)
                    return _empty()

            self._result = _LazyResult(load)
            self._stop = stop
        return [self._result]


# Latest archive timestamp that still belongs to a day: 25 h (day of the switch from DST)
_DAY_WINDOW = 25 * 3600


def last_rain_ts(dbm, stop_ts):
    """Timestamp of the last archive record with rain > 0 up to stop_ts, else None.

    The daily summary (archive_day_rain) finds the day, the archive table then the exact
    record, so the whole archive is never scanned.
    """
    day = dbm.getSql("SELECT MAX(dateTime) FROM archive_day_rain WHERE sum > 0 AND dateTime <= ?",
                     (stop_ts,))[0]
    if day is None:
        return None
    return dbm.getSql("SELECT MAX(dateTime) FROM archive WHERE rain > 0 AND dateTime > ? AND dateTime <= ?",
                      (day, min(stop_ts, day + _DAY_WINDOW)))[0]


class LastRain(SearchList):
    """$last_rain and $time_since_last_rain (see module docstring)."""

    def get_extension_list(self, timespan, db_lookup):
        stop = timespan.stop
        try:
            ts = last_rain_ts(db_lookup(), stop)
        except Exception as e:  # nie den ganzen Report abbrechen
            log.error("climate_extremes: last rain not available: %s", e)
            ts = None
        fmt = dict(formatter=self.generator.formatter, converter=self.generator.converter)
        return [{
            "last_rain": ValueHelper(ValueTuple(ts, "unix_epoch", "group_time"), **fmt),
            "time_since_last_rain": ValueHelper(
                ValueTuple(stop - ts if ts is not None else None, "second", "group_deltatime"),
                context="long_delta", **fmt),
        }]
