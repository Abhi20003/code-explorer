# Code explorer

Turns a repository into an interactive map you can zoom through, plus readable pages that explain its main
flows and individual changes. It is built for engineers who need to understand a codebase or a change, often one
an AI assistant wrote, well enough to explain its design.

## Install

### 1. Check what you need

| you need | for | check with |
|---|---|---|
| macOS or Linux, with `bash` and `git` | everything | `git --version` |
| Python 3.10 or newer | everything | `python3 --version` |
| [Claude Code](https://claude.com/claude-code), logged in | the plugin, and anything with `--ai` | `claude --version` |
| [GitHub CLI](https://cli.github.com), logged in | explaining a pull request | `gh auth status` |
| a browser with internet access | viewing the pages (they load libraries and fonts from CDNs) | |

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

The map opens in your browser. The first run also installs the Python dependencies (tree-sitter and its grammars)
into `~/.code-explorer/venv`, which takes about a minute. Later runs skip this.

### Good to know before you run it

- **The plain map runs on your machine.** The script parses the code locally and makes no AI calls.
- **`--ai` and `explain-change` use your Claude account.** They send code from the repository to Claude through the
  `claude` CLI. Results are saved and reused on later runs, even if the code has changed since. To regenerate
  them, delete `~/.code-explorer/out/<repo name>/ai/`.
- **Everything is saved in `~/.code-explorer/`**, not in your repository: results in `out/<repo name>/`, cloned
  repositories in `repos/`. Set `CODE_EXPLORER_HOME` to use another folder.

## Use it from Claude Code

Ask in plain words, or call the skills directly:

| you type | what happens |
|---|---|
| `/code-explorer:explore` | maps the repository you are in |
| `/code-explorer:explore owner/name` or a GitHub URL | clones it, then maps it |
| `/code-explorer:explore --ai` | adds summaries, design notes and walkthrough pages |
| `/code-explorer:explain-change 123` | builds a design page for pull request 123 |
| `/code-explorer:explain-change a1b2c3d` | builds a design page for a commit |
| "show me how this codebase is laid out" | Claude picks the right skill |

Claude runs the tool, opens the result in your browser, and tells you where the files are. Before anything that
costs money, it tells you the expected cost.

## Use it without Claude Code

```bash
git clone https://github.com/Abhi20003/code-explorer
cd code-explorer
./explore.sh ~/src/some-repo                          # map only: free, a few seconds
./explore.sh owner/name                               # a GitHub repo, cloned for you
./explore.sh ~/src/some-repo --ai                     # + summaries, design notes, walkthrough pages
./explore.sh ~/src/some-repo --ai --pr 123            # + a design page for a merged pull request
./explore.sh ~/src/some-repo --ai --commit a1b2c3d    # + a design page for a commit
```

When it finishes, it prints the path of `explorer.html`. Open that file in your browser.

## What you get

For each repository:

- **`explorer.html`**: one continuous, zoomable map. Areas open into files, files into classes and functions,
  classes into methods. Scroll to zoom in (a box opens) or out (it folds back up). Click a function to read its
  code, with every line that calls something linked to the code it calls.
- **`tour-*.html`** (with `--ai`): walkthrough pages for the main flows, for example "how a call gets resolved". The page scrolls; a
  pinned route diagram zooms in on the current step.
- **`learn-*.html`** (with `--ai --pr` or `--commit`): a design page for one change. It covers the problem,
  the idea, a mechanism diagram with a before/after toggle, the patterns used, the design decisions with their
  alternatives, and self-check questions. Each code block links into the explorer at that line.

Each output is a single self-contained HTML file. Open it in a browser; no server is needed.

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
2. **AI layer** (`scripts/gen_ai.py`, `scripts/gen_learn.py`). Claude reads the code and writes summaries, design
   notes, walkthroughs and change pages. Every code citation must quote an exact line. Citations are checked
   against the source, and any that don't match are dropped. The page shows how many passed.
3. **Render** (`scripts/render.py`, `scripts/render_pages.py`). Data is embedded into `templates/*.html`.

### Adding a language

There is no per-language code. Install the grammar package and add one line to `scripts/languages.json`:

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

Tested on Python, TypeScript/TSX/JavaScript, Go and Java repositories.
Rust is configured but untested.

## Layout

```
.claude-plugin/          plugin manifest and the marketplace entry that makes it installable
skills/explore/          the /code-explorer:explore skill
skills/explain-change/   the /code-explorer:explain-change skill
explore.sh               one command: set-up, clone, parse, AI layer, render
scripts/code_graph.py    repo -> graph.json (modules, symbols, calls, imports, areas)
scripts/languages.json   the only per-language input
scripts/gen_ai.py        summaries, design notes, walkthroughs (-> ai.json)
scripts/gen_learn.py     design page content for one PR or commit (-> ai.json)
scripts/render.py        graph.json + ai.json -> explorer.html
scripts/render_pages.py  ai.json -> tour-*.html, learn-*.html
templates/               the explorer and the page templates
tools/drive.mjs          headless-Chrome driver used to test the UI (clicks, wheel zoom, screenshots)
```

Testing the UI:

```bash
node tools/drive.mjs "file://$HOME/.code-explorer/out/<repo>/explorer.html" /tmp/shot '[{"wait":1500,"shot":"root"}]'
```

## Known limits

- Calls on values whose type can't be read from a declaration (for example, the return value of another call) are
  either unresolved or matched by name. Name matches are about 60–65% correct in samples, which is why they are
  drawn dashed.
- A package or module with more than 25 classes and functions spread over several files opens file by file, so
  big Go packages stay readable. Areas themselves are not split further yet.
- The diagrams on design pages are a model of the mechanism written by the AI. Their code references are checked;
  their arrows are not.
- The pages load cytoscape, dagre, highlight.js and Google Fonts from CDNs, so a browser needs internet access to
  render them.

## License

MIT. See [LICENSE](LICENSE).
