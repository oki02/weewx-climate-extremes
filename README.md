# weewx-climate-extremes

Search-list extension for [WeeWX](https://weewx.com) 5: **hot days, heatwaves, tropical nights
and time of last rain** as Cheetah tags. Computed directly from the regular WeeWX database
(SQLite or MySQL): no cron jobs, no extra tables, no passwords.

*Deutsch:* Hitzetage, Hitzewellen, Tropennächte und letzter Regen als Tags für weewx-Skins.

## Installation

```sh
weectl extension install https://github.com/oki02/weewx-climate-extremes/archive/refs/heads/main.zip
# oder aus einem geklonten Ordner:
weectl extension install /pfad/zu/weewx-climate-extremes
```

Dann im Skin (`skin.conf`) eintragen:

```ini
[CheetahGenerator]
    search_list_extensions = user.climate_extremes.ClimateExtremes, user.climate_extremes.LastRain
```

Ein Neustart von weewx ist nur nötig, wenn weewxd den Report erzeugt (nicht bei `weectl report run`).

## Definitionen

| Begriff | Definition |
|---|---|
| Hitzetag | Kalendertag mit Höchstwert ≥ 30 °C |
| Hitzewelle | ≥ 3 Hitzetage direkt hintereinander (ein Tag ohne Daten unterbricht), nur abgeschlossene Tage; Jahr = Startjahr |
| Laufende Hitzewelle | Hitzetage rückwärts ab gestern + heute, wenn das bisherige Maximum schon ≥ 30 °C; aktiv ab 3 Tagen |
| Tropennacht | Tiefstwert zwischen 22 und 6 Uhr (Grenzen ausgeschlossen) ≥ 20 °C; Jahr = Jahr des Morgens |

## Tags

**`ClimateExtremes`**

| Tag | Inhalt |
|---|---|
| `$trop` | Tropennächte je Jahr, z. B. `{"2025": 12}` |
| `$heatwave_count` | Hitzewellen je Jahr |
| `$warmest_night` | `{date: "TT.MM.JJJJ", temp_c: "22,4"}` |
| `$longest_heatwave` | `{start_date, end_date, length_days, max_temp_c}` |
| `$current_heatwave` | `{active, start_date, length_days, max_temp_c, today_included}` |
| `$extremes` | alles als Zahlen und ISO-Daten (für JSON), inkl. Liste aller Hitzewellen |

Die ersten fünf Tags liefern deutsch formatierte Strings (Komma als Dezimaltrennzeichen).

**`LastRain`**

| Tag | Inhalt |
|---|---|
| `$last_rain` | Zeitpunkt des letzten Archivdatensatzes mit Regen, z. B. `$last_rain.format("%d.%m.%Y %H:%M")` |
| `$time_since_last_rain` | Dauer seitdem (bis zum Report-Zeitpunkt), z. B. `$time_since_last_rain.long_form` |

Beispiel:

```
#if $current_heatwave.active
Hitzewelle: Tag $current_heatwave.length_days, bisher bis $current_heatwave.max_temp_c °C
#end if
Tropennächte $current.dateTime.format("%Y"): $trop.get($current.dateTime.format("%Y"), 0)
Letzter Regen: $last_rain ($time_since_last_rain.long_form)
```

## Geschwindigkeit und Cache

Tageszusammenfassungen dienen als Vorfilter, nur Kandidaten werden exakt aus dem Archiv
berechnet. Werte abgeschlossener Tage landen in `climate_extremes_cache.json` (im
`SQLITE_ROOT`-Ordner von weewx). Löschen = einmal alles neu rechnen. Anderer Ort:

```ini
[ClimateExtremes]
    cache_file = /var/lib/weewx/climate_extremes_cache.json
```

Berechnet wird erst, wenn ein Template einen der Tags tatsächlich verwendet.

## Tests

```sh
docker build -f tests/Dockerfile -t climate-extremes-test . && docker run --rm climate-extremes-test
# oder mit installiertem weewx:  sh tests/run.sh
```

Die Tests erzeugen eine Simulator-Station mit festen Testdaten (Hitzewellen, Datenlücke,
Grenzwerte um 22/6 Uhr …) und vergleichen das Ergebnis mit einer einfachen Referenzrechnung.

## Lizenz

GPL-3.0-or-later, siehe [LICENSE](LICENSE). © 2026 Patrick Okermüller
