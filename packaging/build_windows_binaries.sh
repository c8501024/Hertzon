#!/usr/bin/env bash
# Compiles Hertzon's own Windows binaries from source with mingw-w64 (apt install mingw-w64):
#   DEST/Hertzon.exe                     packaging/launcher.c, launcher.rc (with the version of pyproject.toml)
#   DEST/hertzon/mesher/_bin/hzmesh.dll  hertzon/mesher/src
# build_installer.sh puts them into the Windows package in place of the files in the repository, so the
# installer holds only binaries built from the sources of that commit. The build is reproducible: the time stamp
# is that of the commit, so the same commit and compiler (the workflows pin the runner) give the same bytes.
set -euo pipefail
cd "$(dirname "$0")/.."
DEST=$(mkdir -p "${1:?usage: build_windows_binaries.sh DEST}" && cd "$1" && pwd)
VER=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
CC=x86_64-w64-mingw32-gcc
command -v "$CC" >/dev/null || { echo "$CC is needed: apt install mingw-w64" >&2; exit 1; }
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct)}
export SOURCE_DATE_EPOCH

B=build/windows-binaries
rm -rf "$B" && mkdir -p "$B/launcher" "$B/mesher/_bin"
cp packaging/launcher.c packaging/launcher.rc packaging/hertzon.ico "$B/launcher/"
printf '#define VER_NUMBERS %s,0\n#define VER_STRING "%s"\n' "${VER//./,}" "$VER" > "$B/launcher/version.h"
(
    cd "$B/launcher"
    x86_64-w64-mingw32-windres launcher.rc -O coff -o launcher.res
    "$CC" -O2 -municode -mwindows -s launcher.c launcher.res -o Hertzon.exe
)
# in a copy: hertzon/mesher/src/build.sh writes into ../_bin
cp -r hertzon/mesher/src "$B/mesher/src"
rm -rf "$B/mesher/src/build"
sh "$B/mesher/src/build.sh"

mkdir -p "$DEST/hertzon/mesher/_bin"
cp "$B/launcher/Hertzon.exe" "$DEST/Hertzon.exe"
cp "$B/mesher/_bin/hzmesh.dll" "$DEST/hertzon/mesher/_bin/hzmesh.dll"
(cd "$DEST" && sha256sum Hertzon.exe hertzon/mesher/_bin/hzmesh.dll)
