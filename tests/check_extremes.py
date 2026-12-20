# Copyright (C) 2026 Patrick Okermüller – GPL-3.0-or-later, see LICENSE
"""Checks bin/user/climate_extremes.py against the reference implementation and the scenarios of seed.py.

Runs after seeding, for several report times. Exit code 1 on any difference.
Usage: python tests/check_extremes.py <weewx.conf>  (see tests/run.sh)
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


# Report times: end of data, edge cases around 06:00, in the middle of a heatwave
NOWS = {
    "end of test data": None,
    "2025-07-11 05:55 (night still open)": ts(2025, 7, 11, 5, 55),
    "2025-07-11 06:00 (night completed)": ts(2025, 7, 11, 6, 0),
    "2025-07-13 12:00 (current heatwave)": ts(2025, 7, 13, 12, 0),
    "2025-08-03 20:00 (only 2 hot days)": ts(2025, 8, 3, 20, 0),
    "2025-08-14 23:00 (after data gap)": ts(2025, 8, 14, 23, 0),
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
                print(f"✗ {label}: differs in {diffs}")
                for k in diffs:
                    print(f"    extension: {new[k]}\n    reference: {ref[k]}")
            else:
                print(f"✓ {label}: same as reference ({dt:.2f} s)")

        # Scenarios of seed.py at the end of the test data
        climate_extremes._CACHE.clear()
        r = climate_extremes.compute(db, db.lastGoodStamp())
        x = r["extremes"]
        waves = {(w["start"], w["days"]) for w in x["heatwaves"]}
        expect = {
            "heatwave 2025-06-24..26": ("2025-06-24", 3) in waves,
            "heatwave 2025-07-08..14 (longest)": x["longest_heatwave"]["start"] == "2025-07-08"
                                                   and x["longest_heatwave"]["days"] == 7,
            "2025-08-02..03 is no heatwave": not any(s.startswith("2025-08-02") for s, _ in waves),
            "data gap 2025-08-12 breaks the run": ("2025-08-13", 3) in waves,
            "3 heatwaves in 2025": x["heatwave_count"].get("2025") == 3,
            "current heatwave since 2026-07-12 including today": x["current_heatwave"] is not None
                and x["current_heatwave"]["start"] == "2026-07-12" and x["current_heatwave"]["today_included"],
            "tropical nights present": sum(x["tropical_nights"].values()) >= 5,
        }
        # Edge case: outliers at 22:00/06:00 must not affect the night before 2025-07-11
        night = db.getSql("SELECT MIN(outTemp) FROM archive WHERE dateTime > ? AND dateTime < ?",
                          (ts(2025, 7, 10, 22, 0), ts(2025, 7, 11, 6, 0)))[0]
        expect["night before 2025-07-11: boundaries excluded"] = night >= 68
        # Last rain: extension vs. a plain query over the whole archive
        for label, now in NOWS.items():
            now = now or db.lastGoodStamp()
            want = db.getSql("SELECT MAX(dateTime) FROM archive WHERE rain > 0 AND dateTime <= ?", (now,))[0]
            expect[f"last rain ({label})"] = climate_extremes.last_rain_ts(db, now) == want
        expect["last rain before start of data: None"] = climate_extremes.last_rain_ts(db, ts(2024, 12, 1, 0, 0)) is None

        for name, ok in expect.items():
            print(("✓ " if ok else "✗ ") + name)
            failed += 0 if ok else 1

    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
