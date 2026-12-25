#!/usr/bin/env bash
# Hertzon for Linux: installs for the current user (no root needed) into ~/.local/share/hertzon, adds the
# command "hertzon", an entry in the application menu with the Hertzon icon, and opens .hzn projects with
# Hertzon. Run it again from a newer package to update; the Python environment is kept. Python 3.13 and the
# packages come from uv (uv/) and uv.lock.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
# the offline package (Hertzon-<version>-<system>-offline.tar.gz) brings Python 3.13, the packages of uv.lock and
# SPARTA in offline/ (packaging/offline_wheels.py): then nothing is downloaded
OFFLINE=""
if [ -f "$SRC/offline/requirements.txt" ]; then OFFLINE="$SRC/offline"; fi
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$DATA/hertzon"
BIN="$HOME/.local/bin"

echo "Installing Hertzon to $DEST"

# ---- uv ---------------------------------------------------------------------------------------------
# uv (shipped in uv/, version in packaging/uv.txt) installs its own Python 3.13 into .python and the exact package
# versions of uv.lock into .venv: nothing depends on the Python of the system. On another processor than x86_64
# a uv on PATH is used (https://docs.astral.sh/uv/getting-started/installation/).
UV=""
for c in "$SRC/uv/uv" "$(command -v uv 2>/dev/null || true)"; do
    if [ -n "$c" ] && [ -x "$c" ] && "$c" --version >/dev/null 2>&1; then UV="$c"; break; fi
done
if [ -z "$UV" ]; then
    echo "uv does not run on this computer ($(uname -m)). Install it, then run this script again:" >&2
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
    exit 1
fi

# ---- program files (an update replaces them; .venv stays) -------------------------------------------
mkdir -p "$DEST"
rm -rf "$DEST/hertzon" "$DEST/examples" "$DEST/docs" "$DEST/claude-plugin" "$DEST/.claude-plugin" "$DEST/uv"
# SPARTA's wheels of the offline package stay in the installation: Tools > Options > Install SPARTA uses them
if [ -n "$OFFLINE" ]; then rm -rf "$DEST/sparta-wheels"; cp -r "$OFFLINE/sparta" "$DEST/sparta-wheels"; fi
if [ "$UV" = "$SRC/uv/uv" ]; then cp -r "$SRC/uv" "$DEST/"; UV="$DEST/uv/uv"; fi
cp -r "$SRC/hertzon" "$SRC/examples" "$SRC/docs" "$SRC/pyproject.toml" "$SRC/uv.lock" "$SRC/README.md" "$SRC/LICENSE" "$SRC/uninstall.sh" "$SRC/syscheck.sh" "$DEST/"
# the Claude plugin, which Tools > AI Assistants (MCP) registers from this folder
for d in claude-plugin .claude-plugin; do
    if [ -d "$SRC/$d" ]; then cp -r "$SRC/$d" "$DEST/"; fi
done

# ---- Python environment -----------------------------------------------------------------------------
# only this installation's settings: not those of a uv the user has (uv.toml, UV_*) or an activated environment
for v in $(env | sed -n 's/^\(UV_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
unset VIRTUAL_ENV CONDA_PREFIX
export UV_NO_CONFIG=1 UV_PYTHON_PREFERENCE=only-managed UV_HTTP_TIMEOUT=120
export UV_PYTHON_INSTALL_DIR="$DEST/.python" UV_PROJECT_ENVIRONMENT="$DEST/.venv" UV_CACHE_DIR="$DEST/.uv-cache"
if [ -n "$OFFLINE" ]; then
    echo "Offline package: Python and all packages come from $OFFLINE, nothing is downloaded."
    # Python 3.13 from offline/python, which has the layout of uv's download mirror
    file_url() {   # file:// URL of a path, every byte outside [A-Za-z0-9/._~-] escaped
        local LC_ALL=C s=$1 out="" c i
        for ((i = 0; i < ${#s}; i++)); do
            c=${s:i:1}
            case "$c" in [A-Za-z0-9/._~-]) out+=$c ;; *) out+=$(printf '%%%02X' "'$c") ;; esac
        done
        echo "file://$out"
    }
    UV_PYTHON_INSTALL_MIRROR="$(file_url "$OFFLINE/python")" "$UV" python install 3.13
    OFFLINE_ARGS=(--offline --no-index --find-links "$OFFLINE/wheels")
else
    OFFLINE_ARGS=()
fi
# .venv of an installation up to 0.4.13 was made with the Python of the system: it is set up again once
SPARTA_KEEP=""
if [ -e "$DEST/.venv" ] && ! grep -qsF "home = $DEST/.python/" "$DEST/.venv/pyvenv.cfg"; then
    echo
    echo "This update sets up the Python environment of Hertzon once again, with its own Python 3.13 and fixed"
    echo "package versions (about 1 GB download, a few minutes). Later updates only download what changed and"
    echo "no longer depend on the Python of the system."
    echo
    if ls "$DEST"/.venv/lib/python3*/site-packages/sparta_solver-*.dist-info >/dev/null 2>&1; then SPARTA_KEEP=1; fi
    ASKED="$(cat "$DEST/.venv/hertzon_sparta_asked" 2>/dev/null || true)"
    rm -rf "$DEST/.venv"
fi
if [ ! -x "$DEST/.venv/bin/python" ]; then
    # --seed: pip in .venv too, for SPARTA (Tools > Options) and packages a user adds by hand
    "$UV" venv --clear --seed --python 3.13 ${OFFLINE_ARGS[@]+"${OFFLINE_ARGS[@]}"} "$DEST/.venv"
fi
if [ -n "${ASKED:-}" ]; then echo "$ASKED" > "$DEST/.venv/hertzon_sparta_asked"; fi
echo "Installing packages (EMerge, Qt, VTK; about 1 GB the first time) ..."
# exactly the versions of uv.lock, only what differs from .venv; --inexact keeps packages that are not in
# uv.lock (SPARTA, pip). A download that fails (GitHub answers with a server error for a while) is tried again.
# Offline: the same versions from offline/wheels (uv sync only takes the URLs of uv.lock, so uv pip installs the
# list offline_wheels.py made from uv.lock, then Hertzon itself like uv sync: editable, without dependencies).
ok=""
if [ -n "$OFFLINE" ]; then
    if "$UV" pip install --python "$DEST/.venv/bin/python" "${OFFLINE_ARGS[@]}" -r "$OFFLINE/requirements.txt" &&
        "$UV" pip install --python "$DEST/.venv/bin/python" "${OFFLINE_ARGS[@]}" --no-deps -e "$DEST"; then ok=1; fi
else
    for wait in 0 15 45 90; do
        sleep "$wait"
        if "$UV" sync --directory "$DEST" --frozen --inexact; then ok=1; break; fi
        echo "Package installation failed; trying again ..."
    done
fi
rm -rf "$DEST/.uv-cache" "$DEST/.pip-cache"
if [ -z "$ok" ]; then
    echo "Package installation failed (see messages above); run this script again later." >&2
    exit 1
fi
echo "Preparing the solver (once, a few minutes) ..."
(cd "$DEST" && "$DEST/.venv/bin/python" -m hertzon.solver.warmup) ||
    echo "The solver kernels will be compiled at the first simulation instead."

# ---- SPARTA (optional) ------------------------------------------------------------------------------
# SPARTA, the GPU/CPU sparse direct solver of EMerge's author, is AGPL-3.0 and so not part of Hertzon
# (GPL-2.0-or-later): it is installed only when the user says so. Asked once per Python environment (the
# answer is kept in .venv/hertzon_sparta_asked); later updates update it when it is installed and leave it
# out otherwise (Tools > Options > Install SPARTA adds it any time). HERTZON_SPARTA=1 or 0 answers without
# asking (scripts, CI); without a terminal it is left out and asked at the next run in a terminal.
SPARTA="${HERTZON_SPARTA:-}"
if [ -z "$SPARTA" ] && [ -n "$SPARTA_KEEP" ]; then SPARTA=1; fi   # installed before the new .venv
if [ -z "$SPARTA" ]; then
    if "$DEST/.venv/bin/python" -m hertzon.solver.sparta_setup version >/dev/null 2>&1; then
        SPARTA=update
    elif [ ! -e "$DEST/.venv/hertzon_sparta_asked" ] && [ -t 0 ]; then
        echo
        echo "SPARTA is an optional sparse direct solver that factorizes on the GPU (Vulkan) or the CPU."
        echo "It is a separate program under the AGPL-3.0 licence: https://github.com/FennisRobert/SPARTA"
        printf "Install SPARTA? [y/N] "
        read -r answer || answer=n
        case "$answer" in [Yy]*) SPARTA=1;; *) SPARTA=0;; esac
        echo "$SPARTA" > "$DEST/.venv/hertzon_sparta_asked"
    else
        SPARTA=0
    fi
fi
case "$SPARTA" in
    1|[Yy]*) SPARTA_CMD=install ;;
    update) SPARTA_CMD=update ;;
    *) SPARTA_CMD="" ;;
esac
if [ -n "$SPARTA_CMD" ]; then
    "$DEST/.venv/bin/python" -m hertzon.solver.sparta_setup "$SPARTA_CMD" ||
        echo "SPARTA could not be installed; install it later in Hertzon: Tools > Options > Install SPARTA."
fi

# ---- system libraries for the window (Qt) and the mesher (gmsh) -------------------------------------
# without them Qt stops with "no Qt platform plugin could be initialized" and nothing opens
chmod +x "$DEST/syscheck.sh"
if ! "$DEST/syscheck.sh"; then
    cmd="$("$DEST/syscheck.sh" --command)"
    if [ -n "$cmd" ] && [ -t 0 ]; then
        printf "Install them now (asks for the sudo password)? [Y/n] "
        read -r a || a=n
        case "$a" in [nN]*) ;; *) $cmd || true;; esac
        "$DEST/syscheck.sh" >/dev/null || echo "System libraries are still missing; Hertzon starts only once they are installed: $DEST/syscheck.sh"
    fi
fi

# ---- command, menu entry, icon, .hzn files ----------------------------------------------------------
mkdir -p "$BIN"
cat > "$BIN/hertzon" <<EOS
#!/bin/sh
# Started from the application menu there is no terminal: missing system libraries are shown in a message
# window instead of Qt stopping silently, and the output goes to hertzon.log.
cd "$DEST" || exit 1
if [ ! -t 2 ]; then
    cmd="\$("$DEST/syscheck.sh" --command 2>/dev/null)" || {
        msg="Hertzon cannot start: system libraries for its window (Qt) are missing.
Please install them in a terminal:

\$cmd

Then start Hertzon again."
        if command -v zenity >/dev/null 2>&1; then zenity --error --no-wrap --title=Hertzon --text="\$msg"
        elif command -v kdialog >/dev/null 2>&1; then kdialog --title Hertzon --error "\$msg"
        elif command -v notify-send >/dev/null 2>&1; then notify-send -u critical Hertzon "\$msg"
        elif command -v xmessage >/dev/null 2>&1; then xmessage -center "\$msg"
        fi
        exit 1
    }
    exec "$DEST/.venv/bin/python" -m hertzon "\$@" >"$DEST/hertzon.log" 2>&1
fi
exec "$DEST/.venv/bin/python" -m hertzon "\$@"
EOS
chmod +x "$BIN/hertzon"

mkdir -p "$DATA/icons/hicolor/256x256/apps" "$DATA/applications" "$DATA/mime/packages"
cp "$DEST/hertzon/gui/hertzon.png" "$DATA/icons/hicolor/256x256/apps/hertzon.png"
cat > "$DATA/applications/hertzon.desktop" <<EOS
[Desktop Entry]
Type=Application
Name=Hertzon
GenericName=Electromagnetic AI Design Suite
Comment=Electromagnetic AI Design Suite: circuits, planar MoM, 3D full-wave FEM, PCBs
Exec=$BIN/hertzon %f
Icon=hertzon
Terminal=false
Categories=Science;Engineering;Physics;
MimeType=application/x-hertzon-project;
StartupWMClass=Hertzon
EOS
cat > "$DATA/mime/packages/hertzon.xml" <<'EOS'
<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-hertzon-project">
    <comment>Hertzon project</comment>
    <glob pattern="*.hzn"/>
    <icon name="hertzon"/>
  </mime-type>
</mime-info>
EOS
command -v update-mime-database >/dev/null && update-mime-database "$DATA/mime" >/dev/null 2>&1 || true
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA/icons/hicolor" >/dev/null 2>&1 || true
command -v xdg-mime >/dev/null && xdg-mime default hertzon.desktop application/x-hertzon-project >/dev/null 2>&1 || true

echo
echo "Hertzon is installed. Find it in the application menu or start it with: hertzon"
case ":$PATH:" in *":$BIN:"*) ;; *) echo "($BIN is not in PATH; start it with $BIN/hertzon)";; esac
echo "Uninstall: $DEST/uninstall.sh"
