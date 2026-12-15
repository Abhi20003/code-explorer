#!/usr/bin/env bash
# Build the code explorer for a repository, optionally with the AI layer and a design page for one change.
set -euo pipefail

usage() {
  cat <<'EOF'
usage: explore.sh <repo> [--ai] [--pr <number> | --commit <sha>] [--out <dir>]

  <repo>            a local folder, a GitHub URL, or owner/name (cloned under ~/.code-explorer/repos).
                    A pull-request URL implies --ai --pr <number>.

  --ai              add the AI layer: area summaries, design notes, walkthrough pages (needs the `claude` CLI)
  --pr <number>     with --ai: also build a design page for this GitHub pull request (needs `gh`; the
                    checkout should already contain the merged change)
  --commit <sha>    with --ai: also build a design page for this commit
  --out <dir>       output folder (default: ~/.code-explorer/out/<repo name>)

Set CODE_EXPLORER_HOME to keep the Python environment, clones and output somewhere other than ~/.code-explorer.
EOF
  exit 1
}

HERE=$(cd "$(dirname "$0")" && pwd)
DATA=${CODE_EXPLORER_HOME:-$HOME/.code-explorer}
[ $# -ge 1 ] || usage

# Python environment: a checkout's own .venv if present, otherwise one created on first run.
PY="$HERE/.venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="$DATA/venv/bin/python"
  if ! "$PY" -c "import tree_sitter" 2>/dev/null || ! cmp -s "$HERE/requirements.txt" "$DATA/venv/requirements.txt"; then
    command -v python3 >/dev/null || { echo "python3 (3.10 or newer) is required"; exit 1; }
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' || { echo "python3 3.10 or newer is required"; exit 1; }
    echo "== first run: installing tree-sitter into $DATA/venv"
    mkdir -p "$DATA"
    python3 -m venv "$DATA/venv"
    "$DATA/venv/bin/pip" install -q --disable-pip-version-check -r "$HERE/requirements.txt"
    cp "$HERE/requirements.txt" "$DATA/venv/requirements.txt"
  fi
fi

# A GitHub URL or owner/name is cloned (full history, file contents fetched lazily) and reused on later runs.
SRC=$1; shift
# A pull-request link names both the repo and the PR.
if [[ $SRC =~ ^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([0-9]+) ]]; then
  SRC=${BASH_REMATCH[1]}; set -- "$@" --ai --pr "${BASH_REMATCH[2]}"
fi
if [ ! -d "$SRC" ] && [[ $SRC =~ ^(https://github\.com/|git@github\.com:)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$ ]]; then
  OWNER=${BASH_REMATCH[2]}; NAMEPART=${BASH_REMATCH[3]%.git}
  DEST="$DATA/repos/$OWNER/$NAMEPART"
  if [ -d "$DEST/.git" ]; then
    echo "== updating $DEST"; git -C "$DEST" pull -q --ff-only || echo "(could not update; using the existing copy)"
  else
    echo "== cloning $OWNER/$NAMEPART"; mkdir -p "$DATA/repos/$OWNER"
    git clone -q --filter=blob:none "https://github.com/$OWNER/$NAMEPART.git" "$DEST"
  fi
  SRC=$DEST
fi
[ -d "$SRC" ] || { echo "not a folder or a GitHub repo: $SRC"; exit 1; }
REPO=$(cd "$SRC" && pwd)

AI=0; PR=""; COMMIT=""; OUT=""
while [ $# -gt 0 ]; do
  case $1 in
    --ai) AI=1 ;;
    --pr) PR=${2:?}; shift ;;
    --commit) COMMIT=${2:?}; shift ;;
    --out) OUT=${2:?}; shift ;;
    *) usage ;;
  esac
  shift
done
if { [ -n "$PR" ] || [ -n "$COMMIT" ]; } && [ $AI = 0 ]; then echo "--pr / --commit need --ai"; exit 1; fi

NAME=$(basename "$REPO")
OUT=${OUT:-$DATA/out/$NAME}
mkdir -p "$OUT"

# Code links point at GitHub when the analysed repo has a GitHub remote (read-only git calls on that repo).
URL=""; BLOB=""
if [ -d "$REPO/.git" ]; then
  URL=$(git -C "$REPO" remote get-url origin 2>/dev/null || true)
  URL=${URL%.git}; URL=${URL/git@github.com:/https://github.com/}
  SHA=$(git -C "$REPO" rev-parse HEAD 2>/dev/null || true)
  if [ -n "$URL" ] && [ -n "$SHA" ]; then BLOB="$URL/blob/$SHA/"; fi
fi

echo "== parsing $REPO"
"$PY" -I "$HERE/scripts/code_graph.py" "$REPO" "$BLOB" "$OUT/graph.json"

if [ $AI = 0 ]; then
  "$PY" -I "$HERE/scripts/render.py" "$OUT/graph.json" "$OUT/explorer.html"
else
  CHANGE=(); ID=""
  if [ -n "$PR" ]; then
    SLUG=${URL#https://github.com/}
    gh pr diff "$PR" -R "$SLUG" > "$OUT/change.diff"
    gh pr view "$PR" -R "$SLUG" --json title,body -q '.title + "\n\n" + .body' > "$OUT/change.aim.txt"
    CHANGE=("$PR" "$OUT/change.diff"); ID="pr-$PR"
  elif [ -n "$COMMIT" ]; then
    FULL=$(git -C "$REPO" rev-parse "$COMMIT")
    git -C "$REPO" show "$FULL" > "$OUT/change.diff"
    git -C "$REPO" log -1 --format='%s%n%n%b' "$FULL" > "$OUT/change.aim.txt"
    CHANGE=("$FULL" "$OUT/change.diff"); ID="pr-$FULL"
  fi
  echo "== AI layer (claude CLI; cached under $OUT/ai/raw, so re-runs are free)"
  "$PY" -I "$HERE/scripts/gen_ai.py" "$REPO" "$OUT/graph.json" "$OUT/ai" ${CHANGE[@]+"${CHANGE[@]}"}
  if [ -n "$ID" ]; then
    "$PY" -I "$HERE/scripts/gen_learn.py" "$REPO" "$OUT/graph.json" "$OUT/ai/ai.json" "$ID" "$OUT/change.diff" "$OUT/change.aim.txt"
  fi
  "$PY" -I "$HERE/scripts/render.py" "$OUT/graph.json" "$OUT/explorer.html" "$OUT/ai/ai.json"
  "$PY" -I "$HERE/scripts/render_pages.py" "$OUT/graph.json" "$OUT/ai/ai.json" "$OUT" explorer.html
fi

echo
echo "Done. Open: $OUT/explorer.html"
