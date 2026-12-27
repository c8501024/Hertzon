#!/usr/bin/env bash
# Compiles Hertzon's own Windows binaries from source with mingw-w64 (apt install mingw-w64):
#   DEST/Hertzon.exe                     packaging/launcher.c, launcher.rc
#   DEST/hertzon/mesher/_bin/hzmesh.dll  hertzon/mesher/src
# build_installer.sh puts them into the Windows package in place of the files in the repository, so the
# installer holds only binaries built from the sources of that commit. The build is reproducible: the same sources
# and compiler (the workflows pin the runner) give the same bytes. The time stamp of hzmesh.dll is that of the
# commit. Hertzon.exe has a fixed one and no Hertzon version, so it stays the same file in every release: as long
# as it is not signed, virus scanners judge it by its hash, and a file cleared once stays cleared. It is
# byte for byte the file of all releases since 0.1.0. The Hertzon.exe in the repository is that same file; after a change to launcher.c or launcher.rc, copy the new one there.
set -euo pipefail
cd "$(dirname "$0")/.."
DEST=$(mkdir -p "${1:?usage: build_windows_binaries.sh DEST}" && cd "$1" && pwd)
CC=x86_64-w64-mingw32-gcc
command -v "$CC" >/dev/null || { echo "$CC is needed: apt install mingw-w64" >&2; exit 1; }
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct)}
export SOURCE_DATE_EPOCH

B=build/windows-binaries
rm -rf "$B" && mkdir -p "$B/launcher" "$B/mesher/_bin"
cp packaging/launcher.c packaging/launcher.rc packaging/hertzon.ico "$B/launcher/"
(
    cd "$B/launcher"
    export SOURCE_DATE_EPOCH=1792525028   # 2026-10-20, fixed: the first Hertzon.exe
    x86_64-w64-mingw32-windres launcher.rc -O coff -o launcher.res
    "$CC" -O2 -municode -mwindows -s launcher.c launcher.res -o Hertzon.exe
)
if ! cmp -s "$B/launcher/Hertzon.exe" Hertzon.exe; then
    echo "::warning::the compiled Hertzon.exe differs from the one in the repository (changed source or compiler): virus scanners see a new file"
fi
# in a copy: hertzon/mesher/src/build.sh writes into ../_bin
cp -r hertzon/mesher/src "$B/mesher/src"
rm -rf "$B/mesher/src/build"
sh "$B/mesher/src/build.sh"

mkdir -p "$DEST/hertzon/mesher/_bin"
cp "$B/launcher/Hertzon.exe" "$DEST/Hertzon.exe"
cp "$B/mesher/_bin/hzmesh.dll" "$DEST/hertzon/mesher/_bin/hzmesh.dll"
(cd "$DEST" && sha256sum Hertzon.exe hertzon/mesher/_bin/hzmesh.dll)
