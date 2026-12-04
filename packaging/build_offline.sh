#!/usr/bin/env bash
# Builds the offline package of one system from the normal one in dist/ (build_installer.sh):
#   win    dist/Hertzon-<version>-windows-offline.zip       Hertzon-Setup-<version>.exe + offline\
#   linux  dist/Hertzon-<version>-linux-offline.tar.gz      the Linux package + offline/
#   macos  dist/Hertzon-<version>-macos-arm64-offline.tar.gz the macOS package + offline/
# offline/ holds Python 3.13, the wheels of uv.lock and SPARTA (packaging/offline_wheels.py), so the installation
# needs no internet. It installs to the same place as the normal package and updates an existing installation.
# Needs uv (the version of packaging/uv.txt, which decides the Python 3.13 release), curl, zip.
set -euo pipefail
cd "$(dirname "$0")/.."
P=${1:?usage: build_offline.sh win|linux|macos}
VER=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
UVVER=$(awk '$1 == "version" { print $2 }' packaging/uv.txt)
case "$(uv --version)" in
    "uv $UVVER"*) ;;
    *) echo "uv $UVVER (packaging/uv.txt) is needed, found $(uv --version)" >&2; exit 1 ;;
esac
STAGE=build/offline-$P
rm -rf "$STAGE" && mkdir -p "$STAGE" dist
t0=$(date +%s)

readme() {   # readme FILE INSTALL_STEP
    cat > "$1" <<EOS
Hertzon $VER offline package
$(printf '=%.0s' $(seq 1 $((25 + ${#VER}))))

For computers without internet access: Python 3.13, all Python packages and the optional solver SPARTA are
included in offline/, nothing is downloaded during the installation.

Copy this whole folder to the computer (USB stick, network drive), then:

$2

It installs to the same place as the normal installer and updates an existing installation of Hertzon; the
normal uninstaller removes it. In Hertzon, Help > Check for Updates needs internet: on a computer without it,
install a newer offline package the same way.

SPARTA (https://github.com/FennisRobert/SPARTA) is a separate program under the AGPL-3.0; it is only
installed when you choose it, and its source code is in offline/sparta/. offline/THIRD_PARTY_LICENSES.txt lists
the licence and the source of every package.
EOS
}

case "$P" in
    win)
        D="$STAGE/Hertzon-$VER-windows-offline"
        mkdir -p "$D"
        cp "dist/Hertzon-Setup-$VER.exe" "$D/"
        # setup.ps1 installs the extra "test" too (uv sync --extra test)
        uv run --no-project --with packaging python packaging/offline_wheels.py win "$D/offline" --extra test
        readme "$D/README.txt" "  Unpack the zip file, then run Hertzon-Setup-$VER.exe in the unpacked folder (keep the folder
  offline next to it). The setup finds the packages there."
        sed -i 's/$/\r/' "$D/README.txt"
        OUT="dist/Hertzon-$VER-windows-offline.zip"
        rm -f "$OUT"
        # wheels and Python are compressed already: stored, which takes seconds instead of minutes
        (cd "$STAGE" && zip -q -r -0 "$OLDPWD/$OUT" "$(basename "$D")")
        ;;
    linux|macos)
        if [ "$P" = linux ]; then IN="dist/Hertzon-$VER-linux.tar.gz"; OUT="dist/Hertzon-$VER-linux-offline.tar.gz"
        else IN="dist/Hertzon-$VER-macos-arm64.tar.gz"; OUT="dist/Hertzon-$VER-macos-arm64-offline.tar.gz"; fi
        tar -xzf "$IN" -C "$STAGE"
        D="$STAGE/Hertzon-$VER"
        uv run --no-project --with packaging python packaging/offline_wheels.py "$P" "$D/offline"
        if [ "$P" = linux ]; then
            readme "$D/README-OFFLINE.txt" "  tar -xzf $(basename "$OUT")
  ./Hertzon-$VER/install.sh

  The system libraries of the window (Qt, OpenGL) are not in this package: install.sh names the missing ones;
  install them from your distribution's packages (a local mirror or its installation media)."
        else
            readme "$D/README-OFFLINE.txt" "  tar -xzf $(basename "$OUT")   (or double-click it in Finder)
  ./Hertzon-$VER/install.sh"
        fi
        # gzip -1: the wheels are compressed already, a higher level only costs time
        tar -C "$STAGE" -cf - "Hertzon-$VER" | gzip -1 > "$OUT"
        ;;
    *) echo "unknown system $P: win, linux or macos" >&2; exit 1 ;;
esac
echo "$OUT: $(du -h "$OUT" | cut -f1), built in $(( $(date +%s) - t0 )) s"
