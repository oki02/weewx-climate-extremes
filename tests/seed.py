# Copyright (C) 2026 Patrick Okermüller – GPL-3.0-or-later, see LICENSE
"""Fills the weewx database with deterministic test data (US units).

Period 2025-01-01 to 2026-07-15 14:00 (fixed, so every result is reproducible:
`weectl report run` uses the last record as "now").

Built-in scenarios (checked in check_extremes.py):
  * Heatwaves 2025: 06-24..06-26 (3 days), 07-08..07-14 (7 days)
  * 2025-08-02..08-03: only 2 hot days -> no heatwave
  * 2025-08-10..08-15 with a data gap on 08-12 -> only 08-13..08-15 counts
  * Night before 2025-07-11: outliers exactly at 22:00 and 06:00 (the boundaries
    are not part of the night window) -> stays a tropical night
  * 2026-07-12..07-15: current heatwave including today
  * Thunderstorm yesterday 17-18 h (rain)
Usage: python seed.py <weewx.conf>
"""
import math
import random
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import weecfg
import weewx
import weewx.manager
import weewx.units
import weewx.wxformulas as wxf

TZ = ZoneInfo("Europe/Vienna")
START = date(2025, 1, 1)
END = int(datetime(2026, 7, 15, 14, 0, tzinfo=TZ).timestamp())
INTERVAL = 300

# Temperature bump per day (°C) for the scenarios
HEAT = {}
for first, last, bump in [
    ((2025, 6, 24), (2025, 6, 26), 8.5),
    ((2025, 7, 8), (2025, 7, 14), 10.0),
    ((2025, 8, 2), (2025, 8, 3), 8.5),
    ((2025, 8, 10), (2025, 8, 15), 8.5),
    ((2026, 7, 12), (2026, 7, 15), 10.0),
]:
    d = date(*first)
    while d <= date(*last):
        HEAT[d] = bump
        d += timedelta(days=1)

GAP_DAY = date(2025, 8, 12)
BOUNDARY_NIGHT = date(2025, 7, 11)  # outliers on 07-10 22:00 and 07-11 06:00


def daily_mean(d, anomaly):
    doy = d.timetuple().tm_yday
    # summer mean max ~20 °C: without a scenario bump Tmax stays < 30 °C
    return 9.0 - 11.0 * math.cos(2 * math.pi * (doy - 15) / 365) + anomaly + HEAT.get(d, 0.0)


def records():
    rnd = random.Random(42)
    end_dt = datetime.fromtimestamp(END, TZ)
    yesterday = end_dt.date() - timedelta(days=1)

    # daily anomalies in advance (smooth random walk), neutral on hot days
    anomaly, a = {}, 0.0
    d = START - timedelta(days=1)
    while d <= end_dt.date():
        a = 0.8 * a + rnd.gauss(0, 1.2)
        anomaly[d] = 0.0 if d in HEAT else max(min(a, 3.0), -6.0)
        d += timedelta(days=1)

    ts = int(datetime.combine(START, datetime.min.time(), TZ).timestamp()) + INTERVAL
    while ts <= END:
        lt = datetime.fromtimestamp(ts, TZ)
        day = lt.date()
        if day == GAP_DAY:
            ts += INTERVAL
            continue
        hour = lt.hour + lt.minute / 60

        # diurnal cycle: minimum ~05 h, maximum ~15 h; before 05 h the previous day applies
        diurnal = -math.cos((hour - 3) / 24 * 2 * math.pi)
        base_day = day - timedelta(days=1) if hour < 5 else day
        mean = daily_mean(base_day, anomaly.get(base_day, 0.0))
        temp = mean + 6.5 * diurnal + rnd.uniform(-0.3, 0.3)

        # edge case: values exactly at 22:00 and 06:00 are outside the night window
        if (day == BOUNDARY_NIGHT - timedelta(days=1) and lt.hour == 22 and lt.minute == 0) or \
           (day == BOUNDARY_NIGHT and lt.hour == 6 and lt.minute == 0):
            temp = 15.0

        hum = max(25.0, min(98.0, 65 - 22 * diurnal + rnd.uniform(-2, 2)))
        baro = 1016 + 6 * math.sin(ts / 86400 / 4 * 2 * math.pi) + rnd.uniform(-0.2, 0.2)
        wind = max(0.0, 2.5 + 1.5 * max(diurnal, 0) + rnd.uniform(-1, 1))  # m/s
        gust = wind + rnd.uniform(0.5, 3)
        wdir = (240 + 40 * math.sin(ts / 7200) + rnd.uniform(-15, 15)) % 360

        doy = day.timetuple().tm_yday
        daylen = 12 + 4 * math.sin(2 * math.pi * (doy - 80) / 365)
        sunrise, sunset = 12.5 - daylen / 2, 12.5 + daylen / 2
        sun = math.sin((hour - sunrise) / daylen * math.pi) if sunrise <= hour <= sunset else 0.0
        peak = 500 + 350 * math.sin(2 * math.pi * (doy - 80) / 365)
        radiation = max(0.0, peak * sun * rnd.uniform(0.85, 1.0))
        uv = round(8 * radiation / 850, 1)

        rain = 0.0
        if day == yesterday and 17 <= hour < 18:
            rain = round(rnd.uniform(0.4, 2.0), 1)
        elif day.day % 9 == 0 and 14 <= hour < 15 and day not in HEAT:
            rain = 0.2

        rec = {
            "dateTime": ts, "usUnits": weewx.METRICWX, "interval": INTERVAL // 60,
            "outTemp": round(temp, 2), "outHumidity": round(hum, 0),
            "barometer": round(baro, 1), "pressure": round(baro - 20.5, 1),
            "windSpeed": round(wind, 1), "windGust": round(gust, 1),
            "windDir": round(wdir, 0), "windGustDir": round(wdir, 0),
            "rain": rain, "rainRate": rain * 12,
            "radiation": round(radiation, 0), "UV": uv,
            "dewpoint": wxf.dewpointC(temp, hum), "heatindex": wxf.heatindexC(temp, hum),
            "windchill": wxf.windchillMetricWX(temp, wind), "appTemp": wxf.apptempC(temp, hum, wind),
            "inTemp": 23.5, "inHumidity": 45.0,
        }
        yield weewx.units.to_US(rec)  # many stations store US units
        ts += INTERVAL


def main():
    _, config_dict = weecfg.read_config(sys.argv[1])
    with weewx.manager.open_manager_with_config(config_dict, "wx_binding", initialize=True) as db:
        db.addRecord(records())
        print(f"Test data {START} to {datetime.fromtimestamp(END, TZ)} written "
              f"(last record: {db.lastGoodStamp()}, units: US)")


if __name__ == "__main__":
    main()
