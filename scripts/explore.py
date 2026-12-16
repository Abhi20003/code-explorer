"""Build the code explorer for a repository, optionally with the AI layer and a design page for one change."""
import argparse, json, os, re, shutil, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from target import Problem, checkout, claim, describe, git, output_dir, parse_github

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.abspath(os.environ.get('CODE_EXPLORER_HOME') or os.path.expanduser('~/.code-explorer'))
NEEDS_YES = 3


def step(script, *args):
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, script), *args])
    if r.returncode:
        raise SystemExit(r.returncode)


def fetch_change(folder, info, out, pr, commit):
    """Save the diff and the stated aim under ai/changes/<id>/. Returns the id."""
    if pr:
        if not re.match(r'^https://github\.', info['web']):
            raise Problem('--pr needs a repository whose "origin" remote is on GitHub')
        if not shutil.which('gh'):
            raise Problem('--pr needs the GitHub CLI: https://cli.github.com')

        def gh(*args):
            r = subprocess.run(['gh', 'pr', *args, '-R', info['web'].removeprefix('https://')], capture_output=True, text=True, errors='replace')
            if r.returncode:
                raise Problem(f'gh pr {args[0]} failed: {r.stderr.strip()[-400:]}')
            return r.stdout
        cid, diff = f'pr-{pr}', gh('diff', pr)
        aim = gh('view', pr, '--json', 'title,body', '-q', '.title + "\n\n" + .body')
    else:
        sha = git('rev-parse', '-q', '--verify', '--end-of-options', commit + '^{commit}', cwd=folder, check=False)
        if not sha:
            raise Problem(f'no commit "{commit}" in {folder}')
        cid, diff = f'pr-{sha}', git('show', '--no-ext-diff', '--no-textconv', '--diff-merges=first-parent', sha, cwd=folder)
        aim = git('log', '-1', '--format=%s%n%n%b', sha, cwd=folder)
    d = os.path.join(out, 'ai', 'changes', cid)
    os.makedirs(d, exist_ok=True)
    for name, text in (('change.diff', diff), ('aim.txt', aim)):
        with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
            f.write(text)
    return cid


def build_pages(folder, out, mode, change=''):
    """mode 'cached' uses only saved AI replies; 'spend' asks Claude for the missing or outdated ones."""
    graph, ai = os.path.join(out, 'graph.json'), os.path.join(out, 'ai')
    if os.path.isdir(ai):
        step('gen_ai.py', folder, graph, ai, mode)
        step('gen_learn.py', folder, graph, ai, mode, change)
    step('render.py', graph, os.path.join(out, 'explorer.html'), os.path.join(ai, 'ai.json'))
    step('render_pages.py', graph, os.path.join(ai, 'ai.json'), out, 'explorer.html')


def plan(out, change):
    """What an --ai run still has to pay for -> (number of calls, low USD, high USD)."""
    todo = []
    for f in ('plan_areas.json', f'plan_{change}.json' if change else ''):
        if f:
            with open(os.path.join(out, 'ai', f)) as h:
                todo += json.load(h)
    return len(todo), sum(t[0] for t in todo), sum(t[1] for t in todo)


def main():
    ap = argparse.ArgumentParser(prog='explore.sh', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='Set CODE_EXPLORER_HOME to keep the Python environment, clones and output '
                                        'somewhere other than ~/.code-explorer.')
    ap.add_argument('repo', help='a local folder, a GitHub link (repository, branch, pull request or commit), or owner/name')
    ap.add_argument('--ai', action='store_true', help='add summaries, design notes and walkthrough pages (needs the `claude` CLI; costs money)')
    ch = ap.add_mutually_exclusive_group()
    ch.add_argument('--pr', metavar='NUMBER', help='with --ai: also build a design page for this GitHub pull request '
                                                   '(needs `gh`; the checkout should already contain the change)')
    ch.add_argument('--commit', metavar='SHA', help='with --ai: also build a design page for this commit')
    ap.add_argument('--yes', action='store_true', help='with --ai: accept the estimated cost without asking')
    ap.add_argument('--out', metavar='DIR', help='output folder (default: ~/.code-explorer/out/<repo name>)')
    a = ap.parse_args()

    gh = None if os.path.isdir(a.repo) else parse_github(a.repo)
    if gh:
        a.pr, a.commit = a.pr or (gh['pr'] if not a.commit else None), a.commit or (gh['commit'] if not a.pr else None)
        a.ai = a.ai or bool(gh['pr'] or gh['commit'])
        folder = checkout(gh, DATA)
    elif os.path.isdir(a.repo):
        folder = os.path.abspath(a.repo)
    else:
        raise Problem(f'not a folder or a GitHub repository: {a.repo}')
    if (a.pr or a.commit) and not a.ai:
        raise Problem('--pr and --commit need --ai')
    if a.pr:
        a.pr = a.pr.lstrip('#')
        if not a.pr.isdigit():
            raise Problem(f'--pr takes a number, not "{a.pr}"')

    info = describe(folder)
    out = os.path.abspath(a.out) if a.out else output_dir(DATA, folder, info)
    print(f'== parsing {folder}', flush=True)
    tmp = os.path.join(DATA, f'graph-{os.getpid()}.json')
    os.makedirs(DATA, exist_ok=True)
    try:                                                   # parse first, so a failed run leaves earlier output alone
        step('code_graph.py', folder, tmp, json.dumps(info))
        claim(out, folder)
        shutil.move(tmp, os.path.join(out, 'graph.json'))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    change = ''
    if a.ai:
        os.makedirs(os.path.join(out, 'ai', 'raw'), exist_ok=True)
        if a.pr or a.commit:
            change = fetch_change(folder, info, out, a.pr, a.commit)
    build_pages(folder, out, 'cached', change)
    if a.ai:
        calls, low, high = plan(out, change)
        if calls:
            if not shutil.which('claude'):
                raise Problem(f'The map is ready: {out}/explorer.html\n--ai also needs the Claude Code CLI (`claude`), logged in.')
            print(f'\n--ai sends code from {info["name"]} to Claude: {calls} calls, roughly USD {low:.2f} to {high:.2f} at API prices.', flush=True)
            if not a.yes:
                if not sys.stdin.isatty():
                    print(f'Nothing has been spent. Run again with --yes to accept.\nThe map is ready: {out}/explorer.html')
                    raise SystemExit(NEEDS_YES)
                if input('Continue? [y/N] ').strip().lower() not in ('y', 'yes'):
                    print(f'Nothing was spent. The map is ready: {out}/explorer.html')
                    raise SystemExit(NEEDS_YES)
            print('== AI layer (replies are saved, so an interrupted run continues where it stopped)', flush=True)
            build_pages(folder, out, 'spend', change)
        else:
            print('AI layer is up to date; nothing to pay for.')
        if change:
            print(f'\nDesign page: {out}/learn-{change}.html')
    print(f'\nDone. Open: {out}/explorer.html')


if __name__ == '__main__':
    try:
        main()
    except Problem as e:
        print(f'error: {e}', file=sys.stderr)
        raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(130)
