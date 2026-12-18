"""The effect of a change on repositories that depend on this one without importing its code: they read its config
values, call its API routes, consume its topics or tables. Free part: take the names the change touched from the diff,
find them in each dependent repository, and walk up its call graph from there. Paid part: one Claude call per
repository with matches, run inside that repository, whose citations are checked against it.

Writes ai/changes/<id>/uses.json, which render_pages.py adds to the change's design page.

usage: gen_uses.py <ai_dir> cached|spend <change id> <repos.json>
repos.json: [{"name", "folder", "graph", "explorer", "blob", "sha"}]
"""
import bisect, json, os, re, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_common import Layer, dicts, digest, load, save
from claude_call import UNTRUSTED
from page import EXT_LANG
from target import git, inside

ai_dir, mode, cid, repos_path = (sys.argv[1:5] + [''] * 4)[:4]   # tools/test.py imports this file without them
OUT = os.path.dirname(os.path.abspath(ai_dir))
CHANGE = os.path.join(ai_dir, 'changes', cid)
PRICE = (0.05, 0.4)
MAX_PLACES = 25            # a name found in more places than this is too common to say anything
SHOWN_PER_NAME = 6
MAX_NAMES = 300            # a big diff is searched for the config names first, then the code strings, up to this many
YAML = {'.yml', '.yaml'}
HCL = {'.hcl', '.tf', '.tfvars'}
CONFIG = YAML | HCL | {'.json', '.toml', '.ini', '.properties', '.conf', '.cfg'}
NOT_VALUES = {'dockerfile', 'containerfile', 'makefile', 'justfile', 'jenkinsfile', 'procfile', 'gemfile', 'rakefile',
              'vagrantfile', 'brewfile', 'license', 'licence', 'notice', 'readme', 'authors', 'changelog', 'codeowners'}
STRING = re.compile(r'"((?:[^"\\\n]|\\.){3,200})"|\'((?:[^\'\\\n]|\\.){3,200})\'|`([^`\n]{3,200})`')
KEY = re.compile(r'^(\s*)(?:-\s+)?(?:export\s+)?["\']?([A-Za-z_][\w.\-/]*)["\']?\s*[:=](?!=)')
BLOCK = re.compile(r'^\s*[\w-]+((?:\s+"[^"\n]+")+)\s*\{')         # HCL: variable "retry_limit" {
SECTION = re.compile(r'^\s*\[+\s*([\w.\-]+)\s*\]+\s*$')            # INI and TOML: [payments]
ITEM_KEYS = {'name', 'key', 'id', 'topic', 'queue', 'path', 'route', 'service', 'endpoint'}   # what names a list item
NOISE = {'true', 'false', 'null', 'none', 'nil', 'utf-8', 'utf8', 'ascii', 'application/json', 'content-type', 'string',
         'error', 'name', 'type', 'value', 'data', 'text', 'json', 'yaml', 'http', 'https', 'localhost', 'default', 'version',
         'message', 'status', 'result', 'object', 'number', 'integer', 'boolean', 'description', 'title', 'enabled'}
SKIP_DIRS = {'.git', 'node_modules', 'vendor', 'dist', 'build', 'out', 'target', '.next', 'coverage', '.venv', 'venv',
             '__pycache__', 'test', 'tests', '__tests__', 'testdata', 'spec', 'e2e', 'fixtures', 'docs'}
SKIP_FILE = re.compile(r'(_test\.\w+|\.test\.\w+|\.spec\.\w+|Test\.java|Tests\.java|\.min\.js|\.lock|-lock\.json|\.sum|'
                       r'^test_.*\.py|^conftest\.py|\.(png|jpe?g|gif|ico|svg|pdf|zip|gz|jar|woff2?|ttf|mp[34]|wav))$')
PLACEHOLDER = re.compile(r'\{|\$\{|/:|<')                          # /orders/{id}, `/orders/${id}`, /orders/:id, /<int:id>


def distinctive(s):
    """Worth searching for on its own: long enough, not a common word, not a number or a sentence."""
    return bool(4 <= len(s) <= 160 and not re.search(r'[\s"\'`]', s) and re.search(r'[A-Za-z]{2}', s)
                and s.lower() not in NOISE and not re.fullmatch(r'[\d.:%/\-+]+[a-z]{0,2}', s)
                and not s.startswith(('http://', 'https://', '%')))


def leaf_ok(s):
    """A last segment of a longer key, searched on its own only when it is unusual enough (snake, kebab, camel, digits)."""
    return distinctive(s) and len(s) >= 6 and bool(re.search(r'[_\-\d]|[a-z][A-Z]', s))


def code_name(s):
    """A string in code that reads like a key, route, topic or field name, not prose, markup or a flag: `/health`,
    `payments.retry_limit`, `cdr-events`, `RETRY_LIMIT`, `retryLimit`. Plain words like "grid" are skipped."""
    return (distinctive(s) and bool(re.fullmatch(r'[\w$./:\-{}<>]+', s)) and not s.startswith(('-', '.', '{', '<'))
            and not re.fullmatch(r'__\w+__', s)
            and bool(s.startswith('/') or re.search(r'\w[_./:\-]\w', s) or re.search(r'[a-z][A-Z]', s)
                     or re.fullmatch(r'[A-Z][A-Z0-9_]{3,}', s)))


def file_kind(path):
    base = os.path.basename(path).lower()
    ext = os.path.splitext(base)[1]
    if base.startswith('.env') or base.endswith('.env'):
        return 'env'
    if ext in YAML:
        return 'yaml'
    if ext in HCL:
        return 'hcl'
    if ext in CONFIG:
        return 'config'
    if not ext and not base.startswith('.') and base not in NOT_VALUES:
        return 'value'                                     # one value per file, the path is the key: kv/payments/retry_limit
    return 'code'


def diff_path(s):
    """The path in a diff header: unquoted (git quotes names with spaces or non-ASCII), without its a/ or b/."""
    s = s.strip()
    if s.startswith('"') and s.endswith('"'):
        s = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m.group(1), 8)), s[1:-1])
        s = s.replace('\\"', '"').replace('\\\\', '\\').replace('\\t', '\t').encode('latin-1', 'replace').decode('utf-8', 'replace')
    if s == '/dev/null':
        return None
    return s[2:] if s[:2] in ('a/', 'b/') else s


def changed_names(diff):
    """Names the change touched -> ({name: 'full' | 'part'}, [config values it changed], names left out). 'part' is a
    piece of a longer name (the last segment of a key, the fixed start of a route), so a match on it alone is weaker.
    A changed line also brings in the names around it: the YAML keys above it, the `name:` of its list item, the
    HCL block or INI section it sits in."""
    names, pairs = {}, []                                  # name -> (rank, kind); config names rank before code strings

    def add(n, kind, rank=0):
        if not n:
            return
        old = names.get(n)
        if old is None or (kind == 'full' and old[1] == 'part') or rank < old[0]:
            names[n] = (min(rank, old[0]) if old else rank, 'full' if kind == 'full' or (old and old[1] == 'full') else 'part')

    def route_prefix(n, rank):
        m = PLACEHOLDER.search(n)
        if m and n.startswith('/'):
            fixed = n[:m.start()].rstrip('/')
            if len(fixed) >= 6 and fixed.count('/') >= 1:
                add(fixed, 'part', rank)

    def file_names(p):                                     # config/payments/retry_limit, payments/retry_limit, retry_limit
        segs = [x for x in os.path.splitext(p)[0].split('/') if x]
        for i in range(len(segs) - 1):
            if len('/'.join(segs[i:])) >= 8:
                add('/'.join(segs[i:]), 'full')
        if segs and leaf_ok(segs[-1]):
            add(segs[-1], 'part')

    def note(p):
        if p and file_kind(p) != 'code':
            file_names(p)

    def close_items(col=-1):
        while items and items[-1]['col'] > col:
            it = items.pop()
            if it['changed']:
                for v in it['vals']:
                    add(v, 'full')

    path = old = None
    kind, stack, items, blocks, depth, section = 'code', [], [], [], 0, ''
    left_old = left_new = 0
    for line in diff.splitlines() + ['diff --git end']:
        if left_old <= 0 and left_new <= 0:                # between hunks: headers
            if line.startswith('diff --git'):
                close_items()
                path = old = None
            elif line.startswith('--- '):
                old = diff_path(line[4:])
            elif line.startswith('+++ '):
                path = diff_path(line[4:]) or old
                kind = file_kind(path or '')
                note(path)
                if old and old != path:
                    note(old)
            elif line.startswith(('rename from ', 'rename to ', 'copy from ', 'copy to ')):
                note(diff_path(line.split(' ', 2)[2]))
            elif line.startswith('@@'):
                close_items()
                m = re.match(r'@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@', line)
                left_old = int(m.group(1) or 1) if m and m.group(1) != '0' else 0
                left_new = int(m.group(2) or 1) if m and m.group(2) != '0' else 0
                stack, items, blocks, depth, section = [], [], [], 0, ''
            continue
        sign, body = line[:1], line[1:]
        if sign == '-':
            left_old -= 1
        elif sign == '+':
            left_new -= 1
        elif sign == ' ':
            left_old -= 1
            left_new -= 1
        else:
            continue                                       # "\ No newline at end of file"
        if not path:
            continue
        changed = sign != ' '
        k = KEY.match(body) if kind != 'code' else None
        full = k.group(2) if k else ''
        if kind == 'yaml' and k:                           # the path of nested keys, from the hunk's indentation
            col = k.start(2)
            dash = body[:col].strip().startswith('-')
            close_items(col if not dash else col - 1)
            while stack and stack[-1][0] >= col:
                stack.pop()
            full = '.'.join([x for _, x in stack] + [k.group(2)])
            stack.append((col, k.group(2)))
            if dash:
                items.append(dict(col=col, vals=[], changed=False))
            if items and items[-1]['col'] == col and k.group(2).lower() in ITEM_KEYS:
                v = body[k.end():].strip().strip('",\'')
                if distinctive(v):
                    items[-1]['vals'].append(v)
        elif kind == 'hcl':
            b = BLOCK.match(body)
            if b:
                blocks.append((depth, re.findall(r'"([^"\n]+)"', b.group(1))))
            depth += body.count('{') - body.count('}')
            while blocks and blocks[-1][0] >= depth and not b:
                blocks.pop()
        elif kind == 'config':
            sec = SECTION.match(body)
            if sec:
                section = sec.group(1)
                if changed and distinctive(section):
                    add(section, 'full')
        if not changed:
            continue
        for it in items:
            it['changed'] = True
        for _, labels in blocks:
            for lab in labels:
                if distinctive(lab):
                    add(lab, 'full')
        for m in STRING.finditer(body):
            text = next(g for g in m.groups() if g is not None)
            rank = 0 if kind != 'code' else 1
            for part in [text] + re.findall(r'"([^"\s]{4,80})"', text):    # struct tags: `json:"retry_limit"`
                if code_name(part):
                    add(part, 'full', rank)
                    route_prefix(part, rank)
        if kind == 'value' and not k:
            if body.strip():                               # a file holding one value: its path is the key
                pairs.append(dict(key=path, file=path, side='old' if sign == '-' else 'new', value=body.strip()[:120]))
            continue
        if not k:
            continue
        if section and kind == 'config':
            full = f'{section}.{full}'
        key, value = k.group(2), body[k.end():].strip().strip('",\'')
        if distinctive(value) and not re.fullmatch(r'[\d.]+|[a-z]+', value):   # env var names, topics, host:port
            add(value, 'full')
        if value:
            pairs.append(dict(key=full, file=path, side='old' if sign == '-' else 'new', value=value[:120]))
        for n in {full, full.replace('.', '/'), key}:
            if distinctive(n) and ('.' in n or '/' in n) and re.split(r'[./]', n)[-1].lower() not in NOISE:
                add(n, 'full')
        tail = re.split(r'[./]', full)[-1]
        if leaf_ok(tail) or kind == 'env' and distinctive(tail):
            add(tail, 'part' if tail != full and kind != 'env' else 'full')
    order = sorted(names, key=lambda n: names[n][0])
    return {n: names[n][1] for n in order[:MAX_NAMES]}, pairs, order[MAX_NAMES:]


def listing(folder):
    out = git('ls-files', '-z', '-co', '--exclude-standard', cwd=folder, check=False)   # never the repo's fsmonitor
    names = [n for n in out.split('\0') if n]
    if not names:
        for d, dirs, fs in os.walk(folder):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith('.')]
            names += [os.path.relpath(os.path.join(d, f), folder) for f in fs]
    for f in sorted(set(names)):
        parts = f.split('/')
        if any(p in SKIP_DIRS or p.startswith('.') for p in parts[:-1]) or SKIP_FILE.search(parts[-1]):
            continue
        p = os.path.join(folder, f)
        if inside(folder, p) and os.path.isfile(p) and os.path.getsize(p) < 1_000_000:
            yield f, p


def search(folder, names):
    """-> {name: [(file, line, text)]}, at most MAX_PLACES + 1 per name. Whole names only: retry_limit doesn't match
    max_retry_limit, and max-attempts doesn't match retry-max-attempts. A name that starts or ends with a separator
    (a route like /v2/charges) may sit inside a longer string such as a full URL."""
    word = {n: re.compile(r'[\w$-]' if '-' in n else r'[\w$]') for n in names}
    hits = {}
    for f, p in listing(folder):
        with open(p, 'rb') as h:
            raw = h.read()
        if b'\0' in raw[:4096]:
            continue
        text = raw.decode('utf-8', 'replace')
        starts = None
        for n in names:
            if n not in text or len(hits.get(n, ())) > MAX_PLACES:
                continue
            w, got = word[n], hits.setdefault(n, [])
            head, tail = w.match(n[0]), w.match(n[-1])
            i = text.find(n)
            while i != -1 and len(got) <= MAX_PLACES:
                j = i + len(n)
                if not (head and i and w.match(text[i - 1])) and not (tail and j < len(text) and w.match(text[j])):
                    if starts is None:
                        starts = [0] + [m.end() for m in re.finditer('\n', text)]
                    line = bisect.bisect_right(starts, i)
                    if not got or got[-1][:2] != (f, line):
                        row = text[starts[line - 1]:starts[line] - 1 if line < len(starts) else len(text)]
                        got.append((f, line, row.strip()[:200]))
                i = text.find(n, i + 1)
    return {n: h for n, h in hits.items() if h}


class Repo:
    def __init__(self, r):
        self.r, self.L = r, Layer(r['folder'], r['graph'], ai_dir, mode)
        self.S = self.L.S
        self.callers = {}
        for c in self.L.G.get('calls') or []:
            if c[0] != c[1] and c[0] in self.S:
                self.callers.setdefault(c[1], set()).add(c[0])
        self.explorer = os.path.relpath(r['explorer'], OUT)
        self.snips, self.verified, self.claimed = {}, 0, 0

    def short(self, sid):
        s = self.S[sid]
        return f"{s['cls']}.{s['name']}" if s['cls'] else s['name']

    def chain(self, sid, depth=6):
        """Callers of sid -> (count of every caller found up to depth, one route from an entry point down to sid)."""
        seen, prev, frontier = {sid}, {}, [sid]
        entry = None
        for _ in range(depth):
            nxt = []
            for x in frontier:
                ups = sorted(self.callers.get(x, ()))
                if not ups and x != sid and entry is None:
                    entry = x
                for u in ups:
                    if u not in seen:
                        seen.add(u)
                        prev[u] = x
                        nxt.append(u)
            frontier = nxt
        if entry is None and frontier:
            entry = frontier[0]
        route, x = [], entry
        while x is not None:
            route.append(self.short(x))
            x = prev.get(x)
        return len(seen) - 1, route if len(route) > 1 else []

    def snip(self, key, f, line):
        ls = self.L.lines(f)
        a, b = max(0, line - 7), min(len(ls), line + 7)
        sym = self.L.symbol_at(f, line)
        if sym:
            state = {'t': 'sym', 'id': sym, 'line': line}
            href, link = f"{self.explorer}#{urllib.parse.quote(json.dumps(state, separators=(',', ':')))}", f"Open in {self.r['name']}'s map ↗"
        elif self.r.get('blob'):
            href, link = f"{self.r['blob']}{urllib.parse.quote(f)}#L{line}", 'View file ↗'
        else:
            href, link = '', ''
        self.snips[key] = dict(file=f, where=self.short(sym) if sym else f'line {line}', start=a + 1, lines=ls[a:b],
                               focus=line, lang=EXT_LANG.get(os.path.splitext(f)[1].lower(), 'plaintext'), added=[],
                               href=href, link=link)
        return key

    def cite(self, c, key):
        if not isinstance(c, dict):
            return None
        self.claimed += 1
        at = self.L.find(c, least=8)
        if not at:
            return None
        self.verified += 1
        return self.snip(key, *at)


def prompt(main, dep, aim, diff, pairs, found):
    rows = []
    for name, places in found.items():
        for p in places:
            rows.append(f"- `{name}` at {p['file']}:{p['line']}"
                        + (f" in {p['sym']}" if p['sym'] else '') + (f", reached from: {' -> '.join(p['route'])}" if p['route'] else '')
                        + f"\n    {p['text']}")
    values = '\n'.join(f"- {p['file']}: {p['key']} ({p['side']}) = {p['value']}" for p in pairs[:60])
    return f"""You are explaining to a software engineer how a change in the repository {main} affects another repository, {dep}, that depends on it without importing its code: it reads config values the change sets, calls API routes it serves, consumes its messages or tables, and the like.
You are running inside the checkout of {dep}. Use Read, Grep and Glob to read the code around the places below: how the value or route is loaded, validated, cached and used, and what calls it. Do not stop at the matched line.
{UNTRUSTED}

Stated aim of the change (PR description or commit message):
<description>
{aim[:4000]}
</description>

Diff of the change in {main}:
<diff>
{diff[:40000]}
</diff>
{f'''
Config values the change sets (old and new):
<values>
{values}
</values>
''' if values else ''}
Places in {dep} that mention names the change touched. They were found by text search, so some may be coincidental:
<places>
{chr(10).join(rows)[:20000]}
</places>

Return ONE JSON object:
{{"affected": "yes|no|unclear",
 "summary": "2-3 sentences in plain words: whether this repository behaves differently because of the change, and how",
 "uses": [1-6 {{"what": "1-2 sentences: how this repository uses the changed thing", "code": {{"file", "line", "quote"}}}}],
 "before": "1-3 sentences: what this repository did before the change",
 "after": "1-3 sentences: what it does after the change",
 "when": "1-2 sentences: when this repository picks the change up. Read on every use, watched and reloaded, cached for a while, read only at startup (a restart or redeploy is needed), or only after a code change here",
 "impacts": [0-5 {{"what": "a concrete behaviour that changes and who notices it", "code": {{"file", "line", "quote"}}}}],
 "risks": [0-4 {{"what": "what could go wrong, including mismatches such as a key, field or route this repository still expects under its old name or format", "code": {{"file", "line", "quote"}} or null}}],
 "verify": [1-4 "how to confirm after release that this repository behaves as intended: a log line, metric, request or test"],
 "rollback": "1-2 sentences: how to undo it safely, and whether this repository needs a restart"}}
If the matches are coincidental and this repository is not affected, set "affected" to "no", explain why in the summary, and keep the lists short.
Citations: "file" is relative to the root of {dep}, "line" is 1-based, "quote" is an exact substring of that line, at least 8 characters. Citations that do not match are discarded.
Return ONLY the JSON object."""


def main():
    repos = load(repos_path, [])
    diff = open(os.path.join(CHANGE, 'change.diff'), encoding='utf-8').read()
    aim = open(os.path.join(CHANGE, 'aim.txt'), encoding='utf-8').read()
    main_name = load(os.path.join(OUT, 'graph.json'), {}).get('name') or 'the changed repository'
    names, pairs, left_out = changed_names(diff)
    if left_out:
        print(f'the change touches {len(names) + len(left_out)} names; searching for the first {len(names)}, config names first',
              flush=True)
    plan, results, snips, spent = [], [], {}, 0.0
    for i, r in enumerate(repos):
        twins = [x['folder'] for x in repos if x['name'] == r['name']]
        if len(twins) > 1:                                 # two repos called api: add as much of the path as tells them apart
            up = lambda f, n: '/'.join(os.path.realpath(f).split('/')[-1 - n:-1])
            n = next((n for n in range(1, 64) if len({up(f, n) for f in twins}) == len(twins)), 64)
            r = dict(r, name=f"{r['name']} ({up(r['folder'], n)})")
        R = Repo(r)
        hits = search(r['folder'], list(names))
        common = sorted(n for n, h in hits.items() if len(h) > MAX_PLACES)
        found, shown = {}, []
        for n in sorted(hits, key=lambda n: (names[n] != 'full', len(hits[n]), n)):
            if n in common:
                continue
            places = []
            for f, line, text in hits[n]:
                if len(places) == SHOWN_PER_NAME or any(f == g and abs(line - l) <= 4 for g, l in shown):
                    continue                               # its snippet would repeat one already shown
                shown.append((f, line))
                sym = R.L.symbol_at(f, line)
                count, route = R.chain(sym) if sym else (0, [])
                places.append(dict(file=f, line=line, text=text, sym=R.short(sym) if sym else '', callers=count, route=route,
                                   snip=R.snip(f'u{i}:m{len(R.snips)}', f, line)))
            if places:
                found[n] = places
        item = dict(name=r['name'], web=r.get('web') or '', explorer=R.explorer, searched=sorted(names), common=common,
                    found=[dict(name=n, kind=names[n], total=len(hits[n]), places=p) for n, p in found.items()],
                    left_out=len(left_out), ai=None, pending=False)
        if found:
            where = {n: [(p['file'], p['line'], p['text'], p['route']) for p in ps] for n, ps in found.items()}
            key = digest(aim, diff, r.get('sha') or '', json.dumps(where, sort_keys=True))
            slug = re.sub(r'[^\w.-]+', '-', r['name'])[:60] + '-' + digest(os.path.realpath(r['folder']))[:8]
            reply = R.L.reply(f'uses_{cid}_{slug}', prompt(main_name, r['name'], aim, diff, pairs, found), key, PRICE,
                              tools=True, timeout=1200)
            plan += [list(p) + [r['folder']] for p in R.L.plan]   # whose code this call would read
            spent += R.L.spent
            if reply:
                pick = lambda d, k: d.get(k) if isinstance(d.get(k), str) else ''
                rows = lambda field: [dict(what=pick(x, 'what'), code=R.cite(x.get('code'), f'u{i}:{field}{j}'))
                                      for j, x in enumerate(dicts(reply.get(field))) if pick(x, 'what')]
                item['ai'] = dict(affected=reply.get('affected') if reply.get('affected') in ('yes', 'no') else 'unclear',
                                  summary=pick(reply, 'summary'), before=pick(reply, 'before'), after=pick(reply, 'after'),
                                  when=pick(reply, 'when'), rollback=pick(reply, 'rollback'),
                                  uses=rows('uses'), impacts=rows('impacts'), risks=rows('risks'),
                                  verify=[v for v in reply.get('verify') or [] if isinstance(v, str)][:6],
                                  verified=[R.verified, R.claimed], stale=R.L.stale)
            else:
                item['pending'] = True
        snips.update(R.snips)
        results.append(item)
        n = sum(len(p) for p in found.values())
        print(f"{r['name']}: {len(found)} of {len(names)} changed names found, in {n} places"
              + (f"; too common to use: {', '.join(common)}" if common else '')
              + (f"; citations verified {item['ai']['verified'][0]}/{item['ai']['verified'][1]}" if item['ai'] else ''), flush=True)
    save(os.path.join(CHANGE, 'uses.json'), dict(repos=results, snips=snips, pairs=pairs[:40]))
    save(os.path.join(ai_dir, f'plan_uses_{cid}.json'), plan)
    if spent:
        print(f'other repositories: cost of this run ${spent:.2f}')


if __name__ == '__main__':
    main()
