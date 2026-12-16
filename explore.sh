#!/usr/bin/env bash
# Build the code explorer for a repository. This script only prepares Python; scripts/explore.py does the work.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DATA=${CODE_EXPLORER_HOME:-$HOME/.code-explorer}

# A checkout's own .venv if present, otherwise one created on first run.
PY="$HERE/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$DATA/venv/bin/python"
  if ! "$PY" -c "import tree_sitter" 2>/dev/null || ! cmp -s "$HERE/requirements.txt" "$DATA/venv/requirements.txt"; then
    command -v python3 >/dev/null || { echo "python3 (3.10 or newer) is required" >&2; exit 1; }
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "python3 3.10 or newer is required" >&2; exit 1; }
    echo "== first run: installing tree-sitter into $DATA/venv"
    mkdir -p "$DATA"
    python3 -m venv "$DATA/venv"
    "$DATA/venv/bin/pip" install -q --disable-pip-version-check -r "$HERE/requirements.txt"
    cp "$HERE/requirements.txt" "$DATA/venv/requirements.txt"
  fi
fi

exec "$PY" -I "$HERE/scripts/explore.py" "$@"
