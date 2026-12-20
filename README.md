# weewx-climate-extremes

[![Test](https://github.com/oki02/weewx-climate-extremes/actions/workflows/test.yml/badge.svg)](https://github.com/oki02/weewx-climate-extremes/actions/workflows/test.yml)

Search list extension for [WeeWX](https://weewx.com): **hot days, heatwaves, tropical nights and
the time of the last rain** as Cheetah tags for your skin.

- Computed from the regular WeeWX database (SQLite or MySQL/MariaDB): no cron jobs, no extra
  tables, no passwords.
- Fast: daily summaries are used as a pre-filter, completed days are cached on disk. A report
  that runs every minute only looks at the last few days.
- Lazy: nothing is computed unless a template uses one of the tags.

*Deutsch:* Hitzetage, Hitzewellen, Tropennächte und letzter Regen als Tags für weewx-Skins.
Die formatierten Tags liefern deutsche Zahlen- und Datumsformate (siehe unten).

## Requirements

- WeeWX 5 (tested with 5.6)
- Python 3.7 or later (tested with 3.11 and 3.13)
- `outTemp` and `rain` in the archive (standard schema)

## Installation

```sh
weectl extension install https://github.com/oki02/weewx-climate-extremes/archive/refs/tags/v1.1.0.zip
```

Then add the extensions to your skin's `skin.conf`:

```ini
[CheetahGenerator]
    search_list_extensions = user.climate_extremes.ClimateExtremes, user.climate_extremes.LastRain
```

Both are independent; list only the one you need. Restart WeeWX if `weewxd` generates the report.

Uninstall: `weectl extension uninstall climate-extremes`

## Definitions

| Term | Definition |
|---|---|
| Hot day | Calendar day (local time) with a maximum temperature ≥ 30 °C |
| Heatwave | At least 3 consecutive hot days; a day without data breaks the run. Only completed days count; the year is the year of the first day |
| Current heatwave | Hot days counted back from yesterday, plus today if today's maximum so far is already ≥ 30 °C; active from 3 days on |
| Tropical night | Minimum temperature between 22:00 and 06:00 (boundaries excluded) ≥ 20 °C; counts once 06:00 is reached; the year is the year of the morning |

These are the defaults. Thresholds, night window and output format can be changed, see
[Configuration](#configuration).

## Tags

### `ClimateExtremes`

Formatted values (default: decimal comma and dates as `DD.MM.YYYY`, see [Configuration](#configuration)):

| Tag | Content |
|---|---|
| `$trop` | Tropical nights per year, e.g. `{'2025': 12, '2026': 3}` |
| `$heatwave_count` | Heatwaves per year |
| `$warmest_night` | `date`, `temp_c` |
| `$longest_heatwave` | `start_date`, `end_date`, `length_days`, `max_temp_c` |
| `$current_heatwave` | `active`, `start_date`, `length_days`, `max_temp_c`, `today_included` |

Plain numbers and ISO dates, for JSON or your own formatting:

| Tag | Content |
|---|---|
| `$extremes.tropical_nights` | `{'2025': 12, ...}` |
| `$extremes.heatwave_count` | `{'2025': 3, ...}` |
| `$extremes.heatwaves` | list of `{start, end, days, max_c}` |
| `$extremes.warmest_night` | `{date, min_c}` or `None` |
| `$extremes.longest_heatwave` | `{start, end, days, max_c}` or `None` |
| `$extremes.current_heatwave` | `{start, days, max_c, today_included}` or `None` |

Temperatures in `$extremes` are in °C.

### `LastRain`

| Tag | Content |
|---|---|
| `$last_rain` | Time of the last archive record with rain (a normal WeeWX time value) |
| `$time_since_last_rain` | Time from then until the report time (a WeeWX time delta) |

### Example

```
#if $current_heatwave.active
Heatwave: day $current_heatwave.length_days, max so far $current_heatwave.max_temp_c °C
#end if
Tropical nights $current.dateTime.format("%Y"): $trop.get($current.dateTime.format("%Y"), 0)
Longest heatwave: $longest_heatwave.start_date – $longest_heatwave.end_date ($longest_heatwave.length_days days)
Warmest night: $warmest_night.date, $warmest_night.temp_c °C
Last rain: $last_rain.format("%Y-%m-%d %H:%M") ($time_since_last_rain.long_form)
```

Output:

```
Heatwave: day 4, max so far 36,8 °C
Tropical nights 2026: 3
Longest heatwave: 08.07.2025 – 14.07.2025 (7 days)
Warmest night: 14.07.2025, 23,3 °C
Last rain: 2026-07-14 17:55 (0 days, 20 hours, 5 minutes)
```

## Configuration

All settings are optional and go into the `skin.conf` of the skin that uses the tags:

```ini
[ClimateExtremes]
    hot_day = 30               # hot day: maximum >= this (°C)
    tropical_night = 20        # tropical night: night minimum >= this (°C)
    heatwave_min_days = 3      # consecutive hot days for a heatwave
    night_start = 22           # night window: from this hour on the previous evening (12-23) ...
    night_end = 6              # ... to this hour in the morning (1-12), boundaries excluded
    date_format = %d.%m.%Y     # formatted tags only
    decimal_separator = ,      # formatted tags only
    cache_file = /var/lib/weewx/climate_extremes_cache.json
```

Temperatures can also be given with a unit, e.g. `hot_day = 86, degree_F`. Invalid values are
logged and replaced by the default. `$extremes` always uses °C and ISO dates.

Example for an English skin: `date_format = %Y-%m-%d` and `decimal_separator = .`

## Cache

Values of completed days are stored in `climate_extremes_cache.json` in the `SQLITE_ROOT`
directory of WeeWX (otherwise `WEEWX_ROOT` or the temp directory), or in `cache_file` (see
[Configuration](#configuration)). Delete it to recompute everything once. Changing the thresholds
does not require deleting it.

## Tests

```sh
docker build -f tests/Dockerfile -t climate-extremes-test . && docker run --rm climate-extremes-test
# or, with WeeWX installed:  sh tests/run.sh
```

The tests create a simulator station with fixed test data (heatwaves, a data gap, values exactly
at 22:00 and 06:00, a heatwave in progress) and compare the results with a brute-force reference
implementation, with the default and with custom settings. They also install the extension from a zip, render the example above and
uninstall it again.

## Issues and contributions

Please report problems and ideas at
[github.com/oki02/weewx-climate-extremes/issues](https://github.com/oki02/weewx-climate-extremes/issues).

Pull requests are welcome! For larger changes, please open an issue first so we can discuss the
approach. Please run the tests (`sh tests/run.sh` or the Docker command above) before submitting.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). © 2026 Patrick Okermüller
