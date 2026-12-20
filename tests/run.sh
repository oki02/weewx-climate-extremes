#!/bin/sh
# Creates a weewx simulator station, fills it with fixed test data (seed.py), checks
# climate_extremes against the reference implementation, renders the README examples
# and tests the installer. Needs: pip install weewx
#   sh tests/run.sh      (in a venv with weewx, or in a container: see tests/Dockerfile)
set -e
ok() { echo "✓ $1"; }
fail() { echo "✗ $1"; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$(mktemp -d)}"
mkdir -p "$WORK"
export TZ=Europe/Vienna
CONF="$WORK/station/weewx.conf"
if [ ! -f "$CONF" ]; then
  echo "--- create station ($WORK/station) ---"
  weectl station create "$WORK/station" --no-prompt --driver=weewx.drivers.simulator \
    --location="Test" --altitude=170,meter --latitude=48.2082 --longitude=16.3738 --units=us --register=n >/dev/null
  # log to the console (no syslog in containers/CI)
  python -c "import configobj,sys; c=configobj.ConfigObj(sys.argv[1], encoding='utf-8'); c.setdefault('Logging', {}).setdefault('root', {})['handlers']=['console']; c.write()" "$CONF"
  echo "--- test data ---"
  python "$HERE/seed.py" "$CONF"
fi
echo "--- calculation ---"
python "$HERE/check_extremes.py" "$CONF"

echo "--- installer (zip like a GitHub release archive) ---"
ZIP="$WORK/climate-extremes.zip"
python - "$HERE/.." "$ZIP" <<'PY'
import os, sys, zipfile
src, out = os.path.abspath(sys.argv[1]), sys.argv[2]
with zipfile.ZipFile(out, "w") as z:
    for f in ("install.py", "bin/user/climate_extremes.py", "README.md", "CHANGELOG.md", "LICENSE"):
        z.write(os.path.join(src, f), "weewx-climate-extremes-1.1.0/" + f)
PY
weectl extension install "$ZIP" --config="$CONF" --yes >/dev/null 2>&1
test -f "$WORK/station/bin/user/climate_extremes.py" && ok "weectl extension install <zip>" || fail "weectl extension install <zip>"
weectl extension list --config="$CONF" 2>/dev/null | grep -q climate-extremes && ok "listed by weectl extension list" || fail "not listed by weectl extension list"

echo "--- README examples in a skin ---"
rm -rf "$WORK/station/skins/ClimateTest" "$WORK/out" && cp -R "$HERE/skin" "$WORK/station/skins/ClimateTest"
python -c "import configobj,sys; c=configobj.ConfigObj(sys.argv[1], encoding='utf-8'); c['StdReport']['ClimateTest']={'skin':'ClimateTest','HTML_ROOT':sys.argv[2],'enable':'true'}; [s.__setitem__('enable','false') for n,s in c['StdReport'].items() if isinstance(s,dict) and n not in ('Defaults','ClimateTest')]; c.write()" "$CONF" "$WORK/out"
weectl report run --config="$CONF" ClimateTest >/dev/null 2>&1
cat "$WORK/out/example.txt"
grep -q "^Heatwave: day 4, max so far 36,8 °C" "$WORK/out/example.txt" \
  && grep -q "^Longest heatwave: 08.07.2025 – 14.07.2025 (7 days)" "$WORK/out/example.txt" \
  && grep -q "^Last rain: 2026-07-14 17:55" "$WORK/out/example.txt" \
  && ok "template output as expected" || fail "unexpected template output"

echo "--- settings in skin.conf ---"
printf '[ClimateExtremes]\n    date_format = %%Y-%%m-%%d\n    decimal_separator = .\n    heatwave_min_days = 5\n' >> "$WORK/station/skins/ClimateTest/skin.conf"
weectl report run --config="$CONF" ClimateTest >/dev/null 2>&1
grep -q "^Longest heatwave: 2025-07-08 – 2025-07-14 (7 days)" "$WORK/out/example.txt" \
  && grep -q "^Warmest night: 2025-07-14, 23.3 °C" "$WORK/out/example.txt" \
  && grep -q "^Heatwaves per year: {'2025': 1, '2026': 0}" "$WORK/out/example.txt" \
  && ok "date_format, decimal_separator, heatwave_min_days from skin.conf" || { cat "$WORK/out/example.txt"; fail "settings from skin.conf"; }

echo "--- uninstall ---"
weectl extension uninstall climate-extremes --config="$CONF" --yes >/dev/null 2>&1
test ! -f "$WORK/station/bin/user/climate_extremes.py" && ok "weectl extension uninstall" || fail "weectl extension uninstall"
