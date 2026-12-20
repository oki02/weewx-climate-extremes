# Changelog

## 1.0.0 – 2026-12-20
- Erste eigenständige Version, ausgelagert aus weewx-okermueller-v2 (`weather_extremes.py`).
- `ClimateExtremes`: Hitzetage, Hitzewellen, laufende Hitzewelle, Tropennächte, wärmste Nacht.
- `LastRain`: eigene Neuumsetzung von `$last_rain` / `$time_since_last_rain`
  (Dauer bezogen auf den Report-Zeitpunkt, Tag mit Zeitumstellung korrekt).
- Installer für `weectl extension install`, Tests mit Simulator-Station, GitHub Actions.
