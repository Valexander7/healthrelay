#!/bin/bash
# Build a local, ad hoc signed .app. It contains the local interpreter path.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$#" -ne 1 ]; then
    printf 'Usage: bash macos/build.sh /path/to/HealthRelay.app\n' >&2
    exit 2
fi
app=$1
case "$app" in
    */HealthRelay.app) ;;
    *) printf 'Choose a new path ending in /HealthRelay.app.\n' >&2; exit 2 ;;
esac
if [ -e "$app" ] || [ -L "$app" ]; then
    printf 'Output already exists. Quit the old app and move it aside first.\n' >&2
    exit 1
fi
python=$(.venv/bin/python -I -S -c 'import sys,pathlib; assert sys.version_info >= (3,11); print(pathlib.Path(sys.executable).resolve())')
/usr/bin/plutil -lint macos/Info.plist
mkdir -p "$(dirname "$app")"
mkdir "$app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res/healthrelay"
cp macos/Info.plist "$app/Contents/"
cp macos/check.py "$res/"
cp healthrelay/{__init__,signing,locations}.py "$res/healthrelay/"
printf '%s' "$python" > "$res/python-path"
/usr/bin/xcrun swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos13.0" \
    macos/Status.swift macos/MenuApp.swift -o "$app/Contents/MacOS/HealthRelay"
/usr/bin/codesign --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict "$app"
printf 'Built %s\n' "$app"
