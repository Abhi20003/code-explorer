# Code explorer

Turns a repository into an interactive map you can zoom through, plus readable pages that explain its main
flows and individual changes. It is built for engineers who need to understand a codebase or a change, often one
an AI assistant wrote, well enough to explain its design.

## Install

### 1. Check what you need

| you need | for | check with |
|---|---|---|
| macOS or Linux, with `bash` and `git` | everything | `git --version` |
| [Claude Code](https://claude.com/claude-code), logged in | the plugin, and `--ai`, `--pr` or `--commit` | `claude --version` |
| [GitHub CLI](https://cli.github.com), logged in | explaining a pull request | `gh auth status` |
| a browser | viewing the pages; they work offline | |

You don't need to install Python. If you don't have Python 3.11 or newer that can create virtual environments, the
first run downloads its own copy, which also needs `curl`, `tar` and `gzip`. See [the first run](#3-map-your-first-repository).

Windows is untested. The tool is a bash script, so it would need WSL.

### 2. Install the plugin

In Claude Code, run:

```
/plugin install code-explorer --marketplace Abhi20003/code-explorer
```

On Claude Code older than 2.1.275, add the marketplace first:

```
/plugin marketplace add Abhi20003/code-explorer
/plugin install code-explorer@code-explorer
```

If the `/code-explorer:` commands don't appear, restart Claude Code.

### 3. Map your first repository

Open Claude Code in any repository and run:

```
/code-explorer:explore
```

The map opens in your browser. The first run also sets up Python, which takes about a minute and needs the internet.
Later runs skip this.

- If you have Python 3.11 or newer that can create virtual environments, the tool uses it. On Debian and Ubuntu that
  needs the `python3-venv` package; without it, the tool uses its own copy instead.
- If you don't, it downloads a private copy of Python into `~/.code-explorer/python` (about 70 MB on disk), using
  [uv](https://docs.astral.sh/uv). The download is checked against a fixed checksum before it runs, and uv is deleted
  afterwards. Your own Python is never changed.
- The parser (tree-sitter and its grammars) goes into `~/.code-explorer/venv` (about 20 MB). Each package is checked
  against a fixed hash.
- If your network only allows listed sites, the first run needs github.com, release-assets.githubusercontent.com,
  releases.astral.sh, pypi.org and files.pythonhosted.org.

To undo all of this, delete `~/.code-explorer`. That also deletes your saved maps and AI results.

### Good to know before you run it

- **The plain map is free and runs on your machine.** The script parses the code locally and makes no AI calls.
- **`--ai` and `explain-change` use your Claude Code.** They send code to Claude through the `claude` CLI, with
  whatever model and provider it is set up to use (including Bedrock, Vertex or other setups configured in your Claude
  Code settings). The first time a repository's code would be read, the tool asks for permission and names the
  repositories; nothing is sent until you say yes. The answer is remembered per repository (`~/.code-explorer/allowed.json`).
  To never be asked, set `CODE_EXPLORER_YES=1` in your shell or in Claude Code's settings
  (`"env": {"CODE_EXPLORER_YES": "1"}` in `~/.claude/settings.json`). Results are saved, and only the parts whose
  code changed are written again. Until you refresh them, the map marks them as outdated.
- **Repositories are treated as untrusted.** Claude runs with read-only file tools, or none, and ignores the repository's
  own hooks, MCP servers and settings. The generated pages can't run code from the repository or load anything from
  the network.
- **Everything is saved in `~/.code-explorer/`**, not in your repository: results in `out/<repo name>/`, cloned
  repositories in `repos/`. Set `CODE_EXPLORER_HOME` to use another folder.

## Use it from Claude Code

Ask in plain words, or call the skills directly:

| you type | what happens |
|---|---|
| `/code-explorer:explore` | maps the repository you are in |
| `/code-explorer:explore owner/name` or a GitHub link | clones it, then maps it. Branch and folder links work too |
| `/code-explorer:explore --ai` | adds summaries, design notes and walkthrough pages |
| `/code-explorer:explain-change 123` | builds a design page for pull request 123 |
| `/code-explorer:explain-change a1b2c3d` | builds a design page for a commit |
| `/code-explorer:explain-change 123, it affects ~/src/dialer` | also explains how `dialer` behaves differently because of the change |
| "show me how this codebase is laid out" | Claude picks the right skill |

Claude runs the tool, opens the result in your browser, and tells you where the files are. The first time a
repository's code would be sent to Claude, it asks for your permission.

## Use it without Claude Code

```bash
git clone https://github.com/Abhi20003/code-explorer
cd code-explorer
./explore.sh ~/src/some-repo                          # map only: free, a few seconds
./explore.sh owner/name                               # a GitHub repo, cloned for you (links work too)
./explore.sh ~/src/some-repo --ai                     # + summaries, design notes, walkthrough pages
./explore.sh ~/src/some-repo --pr 123                 # + a design page for a merged pull request
./explore.sh ~/src/some-repo --commit a1b2c3d         # + a design page for a commit
./explore.sh ~/src/config --pr 123 --uses ~/src/dialer owner/billing        # + the change's effect on other repos
```

When it finishes, it prints the path of `explorer.html`. Open that file in your browser.

## What you get

For each repository:

- **`explorer.html`**: one continuous, zoomable map. Areas open into files, files into classes and functions,
  classes into methods. Scroll to zoom in (a box opens) or out (it folds back up). Click a function to read its
  code, with every line that calls something linked to the code it calls.
- **`tour-*.html`** (with `--ai`): walkthrough pages for the main flows, for example "how a call gets resolved". The page scrolls; a
  pinned route diagram zooms in on the current step.
- **`learn-*.html`** (with `--pr` or `--commit`): a design page for one change. It covers the problem,
  the idea, a mechanism diagram with a before/after toggle, the patterns used, the design decisions with their
  alternatives, and self-check questions. Each code block links into the explorer at that line.

### Changes that reach other repositories

Some changes have their effect somewhere else. A pull request changes a Consul value, an env var, an API route, a
message topic or a JSON field, and another repository that reads it starts behaving differently. Name those
repositories with `--uses` (folders or GitHub links), and the design page gets an **Effect on other repos** section
with one block per repository:

1. **Free, on your machine.** The tool collects the names the change touched from the diff: quoted strings, config
   keys with their full YAML path, config values such as env var names and `host:port`, and the paths of
   one-value-per-file config. It searches each repository for whole-name matches, skips names that appear too often
   to mean anything, and follows that repository's call graph up from each match to its entry points.
2. **One Claude call per repository with matches.** Claude reads
   that repository around the matches and writes what it did before and does now, when the change takes effect
   (live, cached, or after a restart), the risks, how to check it after release, and how to roll it back. Its code
   references are checked against that repository. A repository with no matches isn't sent to Claude at all, and
   the page says so.

Each repository given with `--uses` is parsed and gets its own map, so its code blocks link into it. The changed
repository may hold only config files.

Each output is a single HTML file with everything inside it. Open it in a browser; no server or internet is needed.

## See it

All screenshots are of this repository, explored by itself.

![Zooming into an area, opening a function, and zooming back out](docs/tour.gif)

| The whole repository | One area opened |
|---|---|
| ![Map of the repository](docs/explorer_map.png) | ![The code_graph area with its functions and calls](docs/explorer_area.png) |
| **A function and its code** | **A walkthrough page** |
| ![var_type selected, code in the side card](docs/explorer_code.png) | ![Step 4 of the call-resolution walkthrough](docs/tour_step.png) |
| **A change page: why** | **A change page: how it works** |
| ![Design page for commit 07b3c04](docs/pr_top.png) | ![Mechanism diagram with the code for one part](docs/pr_how.png) |

## How it works

1. **Parse** (`scripts/code_graph.py`). This step uses [tree-sitter](https://tree-sitter.github.io/) with each
   grammar's own `tags.scm` query, the format GitHub uses for code navigation. It finds definitions and calls.
   Import resolution is generic: an import is matched to a file by the end of its path, and the repo's own import
   prefix is learned from the code. Calls are resolved by scope, imports, `self`/`this`/receivers, and the
   declared types of local variables. A call that can only be matched by its name is drawn dashed and labeled
   a guess.
2. **AI steps.** Each feature runs only its own:
   - `--ai` (`scripts/gen_ai.py`): Claude reads the code of each area and writes summaries, design notes and
     walkthroughs. This is the only step that covers the whole repository.
   - `--pr` / `--commit` (`scripts/gen_learn.py`): one call that reads the diff, the description and whatever files
     it needs, and writes the design page.
   - `--uses` (`scripts/gen_uses.py`): the free search described above, then one call per repository with matches.

   Every code citation must quote an exact line. Citations are checked against the source on every run, and any
   that don't match are dropped. Each page shows how many passed.
3. **Render** (`scripts/render.py`, `scripts/render_pages.py`). Data and libraries are embedded into `templates/*.html`.

### Adding a language

Most languages need no code. Install the grammar package and add one line to `scripts/languages.json`:

```json
"ruby": {"grammar": "tree_sitter_ruby", "ext": [".rb"]}
```

Optional keys:

| key | meaning |
|---|---|
| `index` | file names that stand for their folder (`__init__`, `index`, `mod`) |
| `"module": "dir"` | a folder is one module (Go) |
| `"namespace": "dir"` | files in one folder see each other without imports (Java) |
| `implicit_this` | a bare `foo()` inside a class means `this.foo()` |
| `extra_tags` | an extra tree-sitter query, for what the grammar's own `tags.scm` misses (`require()`, Rust `impl`) |
| `use_tree`, `package_file`, `package_root` | Rust-style `use a::{b, c}` paths and where each package starts |

Tested on Python, TypeScript/TSX/JavaScript (ES modules and `require()`), Go, Java and Rust repositories.

## Layout

```
.claude-plugin/          plugin manifest and the marketplace entry that makes it installable
skills/explore/          the /code-explorer:explore skill
skills/explain-change/   the /code-explorer:explain-change skill
explore.sh               one command: finds or downloads Python, then runs scripts/explore.py
scripts/explore.py       the steps: find the repo, parse, AI layer, render
scripts/target.py        links, clones, remotes and output folders
scripts/code_graph.py    repo -> graph.json (modules, symbols, calls, imports, areas)
scripts/languages.json   the only per-language input
scripts/gen_ai.py        summaries, design notes, walkthroughs (-> ai.json)
scripts/gen_learn.py     design page content for one PR or commit (-> ai.json)
scripts/gen_uses.py      the effect of that change on repositories given with --uses (-> uses.json)
scripts/ai_common.py     saved replies, and checking citations against the source
scripts/claude_call.py   runs `claude -p`, isolated from the repository
scripts/page.py          embeds data and libraries into a template
scripts/render.py        graph.json + ai.json -> explorer.html
scripts/render_pages.py  ai.json -> tour-*.html, learn-*.html
templates/               the explorer and the page templates, with their libraries in vendor/
tools/test.py            end-to-end tests; spends nothing
tools/pin.py             rewrites requirements.txt with the hash of every package file
tools/drive.mjs          headless-Chrome driver used to test the UI (clicks, wheel zoom, screenshots)
```

Testing:

```bash
python3 tools/test.py               # DOWNLOAD=1 also tests the real Python download
node tools/drive.mjs "file://$HOME/.code-explorer/out/<repo>/explorer.html" /tmp/shot '[{"wait":1500,"shot":"root"}]'
```

## Known limits

- Calls on values whose type can't be read from a declaration (for example, the return value of another call) are
  either unresolved or matched by name. Name matches are about 60–65% correct in samples, which is why they are
  drawn dashed.
- A package or module with more than 25 classes and functions spread over several files opens file by file, so
  big Go packages stay readable. An area with more than 24 files opens folder by folder. When there are too many arrows
  to read, they are drawn faint until you hover a box or open a function.
- Tests, docs, vendored code and build output are left off the map. Each run prints what was skipped.
- The diagrams on design pages are a model of the mechanism written by the AI. Their code references are checked;
  their arrows are not.
- `--uses` finds a dependency only when both sides spell the name the same way. A key built at run time
  (`f"{env}/timeout"`), or an address taken from service discovery, is missed. The page lists the names it searched
  for, so you can see what was looked at.
- Rust macros and trait dispatch, and JavaScript methods added at run time, are mostly not resolved.
- Alpine Linux on ARM isn't supported, because the parser has no ready-made packages for it.

## License

MIT. See [LICENSE](LICENSE). The libraries and fonts in `templates/vendor/` keep their own licenses, listed in
[LICENSES.txt](templates/vendor/LICENSES.txt).
