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
   - A pull-request URL can be passed to the script as is: `explore.sh https://github.com/<owner>/<repo>/pull/<n>`
     clones the repo and builds that PR's page.
   - A number or `#123` is a pull request, so use `--pr <number>`. This needs the `gh` CLI, and
     the repository must have a GitHub remote. The checkout should contain the merged change. If the PR is still
     open, check out its branch first (`gh pr checkout <number>`), after confirming with the user, because it
     changes their working tree.
   - A hex string is a commit, so use `--commit <sha>`.
   - If the user wrote down what the change was for, and the PR description or commit message doesn't say it,
     mention that the page infers intent from the description.
2. Tell the user the cost before starting: about USD 0.15 to USD 0.25 for the design page, plus the one-time repository
   layer (about USD 0.50 for a small repo, up to about USD 5 for a 60k-line repo) if this repository hasn't been
   analysed before. Cached results are reused.
3. Run it with Bash, in the background for large repositories, with a 10-minute timeout:
   `"${CLAUDE_PLUGIN_ROOT}/explore.sh" <repo> --ai --pr <number>` or `... --ai --commit <sha>`
4. Open the `learn-*.html` file it reports (`open` on macOS, `xdg-open` on Linux). Tell the user what the page has
   and the verified-citations count the script printed. Note that the diagram's arrows are the AI's model of the
   mechanism. Their code references are checked against the source; the arrows themselves are not.
