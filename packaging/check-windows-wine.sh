#!/bin/sh
# Smoke-check a Windows installer under Wine, in a fresh prefix: silent install, `cut --dry-run`, Qt startup with
# the right version and the updater's install check, then a silent uninstall. Wine is not Windows: this catches a
# broken payload before the real-Windows check that decides a release (docs/windows-packaging.md).
#
#   packaging/check-windows-wine.sh out/packages/Cutline-<version>-Windows-x86_64-Setup.exe
set -eu

setup=$(readlink -f "${1:?usage: $0 Cutline-<version>-Windows-x86_64-Setup.exe}")
expected=$(basename "$setup" | sed -n 's/^Cutline-\([0-9][0-9.]*\)-Windows-x86_64-Setup\.exe$/\1/p')
[ -n "$expected" ] || { echo "not a Cutline Windows Setup file name: $setup" >&2; exit 2; }
if [ -z "${DISPLAY:-}" ] && [ -z "${CUTLINE_WINE_XVFB:-}" ]; then
    CUTLINE_WINE_XVFB=1 exec xvfb-run -a "$0" "$@"
fi

# Always this prefix: the script deletes it first, so it must never be a path someone passes in.
export WINEPREFIX="$HOME/.cache/cutline-wine-check" WINEDEBUG=-all
export WINEDLLOVERRIDES="mscoree,mshtml="          # no Mono or Gecko prompts in a fresh prefix
rm -rf "${WINEPREFIX:?}"
wineboot -i >/dev/null 2>&1
local_app_data=$(wine cmd /c 'echo %LOCALAPPDATA%' 2>/dev/null | tr -d '\r')
folder="$local_app_data\\Programs\\Cutline"
unix_folder=$(winepath -u "$folder")

echo "install $(basename "$setup")"
wine "$setup" /S
[ -f "$unix_folder/app/python.exe" ] || { echo "FAIL: no app/python.exe in $unix_folder" >&2; exit 1; }

echo "cut --dry-run"
wine "$folder\\app\\python.exe" "$folder\\app\\launcher.py" cut --dry-run

echo "version and update install check"
wine "$folder\\app\\python.exe" -c "
import sys; sys.path.insert(0, r'$folder\\app')
from cutline import __version__, windows_update
assert __version__ == '$expected', __version__
assert windows_update.installed()
print('version', __version__, 'and the updater sees its installation')"

# Qt 6 (PySide6 6.12) links Windows' own ICU, icuuc.dll in System32 since Windows 10 1903. Wine has none, so there
# Qt cannot load at all ("icuuc.dll ... not found", 2026-12-04, Wine 10.0): say so rather than fail the payload.
qt="checked"
if [ -e "$WINEPREFIX/drive_c/windows/system32/icuuc.dll" ]; then
echo "Qt startup"
wine "$folder\\app\\python.exe" -c "
import sys; sys.path.insert(0, r'$folder\\app')
from PySide6.QtWidgets import QApplication
from cutline import qt_gui
app = QApplication([])
window = qt_gui.Window(); window.show(); app.processEvents()
print('Qt window opened')"
else
    qt="NOT checked: Wine has no icuuc.dll (Windows' ICU), which Qt 6 needs -- check it on Windows"
    echo "Qt startup: $qt"
fi

echo "uninstall"
wine "$folder\\Uninstall.exe" /S
# NSIS's uninstaller copies itself to a temp file and returns at once; wait for it to finish.
i=0
while [ -e "$unix_folder/app" ] && [ $i -lt 60 ]; do sleep 1; i=$((i + 1)); done
[ ! -e "$unix_folder/app" ] || { echo "FAIL: uninstall left $unix_folder/app" >&2; exit 1; }
echo "OK: Cutline $expected installs, dry-runs a cut and uninstalls under Wine; Qt window $qt"
