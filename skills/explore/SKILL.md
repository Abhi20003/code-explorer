---
name: explore
description: Build an interactive, zoomable architecture map of a repository, optionally with AI-written walkthrough pages of its main flows and design notes. Use when the user wants to understand, map, visualize or get a walkthrough of a codebase ("map this repo", "show me the architecture", "explore github.com/x/y", "how is this codebase laid out").
argument-hint: "[repo path | GitHub URL | owner/name] [--ai]"
---

# Explore a repository

The tool is `${CLAUDE_PLUGIN_ROOT}/explore.sh`. It parses the code with tree-sitter (Python, TypeScript, JavaScript,
Go, Java, Rust) and writes self-contained HTML pages. The first run sets up Python in
`~/.code-explorer`, which takes about a minute. No Python version is required: without 3.11 or newer, it downloads a
private copy there and leaves the user's own Python alone. Tell the user if the output says it did that.

Arguments from the user: `$ARGUMENTS`

1. Pick the target. Use the path, GitHub link (a branch or folder link works too) or `owner/name` the user gave. If they gave none, use the root of the
   git repository in the current directory (`git rev-parse --show-toplevel`). If there is no repository either, ask.
2. Decide on the AI layer.
   - Without `--ai` the run is free and takes seconds. It produces the map only.
   - `--ai` adds area summaries, design notes and walkthrough pages by calling `claude -p` several times, with
     whatever model the user's Claude Code is set to use. It takes a few minutes. Saved replies are reused until the
     code they describe changes.
   Pass `--ai` when the user asked for it, or asked for walkthroughs, explanations or design notes. If they only
   asked for a map, run without it and mention that `--ai` exists.
3. Run it with Bash, with a 10-minute timeout:
   `"${CLAUDE_PLUGIN_ROOT}/explore.sh" <target> [--ai]`
   The first time Claude needs to read a repository, the tool stops with exit code 3 and names the repositories it
   needs ("Claude needs to read code from: ..."). Ask the user whether Claude may read those repositories, and WAIT for
   a clear yes. Asking for the page is not a yes to reading another repository's code. After they agree, run the same
   command with `--yes`, in the background for a large repository. Never add `--yes` on your own. The answer is
   remembered per repository, so later runs on the same repositories don't stop. If the user has set
   `CODE_EXPLORER_YES=1` (in their shell or Claude Code settings), the tool never stops to ask.
4. Open the result. The output names `explorer.html`. Open it with `open` on macOS or `xdg-open` on
   Linux. With `--ai`, the same folder also has `tour-*.html` walkthrough pages, linked from the explorer's
   "Walkthroughs & PRs" menu.
5. Tell the user where the files are and how to use the map: scroll to zoom (zooming in on a box opens it, zooming
   out folds it back), drag to move, click a function to read its code. Arrows drawn dashed are calls matched by
   name only, so they may be wrong.
   Pass on the "skipped" and "not mapped" lines if they cover a real part of the repository.
   The parse summary line is a diagnostic, not a list of problems. "imports resolved to a repo file" counts only
   imports of the repo's own files. Imports of the standard library or third-party packages never resolve, so a low
   count is normal, and the map's arrows also come from resolved calls. Don't report it as missing links.

Exit code 2 means there was nothing to map or the input was wrong; the message says which, and lists the languages found
and supported. If the run fails another way, show the error output. The setup's own message says what went wrong and what to do, so pass it on. Common causes: no network for the first-run
setup, Claude Code's sandbox blocking writes to `~/.code-explorer`, or a private GitHub repo that needs to be cloned locally first and passed as a folder.
