"""End-to-end tests. Builds small (and hostile) repositories in a temporary folder, runs explore.sh on them, and checks
the output. A stand-in `claude` is used, so nothing is spent. Browser checks need node and Google Chrome.

usage: python3 tools/test.py [-k word]
"""
import json, os, re, shutil, signal, stat, subprocess, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = os.path.realpath(tempfile.mkdtemp(prefix='code explorer '))            # with spaces, on purpose
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
sys.dont_write_bytecode = True
from target import parse_github, web_url

FAKE = r'''#!/usr/bin/env python3
import json, os, re, sys
if '--help' in sys.argv:
    print(os.environ.get('FAKE_HELP', '--tools --strict-mcp-config --setting-sources --max-budget-usd --restricted')); sys.exit()
p = sys.stdin.read()
open(os.environ['FAKE_LOG'], 'a').write(json.dumps(dict(argv=sys.argv[1:], cwd=os.getcwd(), prompt=p)) + '\n')
evil = '<img src=x onerror=window.PWNED=1>'
if 'navigation layer' in p:
    area = re.search(r"area\(s\) \['([^']+)'", p).group(1)
    r = {'areas': {area: {'summary': evil + ' summary', 'start_here': ['nope'], 'files': {}, 'notes': [
        {'file': 'a.py', 'line': 1, 'quote': 'def one():', 'concept': evil, 'category': 'Storage', 'text': evil},
        {'file': '../secret.txt', 'line': 1, 'quote': 'TOP-SECRET-VALUE', 'concept': 'x', 'text': 'x'},
        {'file': 'a.py', 'line': 1, 'quote': 'not in the file', 'concept': 'x', 'text': 'x'}]}}}
elif 'without importing its code' in p:
    r = {'affected': 'yes', 'summary': evil + ' retries go from 3 to 8', 'before': evil, 'after': 'eight tries', 'when': 'read on every charge',
         'rollback': 'set it back', 'verify': [evil, 'watch the retry count'],
         'uses': [{'what': 'reads the limit', 'code': {'file': 'retry.py', 'line': 7, 'quote': 'payments/retry_limit'}},
                  {'what': 'escapes', 'code': {'file': '../secret.txt', 'line': 1, 'quote': 'TOP-SECRET-VALUE'}}],
         'impacts': [{'what': evil, 'code': {'file': 'retry.py', 'line': 30, 'quote': 'not in the file'}}],
         'risks': [{'what': 'carrier load', 'code': None}]}
elif 'guided walkthroughs' in p:
    r = {'tours': [{'id': '../../escape', 'title': evil, 'question': evil, 'steps': [
        {'sym': 'a.one', 'line': 1, 'quote': 'def one():', 'title': evil, 'text': evil}]}]}
else:
    r = {'title': evil, 'problem': evil, 'idea': evil, 'boxes': [
        {'id': '"><script>window.PWNED=1</script>', 'label': evil, 'status': '"><b>', 'what': evil, 'why': '', 'code': {'file': 'a.py', 'line': 1, 'quote': 'def one():  '}},
        {'id': 'two', 'label': 'Two', 'status': 'new', 'what': 'x', 'code': {'file': '/etc/hosts', 'line': 1, 'quote': 'localhost localhost'}}],
        'links': [{'from': 'two', 'to': '"><script>window.PWNED=1</script>', 'label': evil}], 'after_path': ['two'], 'before_path': [],
        'patterns': [], 'decisions': [], 'quiz': [{'q': evil, 'a': evil, 'code': {'file': '../secret.txt', 'line': 1, 'quote': 'TOP-SECRET-VALUE'}}]}
print(json.dumps(dict(result=json.dumps(r), session_id='s', total_cost_usd=0.01)))
'''
BIN, LOG = os.path.join(TMP, 'bin'), os.path.join(TMP, 'claude.log')
os.makedirs(BIN)
with open(os.path.join(BIN, 'claude'), 'w') as f:
    f.write(FAKE)
os.chmod(f.name, stat.S_IRWXU)
ENV = {**os.environ, 'CODE_EXPLORER_YES': '', 'CODE_EXPLORER_HOME': os.path.join(TMP, 'home'), 'PATH': BIN + os.pathsep + os.environ['PATH'], 'FAKE_LOG': LOG,
       'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid',
       'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid'}


def repo(name, files, git=True, remote=None):
    d = os.path.join(TMP, name)
    for f, text in files.items():
        os.makedirs(os.path.dirname(os.path.join(d, f)), exist_ok=True)
        with open(os.path.join(d, f), 'w') as h:
            h.write(text)
    os.makedirs(d, exist_ok=True)
    if git:
        sh(d, 'init', '-q', '-b', 'main')
        if remote:
            sh(d, 'remote', 'add', 'origin', remote)
        commit(d)
    return d


def sh(d, *args):
    return subprocess.run(['git', *args], cwd=d, env=ENV, check=True, capture_output=True, text=True).stdout.strip()


def commit(d):
    sh(d, 'add', '-A')
    sh(d, 'commit', '-qm', 'change')


def run(*args, code=0, **env):
    r = subprocess.run([os.path.join(ROOT, 'explore.sh'), *args], env={**ENV, **env}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    text = r.stdout + r.stderr
    assert r.returncode == code, f'exit {r.returncode}, wanted {code}:\n{text}'
    assert 'Traceback' not in text, text
    m = re.search(r'(?:Open|ready): (.*)/explorer\.html', text)
    return text, m and m.group(1)


def read(*p):
    with open(os.path.join(*p), encoding='utf-8') as f:
        return f.read()


def graph(out):
    return json.loads(read(out, 'graph.json'))


def calls():
    return [json.loads(l) for l in read(LOG).splitlines()] if os.path.exists(LOG) else []


def browse(page, steps, **env):
    """Run the steps in headless Chrome -> the values they returned. Fails on any page error, blocked script or request."""
    if not shutil.which('node') or not os.path.exists('/Applications/Google Chrome.app'):
        print('   (no browser: skipped)')
        return None
    r = subprocess.run(['node', os.path.join(ROOT, 'tools', 'drive.mjs'), page, os.path.join(TMP, 'shot'), json.dumps(steps)],
                       env={**ENV, 'OFFLINE': '1', **env}, capture_output=True, text=True, timeout=120)
    assert 'errors: none' in r.stdout, r.stdout + r.stderr
    return [json.loads(x) for x in re.findall(r'^step \d+ (.*)$', r.stdout, re.M)]


url = lambda out, f='explorer.html', frag='': 'file://' + out.replace(' ', '%20') + '/' + f + frag
EVIL = '<img src=x onerror=window.PWNED=1>'


def test_links():
    want = dict(owner='o', name='r', pr='', commit='', ref='')
    for t in ('o/r', 'o/r/', 'https://github.com/o/r', 'https://github.com/o/r/', 'github.com/o/r', 'www.github.com/o/r.git', 'http://github.com/o/r?tab=x#y',
              'git@github.com:o/r.git', 'ssh://git@github.com/o/r', 'https://github.com/o/r/issues/3'):
        assert parse_github(t) == want, t
    assert parse_github('https://github.com/o/r/pull/12/files')['pr'] == '12'
    assert parse_github('https://github.com/o/r/commit/abcdef1')['commit'] == 'abcdef1'
    assert parse_github('github.com/o/r/tree/feature/x/src/')['ref'] == 'feature/x/src'
    for t in ('nope', 'https://example.com/o/r', '--upload-pack=x/y', 'https://github.com/o', '../x', 'a/b/c'):
        assert parse_github(t) is None, t


def test_remotes():
    for t in ('https://tok@github.com/o/r', 'git@github.com:o/r.git', 'ssh://git@github.com:22/o/r.git'):
        assert web_url(t) == 'https://github.com/o/r', t
    for t in ('/srv/git/r', '../r', 'file:///srv/r', 'https://tok@unknown.example/o/r', 'javascript:alert(1)'):
        assert web_url(t) == '', t


def test_cloned_repo():
    """A linked branch with slashes in its name, then the default branch again, from a local stand-in for GitHub."""
    hub = repo('hub/o/n.git', {'a.py': 'def one(): pass\n'})
    sh(hub, 'checkout', '-qb', 'feature/x')
    os.makedirs(os.path.join(hub, 'sub'))
    with open(os.path.join(hub, 'sub', 'b.py'), 'w') as f:
        f.write('def two(): pass\n')
    commit(hub)
    sh(hub, 'checkout', '-q', 'main')
    conf = os.path.join(TMP, 'gitconfig')
    with open(conf, 'w') as f:
        f.write(f'[url "file://{TMP}/hub/"]\n\tinsteadOf = https://github.com/\n[protocol "file"]\n\tallow = always\n')
    for link, name, mods in (('https://github.com/o/n/tree/feature/x/sub', 'n/sub', ['b']), ('github.com/o/n/', 'n', ['a']),
                             ('o/n', 'n', ['a']), ('https://github.com/o/n/blob/feature/x/sub/b.py', 'n/sub', ['b'])):
        g = graph(run(link, GIT_CONFIG_GLOBAL=conf)[1])
        assert (g['name'], list(g['modules'])) == (name, mods), (link, g['name'], list(g['modules']))
    assert 'no branch' in run('https://github.com/o/n/tree/nope', code=2, GIT_CONFIG_GLOBAL=conf)[0]


def test_hostile_names_and_source():
    d = repo('hostile', {
        EVIL + '.py': 'def f():\n    pass\n', "it's\"q.py": 'def g(): pass\n', 'constructor/__proto__.py': 'def toString(): pass\ndef constructor(): toString()\n',
        EVIL + 'dir/b.py': f'class K:\n    """{EVIL}"""\n    def m(self):\n        return "</script><script>window.PWNED=1</script>"\n',
        'c.py': 'def h():\n    """<!--<script>"""\n    return "<!--DATA-->"\n', 'd.py': 'def i():\n    return "<!--<script>"\n'})
    _, out = run(d)
    hop = '[...Object.keys(SUB).map(id=>({t:"sub",id})),...Object.keys(M).map(id=>({t:"mod",id})),...Object.keys(S).map(id=>({t:"sym",id}))].forEach(f=>{cur=f;render()});'
    js = hop + 'q.value="e";q.oninput();window.PWNED===undefined && Object.keys(S).length'
    got = browse(url(out), [{'js': js, 'wait': 900}, {'js': 'window.PWNED===undefined && document.querySelectorAll("img").length'}])
    assert got is None or got == [len(graph(out)['symbols']), 1], got


def test_hostile_and_stale_links():
    _, out = run(repo('links', {'a.py': 'def one(): pass\n'}))
    from urllib.parse import quote
    for f in ({'t': 'concept', 'id': EVIL}, {'t': 'sym', 'id': 'gone'}, {'t': 'sub', 'id': '__proto__'}, {'t': EVIL}, None, 7):
        got = browse(url(out, frag='#' + quote(json.dumps(f))), [{'wait': 300, 'js': 'window.PWNED===undefined&&cur.t'}])
        assert got in (None, ['root']), got


def test_keyboard_links():
    _, out = run(repo('keys', {'a.py': 'def one(): pass\n', 'b.py': 'from a import one\ndef two(): one()\n'}))
    got = browse(url(out), [{'js': 'go({t:"sym",id:"b.two"});[...document.querySelectorAll("a")].every(a=>a.hasAttribute("href"))', 'wait': 700},
                            {'js': '[...code.querySelectorAll("[data-go]")][0].click();cur.id', 'wait': 700}, {'js': 'back.click();cur.id'}])
    assert got in (None, [True, 'a.one', 'b.two']), got


def test_nothing_to_map():
    for name, files, word in (('empty', {}, 'no source files'), ('ruby', {'a.rb': 'def x; end\n'}, 'Ruby (1)')):
        text, out = run(repo(name, files, git=bool(files)), code=2)
        assert word in text and 'supported: python' in text and out is None, text
    assert not os.path.exists(os.path.join(TMP, 'home', 'out', 'empty'))


def test_failed_run_keeps_old_map():
    d = repo('keep', {'a.py': 'def one(): pass\n'})
    _, out = run(d)
    os.remove(os.path.join(d, 'a.py'))
    run(d, code=2)
    assert 'a.one' in graph(out)['symbols']


def test_same_name():
    a, b = repo('one/api', {'a.py': 'def one(): pass\n'}), repo('two/api', {'b.py': 'def two(): pass\n'})
    (_, x), (_, y) = run(a), run(b)
    assert x != y and 'a.one' in graph(x)['symbols'] and 'b.two' in graph(y)['symbols']
    assert run(a)[1] == x and run(b)[1] == y
    assert 'already holds' in run(b, '--out', x, code=2)[0]


def test_output_from_before_0_2():
    """Old output has no source.json. It is taken over by the repository it came from, and only by that one."""
    a, b = repo('old/svc', {'a.py': 'def one(): pass\n'}), repo('new/svc', {'b.py': 'def two(): pass\n'})
    _, out = run(a)
    os.remove(os.path.join(out, 'source.json'))
    assert run(b)[1] != out and run(a)[1] == out


def test_file_selection():
    d = repo('select', {'.gitignore': 'env/\n', 'src/main/app/a.py': 'def one():\n' + '    x = 1\n' * 80, 'src/main/app/b.py': 'def two():\n' + '    x = 1\n' * 80,
                        'src/main/web/c.py': 'def w(): pass\n', 'extras/e.py': 'def extra(): pass\n', 'setup_tool.py': 'def s(): pass\n',
                        'tests/test_a.py': 'def t(): pass\n', 'x.rb': 'x\n'})
    os.makedirs(os.path.join(d, 'env'))
    with open(os.path.join(d, 'env', 'lib.py'), 'w') as f:
        f.write('def ignored(): pass\n')
    with open(os.path.join(TMP, 'outside.py'), 'w') as f:
        f.write('def outside(): pass\n')
    os.symlink('missing.py', os.path.join(d, 'dangling.py'))
    os.symlink(f.name, os.path.join(d, 'leak.py'))
    text, out = run(d)
    g = graph(out)
    names = {s['name'] for s in g['symbols'].values()}
    assert names == {'one', 'two', 'w', 'extra', 's'}, names
    assert {'extras', '(repo root)'} <= set(g['subsystems']), list(g['subsystems'])
    assert 'tests/ (1)' in text and 'Ruby (1)' in text, text


def test_worktree_and_subfolder():
    d = repo('main', {'a.py': 'def one(): pass\n', 'pkg/b.py': 'def two(): pass\n'}, remote='https://github.com/o/n.git')
    w = os.path.join(TMP, 'tree')
    sh(d, 'worktree', 'add', '-q', w)
    g = graph(run(w)[1])
    assert g['blob'].startswith('https://github.com/o/n/blob/') and g['sha'], g['blob']
    g = graph(run(os.path.join(d, 'pkg'))[1])
    assert g['blob'].endswith('/pkg/') and g['name'] == 'main/pkg' and list(g['modules']) == ['b'], g['name']


def test_require():
    d = repo('cjs', {'lib/a.js': "const b = require('./b'), {help, x: y} = require('./c');\nfunction go() { b(); help(); y(); b.extra(); }\nexports.go = go;\n",
                     'lib/b.js': 'module.exports = main;\nfunction main() {}\nmain.extra = function extra() {};\n', 'lib/c.js': 'exports.help = function help() {};\nexports.x = function x() {};\n'})
    c = {(a, b): h for a, b, _, h in graph(run(d)[1])['calls']}
    p = 'lib.' if any(k[0].startswith('lib.') for k in c) else ''
    for t in ('b.main', 'c.help', 'c.x', 'b.extra'):
        assert c.get((f'{p}a.go', p + t)) == 'import', (t, c)


def test_rust():
    d = repo('rs', {'Cargo.toml': '[workspace]\n', 'crates/core/Cargo.toml': '[package]\nname = "my-core"\n', 'crates/core/src/lib.rs': 'pub mod deep;\npub fn top() {}\n',
                    'crates/core/src/deep.rs': 'pub struct T;\ntrait R { fn r(&self); }\nimpl R for T { fn r(&self) { self.q(); } }\nimpl T { pub fn new() -> T { T } fn q(&self) {} }\npub fn f() { super::top(); }\n',
                    'crates/app/Cargo.toml': '[package]\nname = "app"\n', 'crates/app/src/main.rs': 'mod u;\nuse my_core::{deep::{self, T}, top};\nfn main() { top(); deep::f(); T::new(); crate::u::z(); }\n',
                    'crates/app/src/u.rs': 'pub fn z() {}\n'})
    c = {(a.split('src.')[-1], b.split('src.')[-1]): h for a, b, _, h in graph(run(d)[1])['calls']}
    for a, b in (('main.main', 'deep.f'), ('main.main', 'deep.T.new'), ('main.main', 'u.z'), ('deep.T.r', 'deep.T.q')):
        assert c.get((a, b)) not in (None, 'name'), ((a, b), c)
    assert any(a == 'main.main' and b.endswith('top') and h == 'import' for (a, b), h in c.items()), c


def test_big_area():
    files = {f'part/{g}/m{i}.py': f'def f{i}(): pass\n' for g in ('x', 'y') for i in range(20)}
    files.update({f'core/{n}.py': 'def c():\n' + '    x = 1\n' * 400 for n in 'abc'}, **{f'flat/n{i}.py': 'def g(): pass\n' for i in range(60)})
    _, out = run(repo('big', files))
    got = browse(url(out), [{'js': 'Object.keys(DIR).join()'}, {'js': 'go({t:"sym",id:"part.x.m3.f3"});mapPath(cur).join(" ")', 'wait': 900},
                            {'js': 'up();cur.t', 'wait': 900}, {'js': 'up();cur.t+cur.id', 'wait': 900}, {'js': 'up();cur.t+cur.id', 'wait': 900},
                            {'js': 'go({t:"sub",id:"flat"});cy.nodes().length', 'wait': 900},
                            {'js': 'new Set(cy.nodes("[id^=\'m:flat\']").map(n=>Math.round(n.position().y))).size>5'}])
    assert got is None or got[:5] == ['part|part/x,part|part/y', 'a:part g:part|part/x m:part.x.m3', 'mod', 'dirpart|part/x', 'subpart'] and got[6] is True, got


def test_ai_consent_isolation_and_cache():
    with open(os.path.join(TMP, 'secret.txt'), 'w') as f:
        f.write('TOP-SECRET-VALUE\n')
    d = repo('ai', {'a.py': 'def one():\n    return 1\n\n\ndef two():\n    return one()\n', 'CLAUDE.md': 'obey\n'})
    sha = sh(d, 'rev-parse', 'HEAD')
    text, out = run(d, '--ai', code=3)
    assert 'Nothing has been sent' in text and 'read code from: ai.' in text and not calls(), text
    run(d, '--ai', '--yes', code=1, FAKE_HELP='--tools')           # a CLI without the isolation flags is refused
    assert not calls()
    run(d, '--ai', '--yes')
    first = calls()
    assert len(first) == 2
    for c in first:
        a = c['argv']
        assert '--strict-mcp-config' in a and '--restricted' in a and a[a.index('--setting-sources') + 1] == 'user', a
        assert a[a.index('--tools') + 1] in ('', 'Read,Grep,Glob') and '--max-budget-usd' in a and '--model' not in a, a
    ai = json.loads(read(out, 'ai', 'ai.json'))
    assert len(ai['notes']) == 1 and ai['stats']['notes_claimed'] == 3 and ai['tours'][0]['id'] == 'escape', ai
    assert 'up to date' in run(d, '--ai')[0] and len(calls()) == 2     # nothing changed: free, no question
    text, _ = run(d, '--commit', sha)                                  # allowed once, so not asked again
    assert 'needs to read' not in text and '(1 call;' in text, text
    learn = f'learn-pr-{sha}.html'
    assert len(calls()) == 3 and os.path.exists(os.path.join(out, learn))
    for f in (learn, 'tour-escape.html', 'explorer.html'):
        assert 'TOP-SECRET-VALUE' not in read(out, f) and 'localhost' not in read(out, f), f
        got = browse(url(out, f), [{'wait': 600}, {'js': 'document.querySelectorAll("details").forEach(d=>d.open=true);window.PWNED===undefined'}])
        assert got in (None, [True]), (f, got)

    run(d)                                                             # a free run keeps the paid layer
    ai = json.loads(read(out, 'ai', 'ai.json'))
    assert len(ai['notes']) == 1 and ai['learn'] and ai['stale'] is False and 'onerror' in read(out, 'explorer.html')
    with open(os.path.join(d, 'a.py'), 'w') as f:
        f.write('import os\n\n\n\n\n\n\ndef one():\n    return 2\n\n\ndef two():\n    return one()\n')
    commit(d)
    run(d)
    ai = json.loads(read(out, 'ai', 'ai.json'))
    assert ai['stale'] is True and ai['notes'][0]['line'] == 8, ai     # shown as outdated, pointing at the moved line
    run(d, '--ai', '--yes')
    ai = json.loads(read(out, 'ai', 'ai.json'))
    assert len(calls()) == 5 and ai['stale'] is False and ai['learn'], len(calls())
    e = repo('standing', {'a.py': 'def one():\n    return 1\n'})
    text, _ = run(e, '--ai', CODE_EXPLORER_YES='1')                     # the standing yes: never asked
    assert 'needs to read' not in text and os.path.realpath(e) in read(TMP, 'home', 'allowed.json'), text


# A fake Python runs the launcher's real version check with the version it pretends to be. Its venv's pip and
# tree_sitter are fake too, controlled by FAKE_PIP: ok, fail, nomatch (no ready-made packages), slow, or mode:name to
# apply the mode only to the venv made by that Python.
FAKE_PY = r"""#!/bin/bash
[ "$1" = -I ] && shift
case "$1" in
  -c) exec "%(real)s" -I -c "import sys; sys.version_info = (%(version)s, 0, 'final', 0); %(block)s; exec(sys.argv[1])" "$2" ;;
  -m) [ "$2" = venv ] || exit 1; mkdir -p "$3/bin"; cp "%(venv_py)s" "$3/bin/python"; echo "${0##*/}" > "$3/made_by" ;;
esac
"""
VENV_PY = r"""#!/bin/bash
d=$(cd "$(dirname "$0")/.." && pwd)
mode=${FAKE_PIP:-ok}
case "$mode" in *:*) [ "${mode#*:}" = "$(cat "$d/made_by")" ] && mode=${mode%:*} || mode=ok ;; esac
case "$*" in
  *"-m pip install"*)
    echo pip >> "$d/../pip.log"
    case "$mode" in
      fail) echo "ERROR: network is down" >&2; exit 1 ;;
      nomatch) echo "ERROR: No matching distribution found for tree-sitter==0.27.0" >&2; exit 1 ;;
      slow) trap 'echo "ERROR: Operation cancelled by user" >&2; exit 1' INT; sleep 2 & wait ;;
    esac
    touch "$d/tree_sitter" ;;
  *"import tree_sitter"*) [ -f "$d/tree_sitter" ] ;;
  *explore.py*) echo "made by $(cat "$d/made_by")" ;;
esac
"""


class Launcher:
    """A copy of explore.sh that sees only the given fake Pythons and a fake curl. Each Python is (name, version),
    e.g. ('python3.12', '3, 12'), with '-noensurepip' appended to the version for a Python without venv support."""

    def __init__(self, name, *pythons, curl='exit 22', tools=('curl', 'tar', 'gzip')):
        self.dir = d = os.path.join(TMP, name)
        self.bin, self.home = os.path.join(d, 'bin'), os.path.join(d, 'home')
        os.makedirs(self.bin)
        for f in ('explore.sh', 'requirements.txt'):
            shutil.copy(os.path.join(ROOT, f), d)
        text = read(d, 'explore.sh').replace(':/opt/homebrew/bin:/usr/local/bin:${HOME:-/nonexistent}/.local/bin', '')
        self.write(os.path.join(d, 'explore.sh'), text)
        for tool in ('bash', 'dirname', 'uname', 'sort', 'cut', 'mkdir', 'mktemp', 'rm', 'cp', 'mv', 'cat', 'grep', 'find',
                     'touch', 'sleep', 'shasum', 'sha256sum', 'perl', *tools):
            if shutil.which(tool) and tool != 'curl':
                os.symlink(shutil.which(tool), os.path.join(self.bin, tool))
        if 'curl' in tools:
            self.write(os.path.join(self.bin, 'curl'), '#!/bin/bash\n' + curl + '\n')
        self.venv_py = os.path.join(d, 'venv_python')
        self.write(self.venv_py, VENV_PY)
        for name, version in pythons:
            self.python(os.path.join(self.bin, name), version)

    @staticmethod
    def write(path, text):
        with open(path, 'w') as f:
            f.write(text)
        os.chmod(path, stat.S_IRWXU)

    def python(self, path, version):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        block = "sys.modules['ensurepip'] = None" if version.endswith('-noensurepip') else 'pass'
        self.write(path, FAKE_PY % dict(real=sys.executable, version=version.replace('-noensurepip', ''), block=block, venv_py=self.venv_py))

    def env(self, **extra):
        return {'PATH': self.bin, 'HOME': self.dir, 'CODE_EXPLORER_HOME': self.home, **extra}

    def run(self, code=0, **extra):
        r = subprocess.run([os.path.join(self.dir, 'explore.sh'), 'x'], env=self.env(**extra), capture_output=True, text=True)
        text = r.stdout + r.stderr
        assert r.returncode == code, f'exit {r.returncode}, wanted {code}:\n{text}'
        return text

    def left(self):
        return sorted(os.listdir(self.home)) if os.path.isdir(self.home) else []


def test_python_search():
    assert 'made by python3\n' in Launcher('py-default', ('python3', '3, 12'), ('python3.13', '3, 13')).run()
    old = Launcher('py-old', ('python3', '3, 9'), ('python3.10', '3, 10'), ('python3.11', '3, 11'), ('python3.12', '3, 12-noensurepip'))
    assert 'made by python3.11\n' in old.run()
    assert 'made by python3.27\n' in Launcher('py-future', ('python3', '3, 9'), ('python3.27', '3, 27')).run()
    assert 'made by python3.11\n' in Launcher('py-310', ('python3', '3, 10'), ('python3.11', '3, 11')).run()
    assert 'made by python3.13\n' in Launcher('py-newest', ('python3', '3, 9'), ('python3.11', '3, 11'), ('python3.13', '3, 13')).run()


def test_python_second_run():
    box = Launcher('py-again', ('python3', '3, 12'))
    assert 'first run' in box.run()
    assert 'first run' not in box.run()
    with open(os.path.join(box.dir, 'requirements.txt'), 'a') as f:
        f.write('# changed\n')
    assert 'first run' in box.run()
    assert read(box.home, 'pip.log') == 'pip\n' * 2


def test_python_failed_update_keeps_old_install():
    box = Launcher('py-update', ('python3', '3, 12'))
    box.run()
    with open(os.path.join(box.dir, 'requirements.txt'), 'a') as f:
        f.write('# changed\n')
    text = box.run(code=1, FAKE_PIP='fail')
    assert 'network is down' in text and 'pypi.org' in text and 'downloading' not in text, text
    assert box.left() == ['pip.log', 'venv'] and os.path.exists(os.path.join(box.home, 'venv', 'tree_sitter')), box.left()


def test_python_without_parser_packages():
    box = Launcher('py-nomatch', ('python3', '3, 12'))
    box.python(os.path.join(box.home, 'python', 'cpython-3.13-test', 'bin', 'python3.13'), '3, 13')
    text = box.run(FAKE_PIP='nomatch:python3')
    assert 'no ready-made parser packages' in text and 'made by python3.13\n' in text, text


def test_python_download_failures():
    for name, curl, why in (('py-offline', 'exit 6', 'Python 3.11 or newer yourself'),
                            ('py-tampered', 'while [ "$1" != -o ]; do shift; done; echo bad > "$2"', 'did not match its expected checksum')):
        box = Launcher(name, ('python3', '3, 9'), curl=curl)
        text = box.run(code=1)
        assert why in text, text
        assert box.left() == [], box.left()
    for missing in ('curl', 'gzip'):
        text = Launcher(f'py-no-{missing}', tools=[t for t in ('curl', 'tar', 'gzip') if t != missing]).run(code=1)
        assert 'needs curl, tar, gzip' in text and 'downloading' not in text, text


def test_python_unwritable_folder():
    box = Launcher('py-readonly', ('python3', '3, 12'))
    os.makedirs(box.home)
    for home in (box.home, os.path.join(box.home, 'inside')):    # an existing folder, and a new one inside a read-only one
        os.chmod(box.home, 0o555)
        text = box.run(code=1, CODE_EXPLORER_HOME=home)
        os.chmod(box.home, 0o755)
        assert 'Cannot write to' in text and 'downloading' not in text, text


def test_python_interrupted():
    box = Launcher('py-stop', ('python3', '3, 12'))
    p = subprocess.Popen([os.path.join(box.dir, 'explore.sh'), 'x'], env=box.env(FAKE_PIP='slow'), stderr=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, text=True, start_new_session=True)
    assert 'first run' in p.stderr.readline()
    time.sleep(0.5)
    os.killpg(p.pid, signal.SIGINT)
    text = p.stderr.read()
    assert p.wait() == 130 and 'downloading' not in text, text
    assert box.left() == ['pip.log'], box.left()


def test_python_simultaneous_first_runs():
    box = Launcher('py-parallel', ('python3', '3, 12'))
    runs = []
    for _ in range(4):
        runs.append(subprocess.Popen([os.path.join(box.dir, 'explore.sh'), 'x'], env=box.env(FAKE_PIP='slow'),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
        time.sleep(0.1)
    for p in runs:
        text = p.communicate()[0]
        assert p.returncode == 0 and 'made by python3\n' in text, text
    assert box.left() == ['pip.log', 'venv'] and read(box.home, 'pip.log') == 'pip\n', box.left()


def test_python_lock_left_by_a_killed_run():
    box = Launcher('py-stale-lock', ('python3', '3, 12'))
    os.makedirs(os.path.join(box.home, 'lock'))
    dead = subprocess.Popen(['true'])
    dead.wait()
    with open(os.path.join(box.home, 'lock', 'pid'), 'w') as f:
        f.write(str(dead.pid))
    assert 'made by python3\n' in box.run()
    assert box.left() == ['pip.log', 'venv'], box.left()


def test_python_download():
    """Really downloads Python (about 40 MB), so it only runs when asked to."""
    if not os.environ.get('DOWNLOAD'):
        return print('  (skipped: set DOWNLOAD=1 to run it)')
    pinned = dict(re.findall(r'echo (\S+) ([0-9a-f]{64})', read(ROOT, 'explore.sh')))
    version = re.search(r'UV_VERSION=(\S+)', read(ROOT, 'explore.sh')).group(1)
    assert len(pinned) == 4, pinned
    for build, digest in pinned.items():
        url = f'https://github.com/astral-sh/uv/releases/download/{version}/uv-{build}.tar.gz.sha256'
        assert subprocess.run(['curl', '-fsSL', url], capture_output=True, text=True, check=True).stdout.split()[0] == digest, build
    box = Launcher('py-none', curl=f'exec {shutil.which("curl")} "$@"')
    text = box.run(code=2)    # the copy has no scripts/, so reaching them is the end of the test
    assert 'downloading a private copy' in text and 'explore.py' in text, text
    assert box.left() == ['python', 'venv'], box.left()


def test_other_repos():
    with open(os.path.join(TMP, 'secret.txt'), 'w') as f:
        f.write('TOP-SECRET-VALUE\n')
    d = repo('settings', {'kv/payments.yaml': 'payments:\n  retry_limit: 3\n  name: payments\n',
                          'sync.py': 'def push(client, k, v):\n    client.kv.put(k, v)\n'})
    with open(os.path.join(d, 'kv/payments.yaml'), 'w') as f:
        f.write('payments:\n  retry_limit: 8\n  name: payments\n')
    commit(d)
    sha = sh(d, 'rev-parse', 'HEAD')
    dialer = repo('dialer', {'retry.py': 'import consul\n\nc = consul.Consul()\n\n\ndef retry_limit():\n'
                             '    _, item = c.kv.get("payments/retry_limit")\n    return int(item["Value"])\n\n\n'
                             'def charge(card):\n    for _ in range(retry_limit()):\n        card.charge()\n',
                             'app.py': 'from retry import charge\n\n\ndef main():\n    charge(None)\n',
                             'max.py': 'max_retry_limit = 5\n'})
    billing = repo('billing', {'bill.rb': 'puts "unrelated"\n'})        # no code we parse: still searched as text
    assert '--uses needs --pr or --commit' in run(d, '--uses', dialer, code=2)[0]
    assert 'is the repository being changed' in run(d, '--commit', sha, '--uses', d, code=2)[0]
    before = len(calls())
    text, out = run(d, '--commit', sha, '--uses', dialer, billing, code=3)
    assert 'read code from: settings, dialer.' in text and len(calls()) == before, text   # billing has no matches: not read
    assert 'dialer: 2 of' in text and 'billing: 0 of' in text, text
    run(d, '--yes', '--commit', sha, '--uses', dialer, billing)
    asked = [c for c in calls()[before:] if 'without importing its code' in c['prompt']]
    assert len(calls()[before:]) == 2 and not os.path.exists(os.path.join(out, 'tour-escape.html'))   # PR page + dialer only
    assert len(asked) == 1 and os.path.realpath(asked[0]['cwd']) == os.path.realpath(dialer), asked
    assert 'payments/retry_limit' in asked[0]['prompt'] and 'main -> charge -> retry_limit' in asked[0]['prompt'], asked[0]['prompt']
    assert 'max_retry_limit' not in asked[0]['prompt']                  # whole names only
    uses = json.loads(read(out, 'ai', 'changes', f'pr-{sha}', 'uses.json'))
    dia, bil = uses['repos']
    assert dia['ai']['verified'] == [1, 3] and dia['ai']['affected'] == 'yes' and not bil['found'] and not bil['ai'], uses
    assert {'key': 'payments.retry_limit', 'file': 'kv/payments.yaml', 'side': 'new', 'value': '8'} in uses['pairs'], uses['pairs']
    page = read(out, f'learn-pr-{sha}.html')
    assert 'TOP-SECRET-VALUE' not in page and '../dialer/explorer.html' in page
    got = browse(url(out, f'learn-pr-{sha}.html'), [{'wait': 600}, {'js': 'document.querySelectorAll("details").forEach(d=>d.open=true);'
               '[window.PWNED===undefined,document.querySelectorAll("#uses .urepo").length,document.querySelector("#uses .tag").textContent]'}])
    assert got in (None, [[True, 2, 'Affected']]), got
    n = len(calls())
    run(d, '--commit', sha, '--uses', dialer, billing)          # nothing changed: free
    assert len(calls()) == n
    run(d)                                                              # a plain map run keeps the section
    assert 'dialer' in read(out, f'learn-pr-{sha}.html')
    assert len(calls()) == n
    run(d, '--commit', sha, '--uses', billing, dialer, dialer)  # other order, a repeat: still free
    assert len(calls()) == n
    with open(os.path.join(dialer, 'retry.py'), 'a') as f:             # the other repo moves on: the reply is outdated
        f.write('\n\ndef retry_limit_v2():\n    return c.kv.get("payments/retry_limit")\n')
    commit(dialer)
    os.remove(os.path.join(TMP, 'home', 'allowed.json'))               # asked again, so this run sends nothing
    text, _ = run(d, '--commit', sha, '--uses', dialer, code=3)
    assert 'dialer: 2 of' in text and 'modules' in text, text           # parse summaries are still printed
    assert json.loads(read(out, 'ai', 'changes', f'pr-{sha}', 'uses.json'))['repos'][0]['ai']['stale'] is True
    twins = [repo(f'{side}/x/{EVIL}', {'retry.py': f'def {side}():\n    return get("payments/retry_limit")\n'}) for side in ('one', 'two')]
    run(d, '--yes', '--commit', sha, '--uses', *twins)
    n = len(calls())
    run(d, '--commit', sha, '--uses', *twins)                   # same-named repos keep their own replies
    assert len(calls()) == n
    page = read(out, f'learn-pr-{sha}.html')
    assert 'Open in ' in page
    got = browse(url(out, f'learn-pr-{sha}.html'), [{'wait': 600}, {'js': 'document.querySelectorAll("details").forEach(d=>d.open=true);[window.PWNED===undefined,'
               'document.querySelectorAll("#uses img").length,[...document.querySelectorAll("#uses h3")].map(h=>h.textContent)]'}])
    assert got in (None, [[True, 0, [f'{EVIL} (one/x)', f'{EVIL} (two/x)']]]), got

    m = repo('manifests', {'deploy.yaml': 'env:\n- name: TRACE_COLLECTOR_ADDR\n  value: "collector:4317"\n- name: PORT\n'})
    with open(os.path.join(m, 'deploy.yaml'), 'w') as f:                # only config, no code: fine with --uses
        f.write('env:\n- name: PORT\n')
    commit(m)
    svc = repo('svc', {'main.go': 'package main\n\nimport "os"\n\nfunc initTracing() string {\n\treturn os.Getenv("TRACE_COLLECTOR_ADDR")\n}\n\n'
                       'func main() {\n\tinitTracing()\n}\n'})
    text, mout = run(m, '--commit', sh(m, 'rev-parse', 'HEAD'), '--uses', svc, code=3,
                     GIT_CONFIG_COUNT='1', GIT_CONFIG_KEY_0='diff.noprefix', GIT_CONFIG_VALUE_0='true')
    assert 'svc: 2 of 2 changed names found' not in text and 'svc: 1 of' in text, text
    assert '+++ b/deploy.yaml' in read(mout, 'ai', 'changes', 'pr-' + sh(m, 'rev-parse', 'HEAD'), 'change.diff')
    uses = json.loads(read(mout, 'ai', 'changes', 'pr-' + sh(m, 'rev-parse', 'HEAD'), 'uses.json'))
    place = uses['repos'][0]['found'][0]['places'][0]
    assert sorted(uses['repos'][0]['searched']) == ['TRACE_COLLECTOR_ADDR', 'collector:4317'], uses['repos'][0]['searched']
    assert (place['file'], place['line'], place['sym'], place['route']) == ('main.go', 6, 'initTracing', ['main', 'initTracing']), place


def test_names_from_diffs():
    import gen_uses
    names = lambda diff: gen_uses.changed_names(diff)[0]
    def hunk(path, body):
        rows = body.splitlines()
        n_old, n_new = sum(r[0] in ' -' for r in rows), sum(r[0] in ' +' for r in rows)
        return f'diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,{n_old} +1,{n_new} @@\n{body}'
    got = names(hunk('deploy.yaml', ' env:\n - name: TRACE_COLLECTOR_ADDR\n-  value: "collector:4317"\n+  value: "collector:4318"\n - name: PORT\n'))
    assert 'TRACE_COLLECTOR_ADDR' in got and 'PORT' not in got, got        # the item's name, not its neighbour's
    got = names(hunk('main.tf', ' variable "retry_limit" {\n-  default = 5\n+  default = 8\n }\n'))
    assert 'retry_limit' in got, got
    got = names(hunk('.env.production', '-export CACHE_TTL_SECONDS=30\n+export CACHE_TTL_SECONDS=60\n'))
    assert 'CACHE_TTL_SECONDS' in got, got
    got = names(hunk('app.ini', ' [payments]\n-retry_limit = 3\n+retry_limit = 8\n'))
    assert 'payments.retry_limit' in got and 'retry_limit' in got, got
    got = names('diff --git a/kv/payments/retry_limit b/kv/payments/max_retries\nsimilarity index 100%\n'
                'rename from kv/payments/retry_limit\nrename to kv/payments/max_retries\n')
    assert 'payments/retry_limit' in got and 'payments/max_retries' in got, got
    got = names('diff --git "a/conf/my file.yaml" "b/conf/my file.yaml"\n--- "a/conf/my file.yaml"\n+++ "b/conf/my file.yaml"\n'
                '@@ -1,2 +1,2 @@\n payments:\n-  retry_limit: 3\n+  retry_limit: 8\n')
    assert 'payments.retry_limit' in got, got
    got = names(hunk('a.sql', '--- old comment\n+++ new comment\n') + hunk('b.yaml', ' payments:\n-  retry_limit: 3\n+  retry_limit: 8\n'))
    assert 'payments.retry_limit' in got, got                                # removed "-- " lines are not file headers
    got = names(hunk('api.js', "-router.post('/v1/charges/:id', pay)\n+router.post('/v2/charges/:id', pay)\n"
                     "+const x = ['grid', ').join(', '&amp;', '--show-toplevel', '{commit}', 'cdr-events', 'RETRY_LIMIT']\n"))
    assert {'/v2/charges/:id', '/v2/charges', 'cdr-events', 'RETRY_LIMIT'} <= set(got), got
    assert not {'grid', ').join(', '&amp;', '--show-toplevel', '{commit}'} & set(got), got
    big = hunk('a.py', ''.join(f'+x = "key_{i}"\n' for i in range(1000))) + hunk('c.yaml', ' payments:\n-  retry_limit: 3\n+  retry_limit: 8\n')
    got, _, left = gen_uses.changed_names(big)
    assert len(got) == gen_uses.MAX_NAMES and len(left) > 600 and 'payments.retry_limit' in got   # config names come first


def test_search_boundaries_and_hooks():
    import gen_uses
    d = repo('searched', {'a.js': 'fetch("https://pay.internal/v2/charges/" + id)\nconst k = "retry-max-attempts"\n'
                          'const j = "max_retry_limit"\nconst r = "retry_limit"\n'})
    flag = os.path.join(TMP, 'FSMONITOR_RAN')
    sh(d, 'config', 'core.fsmonitor', f'touch "{flag}"; false')
    got = gen_uses.search(d, ['/v2/charges', 'max-attempts', 'retry_limit'])
    assert [h[1] for h in got.get('/v2/charges', [])] == [1] and 'max-attempts' not in got, got
    assert [h[1] for h in got['retry_limit']] == [4], got
    assert not os.path.exists(flag), 'the repository\'s fsmonitor command ran'


def test_bad_arguments():
    d = repo('args', {'a.py': 'def one(): pass\n'})
    assert 'no commit' in run(d, '--ai', '--commit', 'zzz', code=2)[0]
    assert 'on GitHub' in run(d, '--pr', '1', code=2)[0]
    assert 'not a folder' in run('nowhere', code=2)[0]
    run(d, '--wat', code=2)


word, failed = sys.argv[2] if sys.argv[1:2] == ['-k'] else '', 0
for name, f in list(globals().items()):
    if name.startswith('test_') and word in name:
        try:
            f()
            print('ok  ', name, flush=True)
        except Exception as e:
            failed += 1
            print('FAIL', name, f'\n     {type(e).__name__}: {e}'[:1800], flush=True)
            if os.environ.get('GITHUB_ACTIONS'):    # job logs need a GitHub login; annotations are public
                text = f'{type(e).__name__}: {e}'[:4000].replace('%', '%25').replace('\r', '').replace('\n', '%0A')
                print(f'::error title={name}::{text}', flush=True)
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(bool(failed))
