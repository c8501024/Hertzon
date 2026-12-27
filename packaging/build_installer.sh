#!/usr/bin/env bash
# Builds the Windows installer (dist/Hertzon-Setup-<version>.exe, needs NSIS and mingw-w64: apt install nsis mingw-w64),
# the Linux package (dist/Hertzon-<version>-linux.tar.gz) and the macOS package for Apple Silicon
# (dist/Hertzon-<version>-macos-arm64.tar.gz). WINDOWS=0 leaves out the Windows installer.
set -euo pipefail
cd "$(dirname "$0")/.."
VER=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
STAGE=build/installer
rm -rf "$STAGE" && mkdir -p "$STAGE/win" "$STAGE/linux/Hertzon-$VER" "$STAGE/macos/Hertzon-$VER" dist

# uv (packaging/uv.txt) for each platform, checked against its SHA-256: the setup scripts install Python 3.13
# and the packages of uv.lock with it
UVVER=$(awk '$1 == "version" { print $2 }' packaging/uv.txt)
UVDL=build/uv-$UVVER
mkdir -p "$UVDL"
uv_binary() {   # uv_binary ARCHIVE DEST_DIR: the uv executable of that release file into DEST_DIR/uv/
    local f=$1 dest=$2/uv sum
    sum=$(awk -v f="$f" '$1 == f { print $2 }' packaging/uv.txt)
    [ -n "$sum" ] || { echo "packaging/uv.txt has no SHA-256 for $f" >&2; exit 1; }
    if [ ! -f "$UVDL/$f" ] || ! echo "$sum  $UVDL/$f" | sha256sum -c --quiet - 2>/dev/null; then
        curl -fsSL --retry 5 -o "$UVDL/$f" "https://github.com/astral-sh/uv/releases/download/$UVVER/$f"
    fi
    echo "$sum  $UVDL/$f" | sha256sum -c --quiet - || { echo "SHA-256 of $f does not match packaging/uv.txt" >&2; exit 1; }
    mkdir -p "$dest"
    case "$f" in
        *.zip) unzip -q -o -j "$UVDL/$f" uv.exe -d "$dest" ;;
        *.tar.gz) tar -xzf "$UVDL/$f" -C "$dest" --strip-components=1 --wildcards '*/uv' ;;
    esac
}

# program files: tracked files only (no caches, results or the local .venv)
stage() {   # stage DEST FILES...
    local dest=$1; shift
    git ls-files -z -- "$@" | xargs -0 cp --parents -t "$dest"
}
if [ "${WINDOWS:-1}" != 0 ]; then
    stage "$STAGE/win" hertzon claude-plugin .claude-plugin examples docs/FEATURE_MATRIX.md docs/THIRD_PARTY.md setup.ps1 run.ps1 pyproject.toml uv.lock README.md LICENSE
    # Hertzon.exe and hzmesh.dll compiled here from their sources, not the files in the repository
    rm "$STAGE/win/hertzon/mesher/_bin/hzmesh.dll"
    bash packaging/build_windows_binaries.sh "$STAGE/win"
    uv_binary uv-x86_64-pc-windows-msvc.zip "$STAGE/win"
    rm -f "$STAGE/win/hertzon/mesher/_bin/libhzmesh.so"
    makensis -V2 -DVERSION="$VER" -DSTAGE="$PWD/$STAGE/win" -DOUT="$PWD/dist/Hertzon-Setup-$VER.exe" packaging/installer.nsi
fi

L="$STAGE/linux/Hertzon-$VER"
stage "$L" hertzon claude-plugin .claude-plugin examples docs/FEATURE_MATRIX.md docs/THIRD_PARTY.md pyproject.toml uv.lock README.md LICENSE
uv_binary uv-x86_64-unknown-linux-gnu.tar.gz "$L"
rm -f "$L/hertzon/mesher/_bin/hzmesh.dll"
cp packaging/linux/install.sh packaging/linux/uninstall.sh packaging/linux/syscheck.sh "$L/"
chmod +x "$L/install.sh" "$L/uninstall.sh" "$L/syscheck.sh"
tar -C "$STAGE/linux" -czf "dist/Hertzon-$VER-linux.tar.gz" "Hertzon-$VER"

M="$STAGE/macos/Hertzon-$VER"
stage "$M" hertzon claude-plugin .claude-plugin examples docs/FEATURE_MATRIX.md docs/THIRD_PARTY.md pyproject.toml uv.lock README.md LICENSE
uv_binary uv-aarch64-apple-darwin.tar.gz "$M"
rm -f "$M/hertzon/mesher/_bin/hzmesh.dll" "$M/hertzon/mesher/_bin/libhzmesh.so"
cp packaging/macos/install.sh packaging/macos/uninstall.sh "$M/"
chmod +x "$M/install.sh" "$M/uninstall.sh"
tar -C "$STAGE/macos" -czf "dist/Hertzon-$VER-macos-arm64.tar.gz" "Hertzon-$VER"
ls -la dist
