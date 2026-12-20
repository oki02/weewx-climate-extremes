"""Füllt die weewx-Datenbank mit deterministischen Testdaten (US-Einheiten wie die Station).

Zeitraum 01.01.2025 – 15.07.2026 14:00 (fest, damit jede Ausgabe reproduzierbar ist:
`weectl report run` verwendet den letzten Datensatz als "jetzt").

Eingebaute Szenarien (geprüft in check_extremes.py):
  * Hitzewellen 2025: 24.–26.06. (3 Tage), 08.–14.07. (7 Tage)
  * 02.–03.08.2025: nur 2 Hitzetage -> keine Hitzewelle
  * 10.–15.08.2025 mit Datenlücke am 12.08. -> nur 13.–15.08. zählt
  * Nacht zum 11.07.2025: Ausreißer genau um 22:00 und 06:00 (Grenzen gehören
    nicht zum Nachtfenster) -> bleibt Tropennacht
  * 12.–15.07.2026: laufende Hitzewelle inkl. heute
  * Gewitter gestern 17–18 Uhr (Regen-Diagramm)
Aufruf: python seed.py /data/weewx.conf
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

# Temperatur-Aufschlag je Tag (°C) für die Szenarien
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
BOUNDARY_NIGHT = date(2025, 7, 11)  # Ausreißer am 10.07. 22:00 und 11.07. 06:00


def daily_mean(d, anomaly):
    doy = d.timetuple().tm_yday
    # Sommer-Mittel max. ~20 °C: ohne Szenario-Aufschlag bleibt Tmax < 30 °C
    return 9.0 - 11.0 * math.cos(2 * math.pi * (doy - 15) / 365) + anomaly + HEAT.get(d, 0.0)


def records():
    rnd = random.Random(42)
    end_dt = datetime.fromtimestamp(END, TZ)
    yesterday = end_dt.date() - timedelta(days=1)

    # Tagesanomalien vorab (glatter Zufallsverlauf), an Hitzetagen neutral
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

        # Tagesgang: Minimum ~05 Uhr, Maximum ~15 Uhr; vor 05 Uhr gilt noch der Vortag
        diurnal = -math.cos((hour - 3) / 24 * 2 * math.pi)
        base_day = day - timedelta(days=1) if hour < 5 else day
        mean = daily_mean(base_day, anomaly.get(base_day, 0.0))
        temp = mean + 6.5 * diurnal + rnd.uniform(-0.3, 0.3)

        # Grenzfall: Werte genau um 22:00 und 06:00 liegen außerhalb des Nachtfensters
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
        yield weewx.units.to_US(rec)  # die echte Station speichert in US-Einheiten
        ts += INTERVAL


def main():
    _, config_dict = weecfg.read_config(sys.argv[1])
    with weewx.manager.open_manager_with_config(config_dict, "wx_binding", initialize=True) as db:
        db.addRecord(records())
        print(f"Testdaten {START} bis {datetime.fromtimestamp(END, TZ)} geschrieben "
              f"(letzter Datensatz: {db.lastGoodStamp()}, Einheiten: US)")


if __name__ == "__main__":
    main()
