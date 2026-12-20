"""Prüft user/climate_extremes.py gegen die Referenzlogik (reference_extremes.py) und die Szenarien aus seed.py.

Läuft im Container nach dem Seeden. Prüft mehrere Report-Zeitpunkte und die
eingebauten Szenarien aus seed.py. Exit-Code 1 bei Abweichungen.
Aufruf: python tests/check_extremes.py <weewx.conf>  (siehe tests/run.sh)
"""
import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import weecfg
import weewx.manager

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from user import climate_extremes  # noqa: E402

from reference_extremes import reference  # noqa: E402

TZ = ZoneInfo("Europe/Vienna")
LEGACY_KEYS = ["trop", "heatwave_count", "warmest_night", "longest_heatwave", "current_heatwave"]


def ts(*args):
    return int(datetime(*args, tzinfo=TZ).timestamp())


# Report-Zeitpunkte: Ende der Daten, Grenzfälle um 06:00, mitten in einer Hitzewelle
NOWS = {
    "Ende der Testdaten": None,
    "11.07.2025 05:55 (Nacht noch offen)": ts(2025, 7, 11, 5, 55),
    "11.07.2025 06:00 (Nacht abgeschlossen)": ts(2025, 7, 11, 6, 0),
    "13.07.2025 12:00 (laufende Hitzewelle)": ts(2025, 7, 13, 12, 0),
    "03.08.2025 20:00 (nur 2 Hitzetage)": ts(2025, 8, 3, 20, 0),
    "14.08.2025 23:00 (nach Datenlücke)": ts(2025, 8, 14, 23, 0),
}


def main():
    _, config_dict = weecfg.read_config(sys.argv[1])
    failed = 0
    with weewx.manager.open_manager_with_config(config_dict, "wx_binding") as db:
        rows = list(db.genSql("SELECT dateTime, outTemp FROM archive WHERE outTemp IS NOT NULL ORDER BY dateTime"))
        for label, now in NOWS.items():
            now = now or db.lastGoodStamp()
            climate_extremes._CACHE.clear()
            t0 = time.time()
            new = climate_extremes.compute(db, now)
            dt = time.time() - t0
            ref = reference(rows, now)
            diffs = [k for k in LEGACY_KEYS if new[k] != ref[k]]
            if diffs:
                failed += 1
                print(f"✗ {label}: Abweichung in {diffs}")
                for k in diffs:
                    print(f"    neu:      {new[k]}\n    referenz: {ref[k]}")
            else:
                print(f"✓ {label}: identisch zur Cron-Logik ({dt:.2f} s)")

        # Szenarien aus seed.py am Ende der Testdaten
        climate_extremes._CACHE.clear()
        r = climate_extremes.compute(db, db.lastGoodStamp())
        x = r["extremes"]
        waves = {(w["start"], w["days"]) for w in x["heatwaves"]}
        expect = {
            "Hitzewelle 24.–26.06.2025": ("2025-06-24", 3) in waves,
            "Hitzewelle 08.–14.07.2025 (längste)": x["longest_heatwave"]["start"] == "2025-07-08"
                                                   and x["longest_heatwave"]["days"] == 7,
            "02.–03.08.2025 ist keine Hitzewelle": not any(s.startswith("2025-08-02") for s, _ in waves),
            "Datenlücke 12.08.2025 trennt die Serie": ("2025-08-13", 3) in waves,
            "3 Hitzewellen in 2025": x["heatwave_count"].get("2025") == 3,
            "Laufende Hitzewelle seit 12.07.2026 inkl. heute": x["current_heatwave"] is not None
                and x["current_heatwave"]["start"] == "2026-07-12" and x["current_heatwave"]["today_included"],
            "Tropennächte vorhanden": sum(x["tropical_nights"].values()) >= 5,
        }
        # Grenzfall: Ausreißer um 22:00/06:00 dürfen die Nacht zum 11.07.2025 nicht kippen
        night = db.getSql("SELECT MIN(outTemp) FROM archive WHERE dateTime > ? AND dateTime < ?",
                          (ts(2025, 7, 10, 22, 0), ts(2025, 7, 11, 6, 0)))[0]
        expect["Nacht 11.07.2025: Grenzwerte ausgeschlossen"] = night >= 68
        # Letzter Regen: neu vs. einfache Abfrage über das ganze Archiv
        for label, now in NOWS.items():
            now = now or db.lastGoodStamp()
            want = db.getSql("SELECT MAX(dateTime) FROM archive WHERE rain > 0 AND dateTime <= ?", (now,))[0]
            expect[f"Letzter Regen ({label})"] = climate_extremes.last_rain_ts(db, now) == want
        expect["Letzter Regen vor Beginn der Daten: None"] = climate_extremes.last_rain_ts(db, ts(2024, 12, 1, 0, 0)) is None

        for name, ok in expect.items():
            print(("✓ " if ok else "✗ ") + name)
            failed += 0 if ok else 1

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
