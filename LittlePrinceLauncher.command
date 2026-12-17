#!/bin/bash
# ===========================================================================
#  Little Prince Launcher (macOS)
#
#  Double-click to open the launcher. If "Little Prince Launcher.app" is in
#  this folder, opens the native window; otherwise runs launcher_web.py and
#  opens the launcher UI in your browser. No administrator rights needed.
# ===========================================================================
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE" || exit 1

if [ -d "$HERE/Little Prince Launcher.app" ] && [ "${1:-}" != "--browser" ]; then
    xattr -dr com.apple.quarantine "$HERE/Little Prince Launcher.app" 2>/dev/null || true
    open "$HERE/Little Prince Launcher.app" --args "$@"
    exit 0
fi

APP_DIR="$HERE"
if [ -f "$HERE/app/launcher_web.py" ]; then
    APP_DIR="$HERE/app"
fi

PY=""
for candidate in \
    "$APP_DIR/runtime/python/bin/python3" \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/bin/python3 \
    /usr/bin/python3 \
    python3
do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)" >/dev/null 2>&1; then
            PY="$candidate"
            break
        fi
    fi
done

if [ -z "$PY" ]; then
    osascript -e 'display alert "Python 3 not found" message "Install Python 3 from python.org or Homebrew (`brew install python`), then open Little Prince Launcher again."' >/dev/null 2>&1 || true
    exit 1
fi

cd "$APP_DIR" || exit 1
echo "Starting Little Prince Launcher (macOS) with $PY ..."
echo "Keep this window open while playing; press Ctrl+C to stop the local servers."
exec "$PY" "$APP_DIR/launcher_web.py" --open "$@"
