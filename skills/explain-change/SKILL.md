---
name: explain-change
description: Build a design page that explains one pull request or commit for learning, covering the problem, the idea, a mechanism diagram with before/after, design patterns, decisions and alternatives, and self-check questions, each tied to real code. Use when the user wants to understand or explain a PR or commit ("explain PR 123", "what did this commit change and why", "help me present this change").
argument-hint: "<PR number | commit sha> [repo path | GitHub URL]"
---

# Explain a change

The tool is `${CLAUDE_PLUGIN_ROOT}/explore.sh`. A design page needs the AI layer, so this always runs with `--ai`.

Arguments from the user: `$ARGUMENTS`

1. Work out the repository and the change.
   - Repository: the path or GitHub URL the user gave, otherwise the root of the git repository in the current
     directory (`git rev-parse --show-toplevel`).
   - A pull-request or commit link can be passed to the script as is: `explore.sh https://github.com/<owner>/<repo>/pull/<n>`
     clones the repo and builds that page.
   - A number or `#123` is a pull request, so use `--pr <number>`. This needs the `gh` CLI, and
     the repository must have a GitHub remote. The checkout should contain the merged change. If the PR is still
     open, check out its branch first (`gh pr checkout <number>`), after confirming with the user, because it
     changes their working tree.
   - A hex string is a commit, so use `--commit <sha>`.
   - If the user wrote down what the change was for, and the PR description or commit message doesn't say it,
     mention that the page infers intent from the description.
2. Run it with Bash, with a 10-minute timeout, WITHOUT `--yes`:
   `"${CLAUDE_PLUGIN_ROOT}/explore.sh" <repo> --ai --pr <number>` or `... --ai --commit <sha>`
   This spends nothing. It either finishes (exit 0: the page was already saved and is up to date) or prints how many
   Claude calls are needed and the estimated cost, and stops with exit code 3.
3. On exit code 3, tell the user the estimate and that code from the repository is sent to Claude, then ask and WAIT for
   a clear yes. Asking for the page is not a yes to the cost. Only after they agree, run the same command with `--yes`,
   in the background for a large repository. Never add `--yes` on your own.
4. Open the `learn-*.html` file it reports (`open` on macOS, `xdg-open` on Linux). Tell the user what the page has
   and the verified-citations count the script printed. Note that the diagram's arrows are the AI's model of the
   mechanism. Their code references are checked against the source; the arrows themselves are not.

The first run sets up Python in `~/.code-explorer` (no Python version is required; without 3.11 or newer it downloads a
private copy). If setup fails, show its message: it says what went wrong and what to do.
