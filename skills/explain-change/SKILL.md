---
name: explain-change
description: Build a design page that explains one pull request or commit for learning, covering the problem, the idea, a mechanism diagram with before/after, design patterns, decisions and alternatives, and self-check questions, each tied to real code, and optionally how other repositories that read its config, API or messages behave differently. Use when the user wants to understand or explain a PR or commit ("explain PR 123", "what did this commit change and why", "help me present this change").
argument-hint: "<PR number | commit sha> [repo path | GitHub URL] [repos that depend on it]"
---

# Explain a change

The tool is `${CLAUDE_PLUGIN_ROOT}/explore.sh`. It builds the free map of the repository and then the design page, which is
one Claude call. It doesn't build the repository-wide summaries and walkthroughs (that's the explore skill's `--ai`).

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
   - Other repositories: if the user says the change affects, or is used by, other repositories (they read its config
     or Consul values, call its API, consume its messages), pass them last as `--uses <folder or GitHub link> ...`.
     The page then explains how each one behaves differently. Don't guess repositories the user didn't name.
   - If the user wrote down what the change was for, and the PR description or commit message doesn't say it,
     mention that the page infers intent from the description.
2. Run it with Bash, with a 10-minute timeout, WITHOUT `--yes`:
   `"${CLAUDE_PLUGIN_ROOT}/explore.sh" <repo> --pr <number>` or `... --commit <sha>`, followed by
   `--uses <repo> ...` when there are other repositories
   Only repositories with matches for the change are read, so the list it names may be shorter than `--uses`.
3. Permission to read code.
   The first time Claude needs to read a repository, the tool stops with exit code 3 and names the repositories it
   needs ("Claude needs to read code from: ..."). Ask the user whether Claude may read those repositories, and WAIT for
   a clear yes. Asking for the page is not a yes to reading another repository's code. After they agree, run the same
   command with `--yes`, in the background for a large repository. Never add `--yes` on your own. The answer is
   remembered per repository, so later runs on the same repositories don't stop. If the user has set
   `CODE_EXPLORER_YES=1` (in their shell or Claude Code settings), the tool never stops to ask.
4. Open the `learn-*.html` file it reports (`open` on macOS, `xdg-open` on Linux). Tell the user what the page has
   and the verified-citations count the script printed. With `--uses`, also say, for each other repository, how many
   places mention the changed names (the script prints it) and whether the page found it affected. Say that the
   places were found by text search and the effect is the AI's reading of that repository's code. Note that the diagram's arrows are the AI's model of the
   mechanism. Their code references are checked against the source; the arrows themselves are not.

The first run sets up Python in `~/.code-explorer` (no Python version is required; without 3.11 or newer it downloads a
private copy). If setup fails, show its message: it says what went wrong and what to do.
