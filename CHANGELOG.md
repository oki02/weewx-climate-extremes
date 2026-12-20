# Changelog

## 1.1.0 – 2026-12-20
- Thresholds and night window can be set in `skin.conf`, section `[ClimateExtremes]`:
  `hot_day`, `tropical_night` (°C, or with a unit such as `86, degree_F`), `heatwave_min_days`,
  `night_start`, `night_end`.
- Output format of the formatted tags: `date_format`, `decimal_separator`.
- Defaults unchanged, so existing skins get the same results.

## 1.0.0 – 2026-12-20
- First release.
- `ClimateExtremes`: hot days, heatwaves, current heatwave, tropical nights, warmest night,
  with an on-disk cache for completed days.
- `LastRain`: `$last_rain` and `$time_since_last_rain`.
- Installer for `weectl extension install`; tests with a simulator station (GitHub Actions,
  Python 3.11 and 3.13).
