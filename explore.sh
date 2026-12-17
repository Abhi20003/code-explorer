#!/usr/bin/env bash
# Build the code explorer for a repository. This script only prepares Python; scripts/explore.py does the work.
# No Python version is required: a suitable one is used if found, otherwise a private copy is downloaded into $DATA.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DATA=${CODE_EXPLORER_HOME:-${HOME:?set HOME or CODE_EXPLORER_HOME}/.code-explorer}
VENV="$DATA/venv"

PRIVATE_PYTHON=3.13
UV_VERSION=0.13.17   # when changing this, update the checksums in uv_build from the release's .sha256 files
HOSTS="github.com, release-assets.githubusercontent.com, releases.astral.sh, pypi.org and files.pythonhosted.org"

WHY=""   # why setup failed: write, tools, platform, download, checksum, uv, pip, wheels
NEW=""   # a venv or download folder being built, removed if the run stops
say() { echo "$@" >&2; }
LOCK=""  # set while this run holds the setup lock
cleanup() { if [ -n "$NEW" ]; then rm -rf "$NEW" "$NEW.log"; fi; NEW=""; }
unlock() { if [ -n "$LOCK" ]; then rm -rf "$LOCK"; fi; LOCK=""; }
trap 'cleanup; unlock; say "stopped"; exit 130' INT
trap 'cleanup; unlock; exit 143' TERM

same_file() { [ -f "$1" ] && [ -f "$2" ] && [ "$(<"$1")" = "$(<"$2")" ]; }
healthy() { "$1/bin/python" -I -c "import tree_sitter" >/dev/null 2>&1 && same_file "$HERE/requirements.txt" "$1/requirements.txt"; }

# tree-sitter needs 3.11. Some Linux distributions ship Python without the parts that create a venv.
suitable() { "$1" -I -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 11))' >/dev/null 2>&1; }

# Prints the first suitable Python: python3 as the user has it, then python3.NN from newest to oldest.
find_python() {
  local dirs dir p apple_stub=""
  # Without Apple's developer tools, /usr/bin/python3 is a stub that opens an install window.
  if [ "$(uname -s)" = Darwin ] && ! xcode-select -p >/dev/null 2>&1; then apple_stub=1; fi
  IFS=: read -r -a dirs <<<"$PATH:/opt/homebrew/bin:/usr/local/bin:${HOME:-/nonexistent}/.local/bin"
  {
    for dir in "${dirs[@]}"; do [[ $dir == /* ]] && echo "$dir/python3"; done
    for dir in "${dirs[@]}"; do
      [[ $dir == /* ]] || continue
      for p in "$dir"/python3.[1-9][0-9]; do echo "${p##*.} $p"; done
    done | sort -s -k1,1nr | cut -d' ' -f2-
  } | while IFS= read -r p; do
    [ -x "$p" ] || continue
    if [ -n "$apple_stub" ] && [ "$p" -ef /usr/bin/python3 ]; then continue; fi
    if suitable "$p" </dev/null; then echo "$p"; break; fi
  done
}

# Prints "<build> <sha256>" of uv for this machine.
uv_build() {
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) echo aarch64-apple-darwin 12d7e5283a4107716389940d8b7b9eff3e5e8152edf3cf51b26d3a7b6736b4ab ;;
    Darwin-x86_64) echo x86_64-apple-darwin eb37547e938896bcaa35fb0d7e52b41cb5f62cf4e41f5ea5cc676216e8ef25ff ;;
    Linux-x86_64) echo x86_64-unknown-linux-musl fc144c577172cbfa374cba6d7c5495007e9d176cc8eea57b028797e8cce817d5 ;;
    Linux-aarch64 | Linux-arm64) echo aarch64-unknown-linux-musl 3dbbf7b37a9d0af4522ac710a56b76217ee99679f4aded4b1ceb6f72ee37d825 ;;
    *) return 1 ;;
  esac
}

sha256() { if command -v sha256sum >/dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d' ' -f1; }

private_python() {
  local p
  for p in "$DATA"/python/cpython-"$PRIVATE_PYTHON"*/bin/python"$PRIVATE_PYTHON"; do
    if suitable "$p"; then echo "$p"; return; fi
  done
  return 1
}

# Downloads a Python only this tool uses, with uv (https://docs.astral.sh/uv), which is removed afterwards.
download_python() {
  local build want tool
  build=$(uv_build) || { WHY=platform; return 1; }
  want=${build#* } build=${build%% *}
  for tool in curl tar gzip; do command -v $tool >/dev/null || { WHY=tools; return 1; }; done
  command -v sha256sum >/dev/null || command -v shasum >/dev/null || { WHY=tools; return 1; }
  say "== downloading a private copy of Python $PRIVATE_PYTHON into $DATA/python (your own Python is not changed)"
  NEW=$(mktemp -d "$DATA/setup.XXXXXX") || { NEW=""; WHY=write; return 1; }
  if ! curl -fsSL --retry 2 --connect-timeout 20 --speed-limit 1000 --speed-time 30 --proto =https -o "$NEW/uv.tar.gz" \
    "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$build.tar.gz"; then
    WHY=download
  elif [ "$(sha256 "$NEW/uv.tar.gz")" != "$want" ]; then
    WHY=checksum
  elif ! tar -xzf "$NEW/uv.tar.gz" -C "$NEW"; then
    WHY=download
  # Trust the system's certificates too, so networks that inspect HTTPS with their own certificate work.
  elif ! UV_NO_CONFIG=1 UV_OFFLINE=false UV_PYTHON_DOWNLOADS=manual UV_CACHE_DIR="$NEW/cache" UV_PYTHON_INSTALL_DIR="$DATA/python" \
    "$NEW/uv-$build/uv" python install --quiet --no-bin --system-certs "$PRIVATE_PYTHON" >&2; then
    WHY=uv
  fi
  cleanup
  [ -z "$WHY" ]
}

# Builds a new venv beside the current one and swaps it in, so a failed or simultaneous run never breaks a working one.
build_venv() {
  NEW="$VENV.new.$$"
  rm -rf "$NEW"
  "$1" -I -m venv "$NEW" >&2 || { WHY=wheels; return 1; }
  # --only-binary: on a Python too new for ready-made packages, fail fast and use the private copy instead of compiling.
  if ! PIP_USER=0 "$NEW/bin/python" -I -m pip install -q --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    --require-hashes -r "$HERE/requirements.txt" 2>"$NEW.log"; then
    cat "$NEW.log" >&2
    if grep -q -e "No matching distribution" -e "Could not find a version" "$NEW.log"; then WHY=wheels; else WHY=pip; fi
    return 1
  fi
  cp "$HERE/requirements.txt" "$NEW/requirements.txt"
  healthy "$NEW" || { WHY=pip; return 1; }
  if ! healthy "$VENV"; then
    rm -rf "$VENV.old.$$"
    if [ -e "$VENV" ]; then mv "$VENV" "$VENV.old.$$"; fi
    mv "$NEW" "$VENV"
    rm -rf "$VENV.old.$$"
  fi
}

make_venv() {
  say "== first run: installing tree-sitter into $VENV (using $1)"
  local ok=0
  build_venv "$1" || ok=1
  cleanup
  return $ok
}

# One run at a time sets up Python; others wait for it and then use its result. A lock left by a killed run is taken over.
lock() {
  local waited=0 pid
  until mkdir "$DATA/lock" 2>/dev/null; do
    pid=$(cat "$DATA/lock/pid" 2>/dev/null || true)
    if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then rm -rf "$DATA/lock"; continue; fi
    if [ $waited = 0 ]; then say "== waiting for another run that is setting up Python"; fi
    if [ $waited -ge 900 ]; then WHY=busy; return 1; fi
    sleep 1
    waited=$((waited + 1))
  done
  LOCK="$DATA/lock"
  echo $$ >"$LOCK/pid"
}

prepare() {
  local ok=0
  mkdir -p "$DATA" 2>/dev/null && [ -w "$DATA" ] || { WHY=write; return 1; }
  lock || return 1
  healthy "$VENV" || setup || ok=1
  unlock
  return $ok
}

setup() {
  local found
  # Leftovers of runs that were killed outright; no other setup is running now.
  rm -rf "$DATA"/setup.* "$VENV".new.* "$VENV".old.*
  found=$(find_python)
  if [ -n "$found" ]; then
    make_venv "$found" && return
    [ "$WHY" = wheels ] || return 1
    say "== $found has no ready-made parser packages for this system"
  else
    say "== no Python 3.11 or newer found"
  fi
  WHY=""
  found=$(private_python) || { download_python && found=$(private_python); } || return 1
  make_venv "$found"
}

explain() {
  case "$WHY" in
    busy) say "Another run has been setting up Python for 15 minutes. If none is running, delete $DATA/lock and try again." ;;
    write) say "Cannot write to $DATA. If Claude Code's sandbox is on, allow writing there, or set CODE_EXPLORER_HOME to a folder you can write to." ;;
    tools) say "Downloading Python needs curl, tar, gzip and sha256sum or shasum. Install the missing one (on Debian/Ubuntu: sudo apt install curl)," \
      "or install Python 3.11 or newer yourself (on Debian/Ubuntu also python3-venv)." ;;
    platform) say "There is no Python download for $(uname -s) $(uname -m). Install Python 3.11 or newer yourself and run this again." ;;
    checksum) say "The downloaded file did not match its expected checksum, so it was not run. Try again; if it repeats, something on" \
      "your network is changing downloads." ;;
    pip) say "Installing the parser packages failed (see above). This needs pypi.org and files.pythonhosted.org." ;;
    wheels) say "The parser has no ready-made packages for this system (for example Alpine Linux on ARM)." ;;
    *) say "Downloading Python failed (see above). The first run needs access to $HOSTS." \
      "If downloads are blocked here, install Python 3.11 or newer yourself (on macOS: brew install python) and run this again." ;;
  esac
}

# A checkout's own .venv if present, otherwise one created on first run.
PY="$HERE/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$VENV/bin/python"
  if ! healthy "$VENV"; then
    prepare || { say "Could not set up Python."; explain; exit 1; }
  fi
fi

exec "$PY" -I "$HERE/scripts/explore.py" "$@"
