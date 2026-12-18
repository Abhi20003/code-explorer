"""Build the code explorer for a repository, optionally with the AI layer and a design page for one change."""
import argparse, json, os, re, shutil, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from target import Problem, checkout, claim, describe, git, output_dir, parse_github

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.abspath(os.environ.get('CODE_EXPLORER_HOME') or os.path.expanduser('~/.code-explorer'))
NEEDS_YES = 3
ALLOWED = os.path.join(DATA, 'allowed.json')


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
        cid, diff = f'pr-{sha}', git('show', '--no-ext-diff', '--no-textconv', '--diff-merges=first-parent', '--src-prefix=a/',
                                     '--dst-prefix=b/', sha, cwd=folder)
        aim = git('log', '-1', '--format=%s%n%n%b', sha, cwd=folder)
    d = os.path.join(out, 'ai', 'changes', cid)
    os.makedirs(d, exist_ok=True)
    for name, text in (('change.diff', diff), ('aim.txt', aim)):
        with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
            f.write(text)
    return cid


def parse(folder, info, out, optional=False, no_code=''):
    """Write out/graph.json. Parse first, so a failed run leaves earlier output alone. optional: a folder with no code
    we can parse (say, a Ruby service or a repo of config files) gets an empty graph instead of an error, since it can
    still be searched."""
    print(f'== parsing {folder}', flush=True)
    tmp = os.path.join(DATA, f'graph-{os.getpid()}.json')
    os.makedirs(DATA, exist_ok=True)
    try:
        r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'code_graph.py'), folder, tmp, json.dumps(info)],
                           stderr=subprocess.PIPE if optional else None, text=True)
        if r.returncode == 2 and optional:
            print(f'   no code to map there; {no_code}', flush=True)
            with open(tmp, 'w') as f:
                json.dump(dict(name=info['name'], pkg=info['name'], blob=info['blob'], langs={}, modules={}, subsystems={},
                               symbols={}, calls=[], imports={}), f)
        elif r.returncode:
            if optional:
                print(r.stderr, end='', file=sys.stderr)
            raise SystemExit(r.returncode)
        claim(out, folder)
        shutil.move(tmp, os.path.join(out, 'graph.json'))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def dependent(spec, main_folder):
    """A repository given with --uses: parse it and build its map (both free) -> what gen_uses.py needs."""
    if os.path.isdir(spec):
        folder = os.path.abspath(spec)
    else:
        gh = parse_github(spec)
        if not gh:
            raise Problem(f'--uses: not a folder or a GitHub repository: {spec}')
        if gh['pr'] or gh['commit']:
            raise Problem(f'--uses takes a repository, not a pull request or commit: {spec}')
        folder = checkout(gh, DATA)
    if os.path.realpath(folder) == os.path.realpath(main_folder):
        raise Problem(f'--uses: {spec} is the repository being changed')
    info = describe(folder)
    out = output_dir(DATA, folder, info)
    parse(folder, info, out, optional=True, no_code='it will still be searched as text')
    graph, explorer = os.path.join(out, 'graph.json'), os.path.join(out, 'explorer.html')
    step('render.py', graph, explorer, os.path.join(out, 'ai', 'ai.json'))   # keeps its AI layer, if it has one
    return dict(name=info['name'], folder=folder, graph=graph, explorer=explorer, blob=info['blob'], web=info['web'],
                sha=info['sha'] + ('+dirty' if info['dirty'] else ''))


def build_pages(folder, out, mode, change='', uses=None, summaries=False):
    """mode 'cached' uses only saved AI replies; 'spend' asks Claude for the missing or outdated ones. The repository's
    summaries and walkthroughs are only paid for when asked for (--ai); otherwise the saved ones are still shown."""
    graph, ai = os.path.join(out, 'graph.json'), os.path.join(out, 'ai')
    if os.path.isdir(ai):
        step('gen_ai.py', folder, graph, ai, mode if summaries else 'cached')
        step('gen_learn.py', folder, graph, ai, mode, change)
        if change and uses:
            listing = os.path.join(ai, 'changes', change, 'repos.json')
            with open(listing, 'w') as f:
                json.dump(uses, f)
            step('gen_uses.py', ai, mode, change, listing)
    step('render.py', graph, os.path.join(out, 'explorer.html'), os.path.join(ai, 'ai.json'))
    step('render_pages.py', graph, os.path.join(ai, 'ai.json'), out, 'explorer.html')


def plan(out, change, uses, summaries):
    """The Claude calls this run still needs -> (number of calls, folders whose code they read). Every call reads the
    repository being explained; a call about a --uses repository also reads that one."""
    todo = []
    for f in ('plan_areas.json' if summaries else '', f'plan_{change}.json' if change else '', f'plan_uses_{change}.json' if uses else ''):
        if f:
            with open(os.path.join(out, 'ai', f)) as h:
                todo += json.load(h)
    return len(todo), {t[2] for t in todo if len(t) > 2}


def allowed_folders():
    """Folders the user has allowed Claude to read, remembered across runs."""
    try:
        with open(ALLOWED) as f:
            return set(json.load(f))
    except (OSError, ValueError):
        return set()


def allow(folders):
    with open(ALLOWED + '.tmp', 'w') as f:
        json.dump(sorted(allowed_folders() | folders), f, indent=1)
    os.replace(ALLOWED + '.tmp', ALLOWED)


def main():
    ap = argparse.ArgumentParser(prog='explore.sh', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog='Set CODE_EXPLORER_HOME to keep the Python environment, clones and output '
                                        'somewhere other than ~/.code-explorer. Claude reads a repository only after you allow it, '
                                        'once per repository; set CODE_EXPLORER_YES=1 to allow every repository, like --yes on every run.')
    ap.add_argument('repo', help='a local folder, a GitHub link (repository, branch, pull request or commit), or owner/name')
    ap.add_argument('--ai', action='store_true', help='add summaries, design notes and walkthrough pages (uses Claude)')
    ch = ap.add_mutually_exclusive_group()
    ch.add_argument('--pr', metavar='NUMBER', help='also build a design page for this GitHub pull request (uses Claude) '
                                                   '(needs `gh`; the checkout should already contain the change)')
    ch.add_argument('--commit', metavar='SHA', help='also build a design page for this commit (uses Claude)')
    ap.add_argument('--uses', nargs='+', metavar='REPO',
                    help='with --pr or --commit: repositories that depend on this one without importing it (they read its '
                         'config values, call its API, consume its messages). The page also explains how each one behaves '
                         'differently. Folders or GitHub links; put this option last')
    ap.add_argument('--yes', action='store_true', help='allow Claude to read the repositories without asking')
    ap.add_argument('--out', metavar='DIR', help='output folder (default: ~/.code-explorer/out/<repo name>)')
    a = ap.parse_args()

    gh = None if os.path.isdir(a.repo) else parse_github(a.repo)
    if gh:
        a.pr, a.commit = a.pr or (gh['pr'] if not a.commit else None), a.commit or (gh['commit'] if not a.pr else None)
        folder = checkout(gh, DATA)
    elif os.path.isdir(a.repo):
        folder = os.path.abspath(a.repo)
    else:
        raise Problem(f'not a folder or a GitHub repository: {a.repo}')
    if a.uses and not (a.pr or a.commit):
        raise Problem('--uses needs --pr or --commit: it explains the effect of one change on other repositories')
    if a.pr:
        a.pr = a.pr.lstrip('#')
        if not a.pr.isdigit():
            raise Problem(f'--pr takes a number, not "{a.pr}"')

    info = describe(folder)
    out = os.path.abspath(a.out) if a.out else output_dir(DATA, folder, info)
    uses = []
    for spec in a.uses or []:
        u = dependent(spec, folder)
        if all(os.path.realpath(u['folder']) != os.path.realpath(x['folder']) for x in uses):
            uses.append(u)
    parse(folder, info, out, optional=bool(uses), no_code='the change is read from its diff')           # a config-only repo is fine when the point is its effect elsewhere

    change, paid = '', a.ai or bool(a.pr or a.commit)
    if paid:
        os.makedirs(os.path.join(out, 'ai', 'raw'), exist_ok=True)
        if a.pr or a.commit:
            change = fetch_change(folder, info, out, a.pr, a.commit)
    build_pages(folder, out, 'cached', change, uses)
    if paid:
        calls, others = plan(out, change, uses, a.ai)
        if calls:
            if not shutil.which('claude'):
                raise Problem(f'The map is ready: {out}/explorer.html\nThe AI part also needs the Claude Code CLI (`claude`), logged in.')
            reads = [(info['name'], folder)] + [(u['name'], u['folder']) for u in uses if u['folder'] in others]
            new = {os.path.realpath(f) for _, f in reads} - allowed_folders()
            names = ', '.join(n for n, f in reads if os.path.realpath(f) in new)
            if new and (a.yes or os.environ.get('CODE_EXPLORER_YES') == '1'):
                allow(new)
            elif new:
                print(f'\nClaude needs to read code from: {names}. It is asked once per repository.', flush=True)
                if not sys.stdin.isatty():
                    print(f'Nothing has been sent. Run again with --yes to allow it.\nThe map is ready: {out}/explorer.html')
                    raise SystemExit(NEEDS_YES)
                if input('Allow? [y/N] ').strip().lower() not in ('y', 'yes'):
                    print(f'Nothing was sent. The map is ready: {out}/explorer.html')
                    raise SystemExit(NEEDS_YES)
                allow(new)
            print(f'== asking Claude ({calls} call{"s" if calls > 1 else ""}; replies are saved, so an interrupted run continues '
                  'where it stopped)', flush=True)
            build_pages(folder, out, 'spend', change, uses, a.ai)
        else:
            print('Everything is up to date; nothing to ask Claude.')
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
