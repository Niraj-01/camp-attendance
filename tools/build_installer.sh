#!/bin/sh
# Build dist/CampAttendance-Setup.exe on macOS: an offline Windows installer. Needs: brew install makensis
set -e
cd "$(dirname "$0")/.."
PY=.venv/bin/python
PYTHON_VERSION=3.14.3
MODELS="$HOME/.insightface/models/buffalo_l"
STAGE=build/stage
CACHE=build/cache

# Publisher details live in installer/publisher.nsh; refuse to build until they are filled in.
if grep -q "\"CHANGE_ME" installer/publisher.nsh; then
    echo "Fill in your details in installer/publisher.nsh first (every CHANGE_ME)." >&2
    exit 1
fi
pub() { sed -n "s/^!define $1 *\"\([^\"]*\)\".*/\1/p" installer/publisher.nsh; }

mkdir -p "$CACHE" dist
rm -rf "$STAGE"
mkdir -p "$STAGE/python" "$STAGE/app/tools" "$STAGE/models/models/buffalo_l"

EMBED="$CACHE/python-$PYTHON_VERSION-embed-amd64.zip"
[ -f "$EMBED" ] || curl -fsSL -o "$EMBED" "https://www.python.org/ftp/python/$PYTHON_VERSION/python-$PYTHON_VERSION-embed-amd64.zip"
[ -f "$CACHE/vc_redist.x64.exe" ] || curl -fsSL -o "$CACHE/vc_redist.x64.exe" "https://aka.ms/vs/17/release/vc_redist.x64.exe"

unzip -q "$EMBED" -d "$STAGE/python"
printf 'python314.zip\r\n.\r\n..\\packages\r\n..\\app\r\nimport site\r\n' > "$STAGE/python/python314._pth"

# colorama and tzdata are Windows-only dependencies, so they aren't in a list frozen on macOS.
"$PY" -m pip install -q --target "$STAGE/packages" --no-deps --platform win_amd64 \
    --python-version 3.14 --implementation cp --only-binary=:all: -r requirements.txt colorama tzdata
"$PY" tools/check_windows_packages.py "$STAGE/packages"

cp -R backend tests README.md "$STAGE/app/"
cp tools/check_laptop.py "$STAGE/app/tools/"
# The manual ships with the app, with the publisher's contact details filled in.
sed -e "s|{{PUBLISHER}}|$(pub PUBLISHER)|g" -e "s|{{PUBLISHER_EMAIL}}|$(pub PUBLISHER_EMAIL)|g" \
    -e "s|{{PUBLISHER_PHONE}}|$(pub PUBLISHER_PHONE)|g" -e "s|{{APP_VERSION}}|$(pub APP_VERSION)|g" \
    docs/User-Manual.html > "$STAGE/User Manual.html"
find "$STAGE/app" -name __pycache__ -type d -prune -exec rm -rf {} +

# The app only uses detection and recognition, and insightface would load every model in the folder.
cp "$MODELS/det_10g.onnx" "$MODELS/w600k_r50.onnx" "$STAGE/models/models/buffalo_l/"

cat > "$STAGE/run.tmp" <<'BAT'
@echo off
title Camp Attendance - keep this window open while using the app
cd /d "%~dp0app"
set "CAMP_DATA=%~dp0data"
set "CAMP_MODELS=%~dp0models"
"%~dp0python\python.exe" -m backend.launch
pause
BAT
sed 's/$/\r/' "$STAGE/run.tmp" > "$STAGE/Camp Attendance.bat"
cat > "$STAGE/run.tmp" <<'BAT'
@echo off
title Checking this laptop
cd /d "%~dp0app"
set "CAMP_MODELS=%~dp0models"
"%~dp0python\python.exe" tools\check_laptop.py
pause
BAT
sed 's/$/\r/' "$STAGE/run.tmp" > "$STAGE/Check Laptop.bat"
rm "$STAGE/run.tmp"

"$PY" tools/make_icon.py backend/static/assets/ncc-logo.png build/camp.ico
makensis -V2 installer/camp.nsi
ls -lh dist/CampAttendance-Setup.exe
