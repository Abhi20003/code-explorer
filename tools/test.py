"""End-to-end tests. Builds small (and hostile) repositories in a temporary folder, runs explore.sh on them, and checks
the output. A stand-in `claude` is used, so nothing is spent. Browser checks need node and Google Chrome.

usage: python3 tools/test.py [-k word]
"""
import json, os, re, shutil, stat, subprocess, sys, tempfile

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
ENV = {**os.environ, 'CODE_EXPLORER_HOME': os.path.join(TMP, 'home'), 'PATH': BIN + os.pathsep + os.environ['PATH'], 'FAKE_LOG': LOG,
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
    assert 'Nothing has been spent' in text and '2 calls' in text and not calls(), text
    run(d, '--ai', '--yes', code=1, FAKE_HELP='--tools')           # a CLI without the isolation flags is refused
    assert not calls()
    run(d, '--ai', '--yes')
    first = calls()
    assert len(first) == 2
    for c in first:
        a = c['argv']
        assert '--strict-mcp-config' in a and '--restricted' in a and a[a.index('--setting-sources') + 1] == 'user', a
        assert a[a.index('--tools') + 1] in ('', 'Read,Grep,Glob') and '--max-budget-usd' in a, a
    ai = json.loads(read(out, 'ai', 'ai.json'))
    assert len(ai['notes']) == 1 and ai['stats']['notes_claimed'] == 3 and ai['tours'][0]['id'] == 'escape', ai
    assert 'up to date' in run(d, '--ai')[0] and len(calls()) == 2     # nothing changed: free, no question
    text, _ = run(d, '--ai', '--commit', sha, code=3)
    assert '1 calls' in text, text
    run(d, '--ai', '--yes', '--commit', sha)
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


def test_bad_arguments():
    d = repo('args', {'a.py': 'def one(): pass\n'})
    assert 'need --ai' in run(d, '--pr', '1', code=2)[0]
    assert 'no commit' in run(d, '--ai', '--commit', 'zzz', code=2)[0]
    assert 'on GitHub' in run(d, '--ai', '--pr', '1', code=2)[0]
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
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(bool(failed))
