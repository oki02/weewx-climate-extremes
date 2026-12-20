#!/bin/sh
# Test: legt eine weewx-Simulator-Station an, füllt sie mit festen Testdaten (seed.py)
# und prüft climate_extremes gegen die Referenzlogik. Braucht: pip install weewx
#   sh tests/run.sh            (lokal in einem venv oder im Container, siehe tests/Dockerfile)
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$(mktemp -d)}"
mkdir -p "$WORK"
export TZ=Europe/Vienna
if [ ! -f "$WORK/station/weewx.conf" ]; then
  echo "--- Station anlegen ($WORK/station) ---"
  weectl station create "$WORK/station" --no-prompt --driver=weewx.drivers.simulator \
    --location="Test" --altitude=189,meter --latitude=48.3856 --longitude=16.2106 --units=us --register=n >/dev/null
  # Logging auf die Konsole (im Container/CI gibt es kein syslog)
  python -c "import configobj,sys; c=configobj.ConfigObj(sys.argv[1], encoding='utf-8'); c.setdefault('Logging', {}).setdefault('root', {})['handlers']=['console']; c.write()" "$WORK/station/weewx.conf"
  echo "--- Testdaten ---"
  python "$HERE/seed.py" "$WORK/station/weewx.conf"
fi
echo "--- Prüfung ---"
python "$HERE/check_extremes.py" "$WORK/station/weewx.conf"
echo "--- Installer ---"
weectl extension install "$HERE/.." --config="$WORK/station/weewx.conf" --yes >/dev/null
test -f "$WORK/station/bin/user/climate_extremes.py" && echo "✓ weectl extension install"
weectl extension list --config="$WORK/station/weewx.conf" | grep -q climate-extremes && echo "✓ in weectl extension list"
