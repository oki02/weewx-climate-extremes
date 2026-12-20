"""weewx extension "climate-extremes": Hitzetage, Hitzewellen, Tropennächte, letzter Regen.

Copyright (C) 2026 Patrick Okermüller
This program is free software: you can redistribute it and/or modify it under the terms of the
GNU General Public License as published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version. See LICENSE.

Zwei Search-List-Erweiterungen für Cheetah-Skins (skin.conf → [CheetahGenerator]):

    search_list_extensions = user.climate_extremes.ClimateExtremes, user.climate_extremes.LastRain

ClimateExtremes rechnet direkt über die normale weewx-Datenbankverbindung (SQLite oder MySQL):
kein Passwort, keine Zusatztabellen, keine Cronjobs.

Definitionen:
  Tropennacht  Nacht zum Tag D = (D-1 22:00, D 06:00), Grenzen ausgeschlossen.
               Tropennacht, wenn MIN(outTemp) im Fenster >= 20 °C.
               Nächte zählen erst, wenn D 06:00 erreicht ist. Jahr = Jahr von D.
  Hitzetag     Kalendertag (lokale Zeit, [00:00, 24:00)) mit MAX(outTemp) >= 30 °C.
  Hitzewelle   >= 3 Hitzetage direkt hintereinander (ein Tag ohne Daten
               unterbricht). Nur abgeschlossene Tage (bis gestern). Jahr = Startjahr.
  Laufende     Hitzetage rückwärts ab gestern (max. 30 Tage) + heute, falls das
  Hitzewelle   bisherige Tagesmaximum schon >= 30 °C; aktiv ab 3 Tagen.

Verhalten:
  * "Jetzt" ist der Zeitpunkt des Reports (timespan.stop), nicht die Uhr.
    Dadurch sind Reports reproduzierbar (Tests, Nachgenerieren).
  * Wärmste Nacht bei exakt gleichem Minimum: die frühere Nacht.
  * Werte abgeschlossener Tage/Nächte werden gecacht: im Speicher und
    zusätzlich in einer kleinen Datei (climate_extremes_cache.json, im
    SQLITE_ROOT-Ordner von weewx; per skin.conf [ClimateExtremes] cache_file
    änderbar). So muss auch ein Report, der jede Minute als eigener Prozess
    läuft (weectl report run), nur die letzten Tage abfragen.
    Datei löschen = einmal alles neu berechnen.
  * Berechnet wird erst, wenn ein Template einen der Tags wirklich verwendet
    (sonst kostet die Erweiterung nichts).

Geschwindigkeit: Die Tageszusammenfassungen (archive_day_outTemp) dienen nur
als Vorfilter. Ihr Maximum ist >= jedem Archivwert (es enthält ggf. LOOP-
Spitzen), daher kann ein Tag/eine Nacht mit zu niedrigem Tagesmaximum sicher
übersprungen werden. Alle Kandidaten werden exakt aus der archive-Tabelle berechnet.

Tags von ClimateExtremes (formatierte Strings, deutsch):
  $trop, $heatwave_count, $warmest_night, $longest_heatwave, $current_heatwave
Zahlen (z. B. für JSON):
  $extremes
Tags von LastRain:
  $last_rain             Zeitpunkt des letzten Archivdatensatzes mit Regen (ValueHelper, group_time)
  $time_since_last_rain  Dauer seitdem bis zum Report-Zeitpunkt (ValueHelper, group_deltatime)

Installation: weectl extension install <Ordner oder Zip dieses Repos>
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

VERSION = "1.0.0"

log = logging.getLogger(__name__)

HOT_C = 30.0
TROPICAL_C = 20.0
MIN_STREAK_LEN = 3
LOOKBACK_DAYS = 30

# Cache für abgeschlossene Tage/Nächte, lebt so lange wie der weewxd-Prozess.
# Schlüssel: (Datenbank-ID, Art, Datum) -> Wert in Datenbankeinheiten
_CACHE = {}
_DISK_VERSION = 1
_disk_loaded = set()


def _disk_key(db_id, unit):
    return "%s|%s|%s" % (db_id[0], db_id[1], unit)


def _load_disk(path, db_id, unit):
    """Werte abgeschlossener Tage aus der Cache-Datei in _CACHE übernehmen (einmal je Prozess)."""
    if not path or (path, db_id) in _disk_loaded:
        return
    _disk_loaded.add((path, db_id))
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("version") != _DISK_VERSION:
            return
        entry = data.get("entries", {}).get(_disk_key(db_id, unit), {})
        for day, v in entry.get("day_max", {}).items():
            _CACHE.setdefault((db_id, "day_max", datetime.date.fromisoformat(day)), v)
        for day, v in entry.get("night_min", {}).items():
            _CACHE.setdefault((db_id, "night_min", datetime.date.fromisoformat(day)), tuple(v))
    except FileNotFoundError:
        pass
    except Exception as e:  # kaputte Datei → einfach neu berechnen
        log.info("climate_extremes: Cache-Datei %s ignoriert: %s", path, e)


def _save_disk(path, db_id, unit):
    """_CACHE (nur abgeschlossene Tage) atomar in die Cache-Datei schreiben."""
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
        entry = {"day_max": {}, "night_min": {}}
        for (dbid, kind, day), v in _CACHE.items():
            if dbid == db_id:
                entry[kind][day.isoformat()] = list(v) if isinstance(v, tuple) else v
        data = {"version": _DISK_VERSION, "entries": dict(data.get("entries", {}), **{_disk_key(db_id, unit): entry})}
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=".climate_extremes.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception as e:  # nie den Report abbrechen
        log.info("climate_extremes: Cache-Datei %s nicht geschrieben: %s", path, e)


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------

def _midnight_ts(day):
    """Unix-Zeit für lokale Mitternacht des Datums (wie UNIX_TIMESTAMP(DATE) in MySQL)."""
    return int(time.mktime(day.timetuple()))


def _at_ts(day, hour):
    return int(time.mktime(datetime.datetime.combine(day, datetime.time(hour)).timetuple()))


def _fmt_de(temp_c):
    """Wie im Original: eine Nachkommastelle, Komma als Dezimaltrennzeichen."""
    return f"{temp_c:.1f}".replace(".", ",")


def find_heatwaves(days):
    """Hitzewellen aus [(date, ist_hitzetag, tagesmax)] (aufsteigend sortiert).

    Gibt [(start, ende, länge, max)] zurück. Logik identisch zu heatwave_stats.py.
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
            if length >= MIN_STREAK_LEN:
                events.append((start, end, length, cur_max))
            if hot:
                start = end = day
                length = 1
                cur_max = day_max
            else:
                start = end = cur_max = None
                length = 0
    if length >= MIN_STREAK_LEN:
        events.append((start, end, length, cur_max))
    return events


# --------------------------------------------------------------------------
# Berechnung
# --------------------------------------------------------------------------

class _Calculator:
    def __init__(self, dbm, now_ts):
        self.dbm = dbm
        self.now_ts = now_ts
        self.today = datetime.date.fromtimestamp(now_ts)
        self.db_id = (getattr(dbm, "database_name", None), dbm.table_name)

        unit = weewx.units.getStandardUnitType(dbm.std_unit_system, "outTemp")[0]
        self.unit = unit
        self.hot = self._from_c(HOT_C)
        self.tropical = self._from_c(TROPICAL_C)

        # Vorfilter: Tagesmaximum je lokalem Kalendertag aus der Tageszusammenfassung
        self.summary_max = {}
        for ts, mx in dbm.genSql("SELECT dateTime, max FROM archive_day_outTemp WHERE max IS NOT NULL"):
            self.summary_max[datetime.date.fromtimestamp(ts)] = mx

    # Einheiten ------------------------------------------------------------
    def _from_c(self, value_c):
        return weewx.units.convert((value_c, "degree_C", "group_temperature"), self.unit)[0]

    def to_c(self, value):
        return weewx.units.convert((value, self.unit, "group_temperature"), "degree_C")[0]

    # Exakte Werte aus dem Archiv (mit Cache für abgeschlossene Zeiträume) --
    def _cached(self, kind, day, complete, fn):
        key = (self.db_id, kind, day)
        if key in _CACHE:
            return _CACHE[key]
        value = fn()
        if complete:
            _CACHE[key] = value
        return value

    def day_max(self, day):
        """MAX(outTemp) im lokalen Kalendertag [00:00, 24:00) bzw. bis jetzt."""
        start = _midnight_ts(day)
        stop = min(_midnight_ts(day + datetime.timedelta(days=1)), self.now_ts + 1)
        complete = day < self.today - datetime.timedelta(days=1)
        return self._cached("day_max", day, complete, lambda: self.dbm.getSql(
            "SELECT MAX(outTemp) FROM archive WHERE dateTime >= ? AND dateTime < ? AND outTemp IS NOT NULL",
            (start, stop))[0])

    def night_min(self, day):
        """(MIN(outTemp), Anzahl) in (D-1 22:00, D 06:00)."""
        start = _at_ts(day - datetime.timedelta(days=1), 22)
        stop = _at_ts(day, 6)
        complete = day < self.today - datetime.timedelta(days=1)
        return self._cached("night_min", day, complete, lambda: tuple(self.dbm.getSql(
            "SELECT MIN(outTemp), COUNT(*) FROM archive WHERE dateTime > ? AND dateTime < ? AND outTemp IS NOT NULL",
            (start, stop))))

    def upper_bound(self, *days):
        """Obere Schranke für alle Archivwerte der Kalendertage `days`.

        Der Datensatz um 00:00 Uhr gehört in weewx zur Zusammenfassung des
        Vortags, im Original (DATE(FROM_UNIXTIME)) aber zum neuen Tag – daher
        wird der Vortag immer mit einbezogen.
        """
        values = [self.summary_max.get(d - datetime.timedelta(days=k)) for d in days for k in (0, 1)]
        values = [v for v in values if v is not None]
        return max(values) if values else None

    def is_hot(self, day):
        """(ist_hitzetag, exaktes_max). Vorfilter über die Tageszusammenfassung."""
        smax = self.upper_bound(day)
        if smax is None or smax < self.hot:
            return False, None
        mx = self.day_max(day)
        return (mx is not None and mx >= self.hot), mx

    # Auswertungen ---------------------------------------------------------
    def heatwaves(self):
        yesterday = self.today - datetime.timedelta(days=1)
        days = []
        all_days = set(self.summary_max) | {d + datetime.timedelta(days=1) for d in self.summary_max}
        for day in sorted(d for d in all_days if d <= yesterday):
            hot, mx = self.is_hot(day)
            days.append((day, hot, mx))
        return find_heatwaves(days)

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
        if total < MIN_STREAK_LEN:
            return None
        values = [mx for _, mx in confirmed] + ([today_max] if today_hot else [])
        return {
            "start": confirmed[-1][0] if confirmed else self.today,
            "days": total,
            "max": max(values),
            "today_included": today_hot,
        }

    def nights(self):
        """Tropennächte je Jahr und wärmste Nacht.

        Obergrenze einer Nacht = größtes Tagesmaximum der berührten Tage
        (das Nachtminimum kann nicht darüber liegen). Nächte werden absteigend nach Obergrenze exakt berechnet, bis
        die Obergrenze weder Tropennacht noch neue wärmste Nacht erlaubt.
        """
        if not self.summary_max:
            return {}, None
        first = min(self.summary_max)
        last = self.today if self.now_ts >= _at_ts(self.today, 6) else self.today - datetime.timedelta(days=1)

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
            # Gleichstand: frühere Nacht (im alten SQL ohne festgelegte Reihenfolge)
            if warmest is None or mn > warmest[0] or (mn == warmest[0] and day < warmest[1]):
                warmest = (mn, day)

        for year in range(first.year, last.year + 1):
            count.setdefault(year, 0)
        return count, warmest


def compute(dbm, now_ts, cache_file=None):
    """Berechnet alle Werte. Gibt das Search-List-Dict zurück."""
    calc = _Calculator(dbm, now_ts)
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

    # --- Legacy-Tags (gleiche Schlüssel und Formate wie das Original) ---
    legacy = {
        "trop": {str(y): nights.get(y, 0) for y in sorted(years)},
        "heatwave_count": {str(y): heat_count[y] for y in sorted(years)},
        "warmest_night": {"date": None, "temp_c": None},
        "longest_heatwave": {"start_date": None, "end_date": None, "length_days": None, "max_temp_c": None},
        "current_heatwave": {"active": False, "start_date": None, "length_days": None,
                             "max_temp_c": None, "today_included": False},
    }
    if warmest:
        legacy["warmest_night"] = {"date": warmest[1].strftime("%d.%m.%Y"), "temp_c": _fmt_de(round(c(warmest[0]), 1))}
    if longest:
        legacy["longest_heatwave"] = {
            "start_date": longest[0].strftime("%d.%m.%Y"), "end_date": longest[1].strftime("%d.%m.%Y"),
            "length_days": longest[2], "max_temp_c": _fmt_de(round(c(longest[3]), 1)),
        }
    if current:
        legacy["current_heatwave"] = {
            "active": True, "start_date": current["start"].strftime("%d.%m.%Y"),
            "length_days": current["days"], "max_temp_c": _fmt_de(round(c(current["max"]), 1)),
            "today_included": current["today_included"],
        }

    # --- Zahlen für /v2/stats.json ---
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
    """Verhält sich für Cheetah wie das Ergebnis-Dict, rechnet aber erst beim ersten Zugriff auf einen Tag."""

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
    """climate_extremes_cache.json im SQLITE_ROOT-Ordner (beschreibbar für weewx), sonst Temp-Ordner."""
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
    """Hitzetage, Hitzewellen und Tropennächte (Tags siehe Modulbeschreibung)."""

    def __init__(self, generator):
        SearchList.__init__(self, generator)
        self._result = None
        self._stop = None
        opts = generator.skin_dict.get("ClimateExtremes", {}) if hasattr(generator, "skin_dict") else {}
        self._cache_file = opts.get("cache_file") or _default_cache_file(getattr(generator, "config_dict", {}))

    def get_extension_list(self, timespan, db_lookup):
        # Wird pro Template aufgerufen – je Report-Zeitpunkt nur einmal rechnen, und erst wenn ein
        # Template einen der Tags verwendet
        if self._stop != timespan.stop:
            stop = timespan.stop

            def load():
                t0 = time.time()
                try:
                    result = compute(db_lookup(), stop, self._cache_file)
                    log.debug("climate_extremes: berechnet in %.2f s", time.time() - t0)
                    return result
                except Exception as e:  # nie den ganzen Report abbrechen
                    log.error("climate_extremes: Fehler bei der Berechnung: %s", e)
                    return _empty()

            self._result = _LazyResult(load)
            self._stop = stop
        return [self._result]


# Spätester Zeitpunkt eines Archivdatensatzes, der noch zum Tag gehört: 25 h (Umstellung auf Winterzeit)
_DAY_WINDOW = 25 * 3600


def last_rain_ts(dbm, stop_ts):
    """Zeitstempel des letzten Archivdatensatzes mit rain > 0 bis stop_ts, sonst None.

    Die Tageszusammenfassung (archive_day_rain) findet den Tag, die archive-Tabelle dann den
    genauen Datensatz – so wird nie das ganze Archiv durchsucht.
    """
    day = dbm.getSql("SELECT MAX(dateTime) FROM archive_day_rain WHERE sum > 0 AND dateTime <= ?",
                     (stop_ts,))[0]
    if day is None:
        return None
    return dbm.getSql("SELECT MAX(dateTime) FROM archive WHERE rain > 0 AND dateTime > ? AND dateTime <= ?",
                      (day, min(stop_ts, day + _DAY_WINDOW)))[0]


class LastRain(SearchList):
    """$last_rain und $time_since_last_rain (siehe Modulbeschreibung)."""

    def get_extension_list(self, timespan, db_lookup):
        stop = timespan.stop
        try:
            ts = last_rain_ts(db_lookup(), stop)
        except Exception as e:  # nie den ganzen Report abbrechen
            log.error("climate_extremes: letzter Regen nicht ermittelbar: %s", e)
            ts = None
        fmt = dict(formatter=self.generator.formatter, converter=self.generator.converter)
        return [{
            "last_rain": ValueHelper(ValueTuple(ts, "unix_epoch", "group_time"), **fmt),
            "time_since_last_rain": ValueHelper(
                ValueTuple(stop - ts if ts is not None else None, "second", "group_deltatime"),
                context="long_delta", **fmt),
        }]
