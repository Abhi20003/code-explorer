---
name: explore
description: Build an interactive, zoomable architecture map of a repository, optionally with AI-written walkthrough pages of its main flows and design notes. Use when the user wants to understand, map, visualize or get a walkthrough of a codebase ("map this repo", "show me the architecture", "explore github.com/x/y", "how is this codebase laid out").
argument-hint: "[repo path | GitHub URL | owner/name] [--ai]"
---

# Explore a repository

The tool is `${CLAUDE_PLUGIN_ROOT}/explore.sh`. It parses the code with tree-sitter (Python, TypeScript, JavaScript,
Go, Java, Rust) and writes self-contained HTML pages. On first run it installs its Python dependencies into
`~/.code-explorer/venv`, which takes about a minute.

Arguments from the user: `$ARGUMENTS`

1. Pick the target. Use the path, GitHub URL or `owner/name` the user gave. If they gave none, use the root of the
   git repository in the current directory (`git rev-parse --show-toplevel`). If there is no repository either, ask.
2. Decide on the AI layer.
   - Without `--ai` the run is free and takes seconds. It produces the map only.
   - `--ai` adds area summaries, design notes and walkthrough pages by calling `claude -p` (Sonnet) several times.
     It takes a few minutes and costs roughly USD 0.50 for a small repo and up to about USD 5 for a 60k-line repo at API
     prices. Responses are cached, so re-runs are free.
   Pass `--ai` when the user asked for it, or asked for walkthroughs, explanations or design notes. If they only
   asked for a map, run without it and mention that `--ai` exists.
3. Run it with Bash, with a 10-minute timeout:
   `"${CLAUDE_PLUGIN_ROOT}/explore.sh" <target> [--ai]`
   For `--ai` on a large repository, run it in the background and wait for it to finish.
4. Open the result. The last line of output names `explorer.html`. Open it with `open` on macOS or `xdg-open` on
   Linux. With `--ai`, the same folder also has `tour-*.html` walkthrough pages, linked from the explorer's
   "Walkthroughs & PRs" menu.
5. Tell the user where the files are and how to use the map: scroll to zoom (zooming in on a box opens it, zooming
   out folds it back), drag to move, click a function to read its code. Arrows drawn dashed are calls matched by
   name only, so they may be wrong.
   The parse summary line is a diagnostic, not a list of problems. "imports resolved to a repo file" counts only
   imports of the repo's own files. Imports of the standard library or third-party packages never resolve, so a low
   count is normal, and the map's arrows also come from resolved calls. Don't report it as missing links.

If the run fails, show the error output. Common causes: python3 older than 3.10, no network for the first-run
install, or a private GitHub repo that needs to be cloned locally first and passed as a folder.
