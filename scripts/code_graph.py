"""Language-generic code graph builder.

No per-language code. Each language is one entry in languages.json (file extensions -> tree-sitter grammar).
What the code contains comes from the grammar's own tags.scm query (definitions, calls, docs).
Imports are read from any node whose type mentions import/export/use and resolved by matching the
import path against file paths (suffix match), so no tsconfig/go.mod/Maven-specific resolver is needed.

Output shape (graph.json), consumed by explore_template.html and gen_ai.py:
  name, pkg, blob, sha, prefix, dirty, date, langs{lang: files}, skipped[str], unsupported[str]
  modules{id: {file, files?, doc, lines, lang, area, is_pkg}}
  subsystems{area: {mods, lines, doc, is_pkg}}
  symbols{id: {kind, mod, file, name, cls, line, end, doc, src, bases}}
  calls[[caller, callee, line, how]]   how = scope | import | receiver | name (unique-name fallback)
  imports{mod: [mod]}

usage: code_graph.py <repo_root> <out.graph.json> [info json from target.describe()]
"""
import datetime, importlib, json, os, re, sys
from collections import Counter, defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from target import git, inside
import tree_sitter as T

repo, out = sys.argv[1:3]
repo = os.path.abspath(repo)
INFO = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
HERE = os.path.dirname(os.path.abspath(__file__))
CONF = json.load(open(os.path.join(HERE, 'languages.json')))

SKIP_DIRS = {'.git', 'node_modules', 'vendor', 'dist', 'build', 'out', 'target', '.next', 'coverage', 'test', 'tests',
             '__tests__', 'testdata', 'spec', 'e2e', 'fixtures', 'docs', 't', '.venv', 'venv',
             '__pycache__', 'migrations'}
# Helper folders: skipped only when the rest of the repo holds more code than they do (a tool's code may live in scripts/).
SOFT_DIRS = {'scripts', 'benchmarks', 'bench', 'examples', 'example'}
SKIP_FILE = re.compile(r'(_test\.\w+|\.test\.\w+|\.spec\.\w+|Test\.java|Tests\.java|\.d\.ts|\.min\.js|^test_.*\.py|^conftest\.py|^setup\.py)$')
SELF_NAMES = {'self', 'this', 'cls', 'me', 'super', 'Self'}
COMMON_NAMES = {'get', 'set', 'run', 'add', 'map', 'call', 'apply', 'init', 'new', 'close', 'open', 'read', 'write', 'send',
                'start', 'stop', 'update', 'delete', 'remove', 'list', 'load', 'save', 'build', 'create', 'parse',
                'format', 'validate', 'handle', 'process', 'render', 'reset', 'clear', 'next', 'join', 'emit',
                'error', 'debug', 'info', 'warn', 'log', 'print', 'len', 'str', 'string', 'keys', 'values', 'items'}


def load_query(lang, pkgs):
    """Compile the tags.scm of each package pattern by pattern, keeping only the patterns valid for this grammar."""
    pats = []
    for p in pkgs:
        path = os.path.join(os.path.dirname(importlib.import_module(p).__file__), 'queries', 'tags.scm')
        if not os.path.exists(path):
            continue
        src = re.sub(r';[^\n]*', '', open(path).read())
        depth, start = 0, None
        for i, ch in enumerate(src):
            if ch == '(' or ch == '[':
                if depth == 0:
                    start = i
                depth += 1
            elif ch == ')' or ch == ']':
                depth -= 1
                if depth == 0:
                    j = i + 1
                    while j < len(src) and src[j] not in '\n([':  # trailing captures like @definition.x
                        j += 1
                    pats.append(src[start:j])
    good = []
    for p in pats:
        try:
            T.Query(lang, p)
            good.append(p)
        except Exception:
            pass
    return T.Query(lang, '\n'.join(good)) if good else None


def own_query(lang, c):
    return T.Query(lang, c['extra_tags']) if c.get('extra_tags') else None


LANGS = {}
for name, c in CONF.items():
    try:
        mod = importlib.import_module(c['grammar'])
    except ImportError:
        continue
    lang = T.Language(getattr(mod, c.get('fn', 'language'))())
    LANGS[name] = dict(c, lang=lang, parser=T.Parser(lang), query=load_query(lang, c.get('tags', [c['grammar']])), extra=own_query(lang, c))
EXT2LANG = {e: l for l, c in LANGS.items() for e in c['ext']}

# ---------------------------------------------------------------- files, source root, areas
def listing():
    """Files git tracks or would track, so .gitignore is honoured. Outside git: every file."""
    names = [f for f in git('ls-files', '-z', '-co', '--exclude-standard', cwd=repo, check=False).split('\0') if f]
    if names:
        return sorted(set(names))
    found = []
    for d, dirs, fs in os.walk(repo):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith('.')]
        found += [os.path.relpath(os.path.join(d, f), repo) for f in fs]
    return sorted(found)


# Languages people are likely to ask about, named so the message is useful; anything listed in languages.json is supported.
OTHER = {'.rb': 'Ruby', '.php': 'PHP', '.cs': 'C#', '.kt': 'Kotlin', '.swift': 'Swift', '.c': 'C', '.h': 'C/C++ headers', '.cc': 'C++',
         '.cpp': 'C++', '.hpp': 'C++', '.scala': 'Scala', '.ex': 'Elixir', '.exs': 'Elixir', '.erl': 'Erlang', '.hs': 'Haskell',
         '.lua': 'Lua', '.pl': 'Perl', '.pm': 'Perl', '.r': 'R', '.dart': 'Dart', '.vue': 'Vue', '.svelte': 'Svelte', '.zig': 'Zig',
         '.ml': 'OCaml', '.clj': 'Clojure', '.m': 'Objective-C', '.sh': 'Shell', '.jl': 'Julia', '.sol': 'Solidity', '.groovy': 'Groovy'}
files, soft, text, skipped, other = [], [], {}, Counter(), Counter()
for f in listing():
    ext, dirs = os.path.splitext(f)[1].lower(), f.split('/')[:-1]
    if ext not in EXT2LANG and ext not in OTHER:
        continue
    why = next((d + '/' for d in dirs if d in SKIP_DIRS or d.startswith('.')), None)
    if not why and SKIP_FILE.search(os.path.basename(f)):
        why = 'test and generated files'
    if ext in OTHER and ext not in EXT2LANG:
        other[OTHER[ext]] += not why
        continue
    if why:
        skipped[why] += 1
        continue
    path = os.path.join(repo, f)
    if not inside(repo, path) or not os.path.isfile(path):  # dangling links, links out of the repository, deleted files
        skipped['links and missing files'] += os.path.islink(path)
        continue
    try:
        with open(path, encoding='utf-8', errors='replace') as h:
            text[f] = h.read()
    except OSError:
        skipped['unreadable files'] += 1
        continue
    (soft if any(d in SOFT_DIRS for d in dirs) else files).append(f)
if sum(len(text[f]) for f in soft) > sum(len(text[f]) for f in files):
    files += soft
else:
    for f in soft:
        skipped[next(d for d in f.split('/') if d in SOFT_DIRS) + '/'] += 1
other = Counter({k: n for k, n in other.items() if n})
SKIPPED = [f'{k} ({n})' for k, n in skipped.most_common() if n]
OTHERS = [f'{k} ({n})' for k, n in other.most_common()]
if not files:
    print(f'error: no code to map in {repo}\n'
          f'  found: {", ".join(OTHERS) or "no source files"}' + (f'; skipped: {", ".join(SKIPPED)}' if SKIPPED else '') +
          f'\n  supported: {", ".join(LANGS)}', file=sys.stderr)
    sys.exit(2)
nlines = {f: text[f].count('\n') + 1 for f in files}
lang_of = lambda f: EXT2LANG[os.path.splitext(f)[1].lower()]
dotted = lambda p: p.strip('/').replace('/', '.')


def src_root():
    root = ''
    while True:
        under = [f for f in files if f.startswith(root)]
        total = sum(nlines[f] for f in under) or 1
        top, loose = defaultdict(int), 0
        for f in under:
            rest = f[len(root):].split('/')
            if len(rest) == 1:
                loose += nlines[f]
            else:
                top[rest[0]] += nlines[f]
        if not top:
            return root
        best, n = max(top.items(), key=lambda x: x[1])
        if n / total >= 0.7 and loose / total < 0.1:
            root += best + '/'
        else:
            return root


ROOT = src_root()
PKG = dotted(ROOT) or os.path.basename(repo)


def mod_id(f):
    c = LANGS[lang_of(f)]
    if c.get('module') == 'dir':
        return dotted(os.path.dirname(f)) or PKG
    stem = os.path.splitext(f)[0]
    if os.path.basename(stem) in c.get('index', []):
        stem = os.path.dirname(stem)
    return dotted(stem) or PKG


def balanced_areas(max_share=0.3, max_rounds=40, max_areas=20):
    rel = {f: f[len(ROOT):].split('/')[:-1] for f in files if f.startswith(ROOT)}
    total = sum(nlines[f] for f in rel) or 1
    prefix = {f: tuple(parts[:1]) for f, parts in rel.items()}
    for _ in range(max_rounds):
        size = defaultdict(int)
        for f, p in prefix.items():
            size[p] += nlines[f]

        def children(p):
            return {tuple(rel[f][:len(p) + 1]) for f in prefix if prefix[f] == p and len(rel[f]) > len(p)}

        def loose(p):
            return any(prefix[f] == p and len(rel[f]) == len(p) for f in prefix)
        cands = [p for p in size if size[p] > max_share * total and (len(children(p)) >= 2 or (children(p) and not loose(p)))]
        cands = [p for p in cands if len(size) - 1 + len(children(p)) <= max_areas]
        if not cands:
            break
        big = max(cands, key=size.get)
        for f in prefix:
            if prefix[f] == big and len(rel[f]) > len(big):
                prefix[f] = tuple(rel[f][:len(big) + 1])
    base = [dotted(ROOT)] if dotted(ROOT) else []
    res = {}
    for f, p in prefix.items():
        stem = os.path.splitext(os.path.basename(f))[0]
        c = LANGS[lang_of(f)]
        own = not p and c.get('module') != 'dir' and nlines[f] >= 0.02 * total and stem not in c.get('index', [])
        res[f] = '.'.join(base + ([stem] if own else list(p))) or PKG
    at = ROOT.split('/')[:-1]
    for f in files:                                        # code beside the main folder: one area per folder next to it
        if f not in res:
            d, n = f.split('/')[:-1], 0
            while n < len(d) and n < len(at) and d[n] == at[n]:
                n += 1
            res[f] = '.'.join(d[:n + 1]) or '(repo root)'
    return res


AREA = balanced_areas()

# ---------------------------------------------------------------- generic extraction
def walk(n):
    stack = [n]
    while stack:
        x = stack.pop()
        yield x
        stack.extend(reversed(x.children))


def clean_doc(raw):
    raw = re.sub(r'^\s*(/\*[*!]?|\*/|\*|//+|#|"""|\'\'\'|")\s?', '', raw, flags=re.M)
    raw = raw.strip().strip('"\'')
    return next((l.strip() for l in raw.split('\n') if l.strip() and not l.strip().startswith('@')), '')[:200]


def doc_for(node, doc_nodes):
    if doc_nodes:
        return clean_doc('\n'.join(n.text.decode('utf-8', 'replace') for n in doc_nodes))
    body = node.child_by_field_name('body')
    if body is not None and body.named_children:           # docstring: first statement is a string
        first = body.named_children[0]
        s = first if 'string' in first.type else (first.named_children[0] if first.named_children else None)
        if s is not None and 'string' in s.type and first.start_point[0] <= node.start_point[0] + 3:
            return clean_doc(s.text.decode('utf-8', 'replace'))
    parts, p, anchor = [], node.prev_named_sibling, node
    if p is None and node.parent is not None and node.parent.type.startswith('export'):
        p, anchor = node.parent.prev_named_sibling, node.parent
    while p is not None and 'comment' in p.type and p.end_point[0] >= anchor.start_point[0] - 1:
        parts.insert(0, p.text.decode('utf-8', 'replace'))
        anchor, p = p, p.prev_named_sibling
    return clean_doc('\n'.join(parts))


IMPORT_NODE = re.compile(r'import|export|use_declaration|using|include')
PATH_NODE = re.compile(r'dotted_name|scoped_identifier|scoped_use_list|qualified|relative_import|import_path|package_identifier')


class FileInfo:
    def __init__(s, f):
        s.file, s.lang, s.mod = f, lang_of(f), mod_id(f)
        s.defs = []      # dict(kind, name, node, name_node, doc)
        s.refs = []      # dict(name, recv, line, byte)
        s.imports = []   # dict(spec, names, star)
        s.imported_names = set()
        s.doc = ''
        s.owners, s.default = [], None


def extract(fi):
    c = LANGS[fi.lang]
    src = text[fi.file].encode('utf-8')
    root = c['parser'].parse(src).root_node
    fi.root = root
    if root.named_children and 'comment' in root.named_children[0].type:
        fi.doc = clean_doc(root.named_children[0].text.decode('utf-8', 'replace'))
    if root.named_children and 'string' in root.named_children[0].type or (
            root.named_children and root.named_children[0].named_children and 'string' in root.named_children[0].named_children[0].type
            and root.named_children[0].type == 'expression_statement'):
        fi.doc = clean_doc(root.named_children[0].text.decode('utf-8', 'replace'))
    for _, cap in T.QueryCursor(c['extra']).matches(root) if c['extra'] else []:
        for n in cap.get('owner', []):                     # impl Trait for Type: the methods belong to Type
            fi.owners.append((n.start_byte, n.end_byte, cap['name'][0].text.decode()))
        for n in cap.get('call', []):
            nm, path = cap['name'][0], cap['path'][0]
            fi.refs.append(dict(name=nm.text.decode(), recv=re.split(r'::|\.|<', path.text.decode().split('::<')[0])[-1] or '<expr>',
                                path=path.text.decode(), line=nm.start_point[0] + 1, byte=nm.start_byte))
        for n in cap.get('default', []):                   # module.exports = name
            fi.default = n.text.decode()
        for n in cap.get('require', []):
            fi.imports.append(read_require(n, cap['spec'][0].text.decode().strip('\'"`')))
            fi.imported_names.update(fi.imports[-1]['names'] or fi.imports[-1]['aliases'])
    owners = fi.owners   # (start, end, name) of class-like nodes and impl blocks
    if c['query'] is not None:
        for _, cap in T.QueryCursor(c['query']).matches(root):
            names = cap.get('name', [])
            for key, nodes in cap.items():
                if key.startswith('definition.') and names:
                    kind = key.split('.', 1)[1]
                    for n in nodes:
                        fi.defs.append(dict(kind=kind, name=names[0].text.decode(), node=n, name_node=names[0],
                                            doc=doc_for(n, cap.get('doc'))))
                        if kind in ('class', 'interface', 'type', 'struct', 'trait', 'module', 'enum'):
                            owners.append((n.start_byte, n.end_byte, names[0].text.decode()))
                elif key == 'reference.implementation' and names:
                    for n in nodes:
                        if n.child_by_field_name('body') is not None:
                            owners.append((n.start_byte, n.end_byte, names[0].text.decode()))
                elif key in ('reference.call', 'reference.class') and names:
                    nm = names[0]
                    if key == 'reference.class' and not re.search(r'new|creation|call', nodes[0].type):
                        continue
                    p = nm.parent
                    recv = None
                    if p is not None:
                        before = [x for x in p.named_children if x.end_byte <= nm.start_byte]
                        if before and p.type not in ('call', 'call_expression') or (before and p.child_by_field_name('object') is not None):
                            r = before[-1] if p.child_by_field_name('object') is None else p.child_by_field_name('object')
                            recv = r.text.decode() if re.search(r'identifier|this|self|super|^type$', r.type) else '<expr>'
                    fi.refs.append(dict(name=nm.text.decode(), recv=recv, line=nm.start_point[0] + 1, byte=nm.start_byte))
    funcs = [(d['node'].start_byte, d['node'].end_byte) for d in fi.defs if d['kind'] in ('function', 'method')]
    fi.defs = [d for d in fi.defs if not (d['kind'] in ('function', 'method') and any(
        s < d['node'].start_byte and d['node'].end_byte <= e for s, e in funcs))]
    # attach owner class to definitions nested inside class-like nodes
    for d in fi.defs:
        n = d['node']
        enclosing = [o for o in owners if o[0] < n.start_byte and n.end_byte <= o[1] and o[2] != d['name']]
        d['cls'] = min(enclosing, key=lambda o: o[1] - o[0])[2] if enclosing else None
        if d['kind'] in ('class', 'interface', 'type', 'struct', 'trait', 'module', 'enum') and d['cls']:
            d['cls'] = None   # nested classes are kept top-level
        hdr = [x for x in walk(n) if x.end_byte <= d['name_node'].start_byte and 'identifier' in x.type and not x.children]
        d['header_ids'] = [x.text.decode() for x in hdr]
        body = n.child_by_field_name('body')
        if body is not None:
            d['bases'] = [x.text.decode() for x in walk(n) if d['name_node'].end_byte <= x.start_byte < body.start_byte
                          and 'identifier' in x.type and not x.children]
        else:
            d['bases'] = []
    # imports: outermost import-like nodes anywhere in the file
    stack = [root]
    while stack:
        n = stack.pop()
        if n is not root and IMPORT_NODE.search(n.type) and n.type not in ('export_clause',):
            if len(top_strings(n)) >= 2:                # import block holding several imports: read each one
                stack.extend(n.children)
                continue
            if c.get('use_tree'):
                for imp in read_use(n.text.decode('utf-8', 'replace')):
                    fi.imports.append(imp)
                    fi.imported_names.update(imp['names'] or imp['aliases'])
                continue
            imp = read_import(n)
            if imp:
                fi.imports.append(imp)
                fi.imported_names.update(imp['names'] or [re.split(r'[./:\\]+', imp['spec'])[-1]])
            if not n.type.startswith('export') or imp:
                continue
        stack.extend(n.children)


def read_require(call, spec):
    """`const x = require('./y')`, `const {a, b: c} = require('./y')`, `const z = require('./y').z`."""
    imp, p, member = dict(spec=spec, names=[], star=False, aliases={}), call.parent, None
    if p is not None and p.type == 'member_expression':
        member, p = p.child_by_field_name('property').text.decode(), p.parent
    target = p and (p.child_by_field_name('name') if p.type == 'variable_declarator' else
                    p.child_by_field_name('left') if p.type == 'assignment_expression' else None)
    if target is None:
        imp['aliases']['(require)'] = '*'                  # used in place: a dependency, but it binds no name
    elif target.type == 'identifier':
        imp['aliases'][target.text.decode()] = member or '*'
        if member == target.text.decode():
            imp['aliases'], imp['names'] = {}, [member]
    elif target.type == 'object_pattern':
        for x in target.named_children:
            if x.type == 'shorthand_property_identifier_pattern':
                imp['names'].append(x.text.decode())
            elif x.type == 'pair_pattern':
                imp['aliases'][x.child_by_field_name('value').text.decode()] = x.child_by_field_name('key').text.decode()
    else:
        imp['aliases']['(require)'] = '*'
    return imp


def read_use(src):
    """Expand a nested `use a::{b::{self, C}, d as e, f::*};` into one import per leaf."""
    src = re.sub(r'//[^\n]*|/\*.*?\*/', '', src, flags=re.S)
    m = re.search(r'\buse\s+(.*?);?\s*$', src, re.S)
    res = []

    def expand(prefix, t):
        t = t.strip()
        if not t:
            return
        head, brace, rest = t.partition('{')
        if brace:
            depth, part = 0, ''
            for ch in rest.rsplit('}', 1)[0] + ',':
                if ch == ',' and depth == 0:
                    expand(prefix + [x for x in re.split(r'\s*::\s*', head.strip()) if x], part)
                    part = ''
                    continue
                depth += (ch == '{') - (ch == '}')
                part += ch
            return
        path, _, alias = t.partition(' as ')
        segs = prefix + [x.strip() for x in path.split('::') if x.strip()]
        leaf = segs.pop() if segs else ''
        if leaf == 'self' and segs:
            leaf = segs.pop()
        if leaf == '*':
            res.append(dict(spec='::'.join(segs), names=[], star=True, aliases={'*': '*'}))
        elif not segs:
            res.append(dict(spec=leaf, names=[], star=False, aliases={alias.strip() or leaf: '*'}))
        elif alias:
            res.append(dict(spec='::'.join(segs), names=[], star=False, aliases={alias.strip(): leaf}))
        else:
            res.append(dict(spec='::'.join(segs), names=[leaf], star=False, aliases={}))
    if m:
        expand([], m.group(1))
    return res


def top_strings(n):
    return [x for x in walk(n) if 'string' in x.type and x.type not in ('string_fragment', 'string_content')
            and (x.parent is None or 'string' not in x.parent.type)]


def read_import(n):
    strs = top_strings(n)
    paths = [x for x in walk(n) if PATH_NODE.search(x.type) and (x.parent is None or not PATH_NODE.search(x.parent.type))]
    if strs:
        spec_node = strs[0]
        spec = spec_node.text.decode().strip('\'"`')
    elif paths:
        spec_node = paths[0]
        spec = re.split(r'::\{|\{', spec_node.text.decode())[0]
    else:
        return None
    if n.type.startswith('export') and not strs:
        return None
    names, mod_alias = [], None
    for x in walk(n):
        if 'identifier' in x.type and not x.children and not (spec_node.start_byte <= x.start_byte < spec_node.end_byte):
            if x.end_byte <= spec_node.start_byte and not any(c.type == 'as' for c in x.parent.children) \
                    and x.parent.type not in ('named_imports', 'import_specifier'):
                mod_alias = x.text.decode()                # `alias "path"` / `import Default from "path"`
            else:
                names.append(x.text.decode())
    if paths and strs is not None and not strs:   # e.g. python `from a import b`, rust `use a::{b, c}`
        for p in paths[1:]:
            names.append(p.text.decode().split('.')[-1])
        inner = re.search(r'\{([^}]*)\}', paths[0].text.decode())
        if inner:
            names += [x.strip().split(' as ')[-1] for x in inner.group(1).split(',') if x.strip()]
    aliases = {}
    for x in walk(n):
        kids = x.children
        for i, k in enumerate(kids):
            if k.type == 'as' and i + 1 < len(kids):
                alias = kids[i + 1].text.decode()
                orig = kids[i - 1].text.decode().split('.')[-1] if i > 0 else '*'
                aliases[alias] = orig
    star = '*' in n.text.decode() and not names
    if mod_alias:
        aliases[mod_alias] = '*'
    return dict(spec=spec, names=list(dict.fromkeys(names)), star=star, aliases=aliases)


infos = [FileInfo(f) for f in files]
for fi in infos:
    extract(fi)

# ---------------------------------------------------------------- modules and symbols
modules, symbols, body_of = {}, {}, {}
mod_files = defaultdict(list)
for fi in infos:
    mod_files[fi.mod].append(fi)
for m, fis in mod_files.items():
    f0 = fis[0]
    is_dir = LANGS[f0.lang].get('module') == 'dir'
    modules[m] = dict(file=os.path.dirname(f0.file) if is_dir else f0.file, lang=f0.lang,
                      doc=next((x.doc for x in fis if x.doc), ''), lines=sum(nlines[x.file] for x in fis),
                      area=AREA[f0.file], files=[x.file for x in fis] if is_dir else None,
                      is_pkg=is_dir or os.path.splitext(os.path.basename(f0.file))[0] in LANGS[f0.lang].get('index', []))

CLASSLIKE = ('class', 'interface', 'type', 'struct', 'trait', 'enum')
for fi in infos:
    classes_here = {d['name'] for x in mod_files[fi.mod] for d in x.defs if d['kind'] in CLASSLIKE}
    lines = text[fi.file].split('\n')
    for d in fi.defs:
        if d['kind'] not in CLASSLIKE + ('function', 'method'):
            continue
        cls = d['cls']
        recv = None
        if cls is None and d['kind'] in ('method', 'function'):   # receiver-style methods: func (m *T) Name()
            hdr_types = [h for h in d['header_ids'] if h in classes_here]
            if hdr_types:
                cls = hdr_types[-1]
                recv = next((h for h in d['header_ids'] if h not in classes_here), None)
        kind = 'class' if d['kind'] in CLASSLIKE else ('method' if cls else 'function')
        sid = f'{fi.mod}.{cls}.{d["name"]}' if cls else f'{fi.mod}.{d["name"]}'
        if sid in symbols and symbols[sid]['end'] - symbols[sid]['line'] >= d['node'].end_point[0] - d['node'].start_point[0]:
            continue   # keep the larger of duplicate definitions (overloads, declarations)
        start, end = d['node'].start_point[0] + 1, d['node'].end_point[0] + 1
        symbols[sid] = dict(kind=kind, mod=fi.mod, file=fi.file, name=d['name'], cls=cls, line=start, end=end,
                            doc=d['doc'], bases=d['bases'] if kind == 'class' else [],
                            src='\n'.join(lines[start - 1:end]))
        body_of[sid] = (fi, d['node'], recv)

# ---------------------------------------------------------------- import resolution by path suffix
mod_segments = {m: m.split('.') for m in modules}
by_last = defaultdict(list)
for m, segs in mod_segments.items():
    by_last[segs[-1]].append(m)


def common_prefix(a, b):
    n = 0
    for x, y in zip(a.split('.'), b.split('.')):
        if x != y:
            break
        n += 1
    return n


LEARNED_PREFIXES = set()


def match_module(segs, fi, learn=False):
    """Longest suffix overlap between an import path and a module path.
    Either the module path ends the import path (Go/Java: repo prefix + path) or the import path ends the module
    path (Python/TS aliases: module lives under src/ or similar)."""
    best, best_score = None, None
    for k in range(len(segs), 0, -1):                     # drop trailing segments that name symbols, not files
        tail = segs[:k]
        for m in by_last.get(tail[-1], []):
            ms = mod_segments[m]
            n = 0
            while n < len(tail) and n < len(ms) and ms[-1 - n] == tail[-1 - n]:
                n += 1
            prefix = tuple(tail[:len(tail) - n])
            top_level = len(ms) == 1 or '.'.join(ms[:-1]) not in modules
            ok = (n == len(tail) and (n >= 2 or (len(segs) == 1 and top_level))) or \
                 (n == len(ms) and (n >= 2 or prefix in LEARNED_PREFIXES))
            if ok:
                if learn and n == len(ms) and prefix:
                    LEARNED_PREFIXES.add(prefix)
                score = (n, common_prefix(m, fi.mod), -len(ms))
                if best_score is None or score > best_score:
                    best, best_score = m, score
        if best:
            return best
    return None


def package_roots():
    """Name of each package in the repository -> its root module, read from the manifest named in languages.json."""
    roots = {}
    for conf in {c['package_file']: c for c in LANGS.values() if c.get('package_file')}.values():
        dirs = {os.path.dirname(f) for f in files if EXT2LANG[os.path.splitext(f)[1].lower()] in LANGS and LANGS[lang_of(f)] is conf}
        seen = set()
        for d in sorted(dirs):
            while d not in seen:
                seen.add(d)
                p = os.path.join(repo, d, conf['package_file'])
                if inside(repo, p) and os.path.isfile(p):
                    m = re.search(r'^\s*name\s*=\s*"([^"]+)"', open(p, encoding='utf-8', errors='replace').read(), re.M)
                    root = next((r for r in (dotted(os.path.join(d, x)) for x in conf['package_root']) if r in modules), None)
                    if m and root:
                        roots[m.group(1).replace('-', '_')] = (root, d)
                d = os.path.dirname(d)
    return roots


def resolve_use(spec, fi):
    """crate::a::b, super::a, self::a, other_package::a -> the module that holds the last part that is a module."""
    segs = spec.split('::')
    home = max(((d, r) for r, d in PACKAGES.values() if fi.file.startswith(d + '/' if d else '')), key=lambda x: len(x[0]), default=None)
    first, rest = segs[0], segs[1:]
    if first == 'crate':
        here = home and home[1]
    elif first in ('self', 'super'):
        here = fi.mod
        while first == 'super' or first == 'self':
            if first == 'super':
                here = here.rpartition('.')[0]
            first, rest = (rest[0], rest[1:]) if rest and rest[0] == 'super' else ('', rest)
    elif first in PACKAGES:
        here = PACKAGES[first][0]
    elif f'{fi.mod}.{first}' in modules:                   # a child module named without self::
        here, rest = fi.mod, segs
    else:
        return None
    if not here:
        return None
    base = modules[here]['file'].rsplit('/', 1)[0] if here in modules and here in {r for r, _ in PACKAGES.values()} else None
    at = dotted(base) if base is not None else here        # a package root (src/main.rs) has its modules beside it
    best = here
    for x in rest:
        at = f'{at}.{x}' if at else x
        if at not in modules:
            break
        best = at
    return best if best in modules else None


PACKAGES = package_roots()


def resolve_spec(spec, fi, learn=False):
    if LANGS[fi.lang].get('use_tree'):
        return resolve_use(spec, fi)
    if spec.startswith('.'):
        if '/' in spec:                                   # ./x, ../x/y
            base = os.path.normpath(os.path.join(os.path.dirname(fi.file), spec))
            base = re.sub(r'\.(js|jsx|ts|tsx|mjs|cjs)$', '', base)
            cand = dotted(base)
        else:                                             # .x, ..x
            lvl = len(spec) - len(spec.lstrip('.'))
            base = os.path.dirname(fi.file)
            for _ in range(lvl - 1):
                base = os.path.dirname(base)
            cand = '.'.join(s for s in dotted(base).split('.') + spec.lstrip('.').split('.') if s)
        return cand if cand in modules else None
    segs = [s for s in re.split(r'[./:\\]+', spec) if re.match(r'^[\w-]+$', s) and s not in ('crate', 'super')]
    if not learn and tuple(segs) in LEARNED_PREFIXES and PKG in modules:
        return PKG                                        # the repo's own root package
    return match_module(segs, fi, learn) if segs else None


for _fi in infos:                                          # pass 1: learn the repo's own import prefixes (e.g. a Go module path)
    for _imp in _fi.imports:
        resolve_spec(_imp['spec'], _fi, learn=True)


scope = defaultdict(dict)   # scope key (file, or module for dir-modules) -> local name -> ('mod', m) | ('sym', m, name)
star = defaultdict(list)
imports = defaultdict(set)
skey = lambda fi: fi.mod if LANGS[fi.lang].get('module') == 'dir' else fi.file
for fi in infos:
    sc = scope[skey(fi)]
    for imp in fi.imports:
        t = resolve_spec(imp['spec'], fi)
        if not t:
            continue
        imports[fi.mod].add(t)
        if imp['star']:
            star[fi.mod].append(t)
        bound = imp['names'] or ([] if imp['aliases'] else [mod_segments[t][-1]])
        for nm in bound:
            sub = f'{t}.{nm}'
            if sub in modules:
                sc[nm] = ('mod', sub)
                imports[fi.mod].add(sub)
            elif sub in symbols or nm != mod_segments[t][-1] and imp['names']:
                sc[nm] = ('sym', t, nm)
            else:
                sc[nm] = ('mod', t)
        for alias, orig in imp['aliases'].items():
            if orig == '*' or f'{t}.{orig}' in modules:
                sc[alias] = ('mod', f'{t}.{orig}' if f'{t}.{orig}' in modules else t)
            elif alias != orig:
                sc[alias] = ('sym', t, orig)


def file_scope(fi):
    return scope[skey(fi)]


def lookup(mod, name, depth=0):
    if f'{mod}.{name}' in symbols:
        return f'{mod}.{name}'
    tail = mod.split('.')[-1]
    if f'{mod}.{tail}.{name}' in symbols:                 # file named after its class (Java): Foo.java -> Foo.bar
        return f'{mod}.{tail}.{name}'
    if depth > 3:
        return None
    for fi in mod_files.get(mod, []):
        v = file_scope(fi).get(name)
        if v and v[0] == 'sym' and (v[1], v[2]) != (mod, name):
            r = lookup(v[1], v[2], depth + 1)
            if r:
                return r
    for t in star.get(mod, []):
        r = lookup(t, name, depth + 1)
        if r:
            return r
    return None


def default_of(mod):
    """What calling the module itself means: the function or class it exports as a whole."""
    for fi in mod_files.get(mod, []):
        if fi.default and f'{mod}.{fi.default}' in symbols:
            return f'{mod}.{fi.default}'
    return None


def resolve_name(fi, name):
    if f'{fi.mod}.{name}' in symbols:
        return f'{fi.mod}.{name}', 'scope'
    v = file_scope(fi).get(name)
    if v and v[0] == 'sym':
        r = lookup(v[1], v[2])
        return (r, 'import') if r else (None, None)
    if v and v[0] == 'mod':
        r = lookup(v[1], name) or default_of(v[1])        # Java: import a.b.Foo; Foo(...) / Foo.x
        return (r, 'import') if r else (None, None)
    if LANGS[fi.lang].get('namespace') == 'dir' or LANGS[fi.lang].get('module') == 'dir':
        r = sibling_names.get((os.path.dirname(fi.file), name))  # same package: visible without import
        if r:
            return r, 'scope'
    return None, None


sibling_names = {}
for _sid, _s in symbols.items():
    if not _s['cls']:
        sibling_names.setdefault((os.path.dirname(_s['file']), _s['name']), _sid)
for _sid, _s in symbols.items():                          # Java: class Foo in Foo.java is addressed as Foo
    if _s['kind'] == 'class':
        sibling_names[(os.path.dirname(_s['file']), _s['name'])] = _sid


TYPE_WORD = re.compile(r'[A-Za-z_][\w]*')


def class_from_text(fi, t):
    for w in reversed(TYPE_WORD.findall(t)):              # List<User> -> User, *Migrate -> Migrate, a.User -> User
        r = resolve_name(fi, w)[0]
        if r and symbols[r]['kind'] == 'class':
            return r
    return None


def var_type(fi, var, scopes):
    """Type of a local variable, parameter or field, read from its declaration: a type next to the name,
    or a constructor / class call assigned to it. Searched in the caller, then in the enclosing class."""
    for scope_node in scopes:
        for x in walk(scope_node):
            if x.type not in ('identifier', 'field_identifier', 'property_identifier') or x.text.decode() != var:
                continue
            p = x.parent
            for holder in (p, p.parent if p is not None else None):
                if holder is None:
                    continue
                for sib in holder.children:
                    if sib is x or sib is p:
                        continue
                    if 'type' in sib.type and 'arguments' not in sib.type:
                        r = class_from_text(fi, sib.text.decode())
                        if r:
                            return r
                    if re.search(r'new|creation|call', sib.type):
                        callee = sib.child_by_field_name('type') or sib.child_by_field_name('constructor') \
                            or sib.child_by_field_name('function')
                        if callee is not None:
                            r = class_from_text(fi, callee.text.decode())
                            if r:
                                return r
                if holder is p and not re.search(r'declar|parameter|assign|field|binding|spec', p.type):
                    break
    return None


def method_of(cls_id, meth, depth=0):
    if not cls_id or depth > 4:
        return None
    if f'{cls_id}.{meth}' in symbols:
        return f'{cls_id}.{meth}'
    c = symbols.get(cls_id)
    if not c or c['kind'] != 'class':
        return None
    fi = body_of[cls_id][0]
    for b in c.get('bases', []):
        bid = resolve_name(fi, b)[0]
        r = method_of(bid, meth, depth + 1)
        if r:
            return r
    return None


def resolve_attr(fi, obj, attr):
    v = file_scope(fi).get(obj)
    if v and v[0] == 'mod':
        return lookup(v[1], attr)
    cid = resolve_name(fi, obj)[0]
    if cid and symbols[cid]['kind'] == 'class':
        return method_of(cid, attr)
    return None


_params = {}


def params_of(sid):
    if sid not in _params:
        node = body_of[sid][1]
        p = node.child_by_field_name('parameters') or node.child_by_field_name('parameter_list')
        _params[sid] = {x.text.decode() for x in walk(p) if 'identifier' in x.type and not x.children} if p is not None else set()
    return _params[sid]


CTOR = ('__init__', 'constructor', 'new', '__new__')
name_index = defaultdict(list)
for sid, s in symbols.items():
    name_index[s['name']].append(sid)

calls, how_count = {}, defaultdict(int)
for fi in infos:
    defs_here = sorted(((body_of[k][1].start_byte, body_of[k][1].end_byte, k) for k, (f2, n, r) in body_of.items()
                        if f2 is fi and symbols[k]['kind'] != 'class'), key=lambda x: x[0])
    for ref in fi.refs:
        enc = [d for d in defs_here if d[0] <= ref['byte'] < d[1]]
        if not enc:
            continue
        caller = min(enc, key=lambda d: d[1] - d[0])[2]
        s = symbols[caller]
        recv_var = body_of[caller][2]
        cls_id = f"{s['mod']}.{s['cls']}" if s['cls'] else None
        name, recv = ref['name'], ref['recv']
        tgt, how = None, None
        if recv is None:
            tgt, how = resolve_name(fi, name)
            if not tgt and cls_id and LANGS[fi.lang].get('implicit_this'):
                tgt, how = method_of(cls_id, name), 'receiver'
        elif (recv in SELF_NAMES or recv == recv_var) and cls_id:
            tgt, how = method_of(cls_id, name), 'receiver'
        elif recv in SELF_NAMES and f"{s['mod']}.{name}" in symbols:   # methods assigned one by one: app.use = function
            tgt, how = f"{s['mod']}.{name}", 'receiver'
        elif recv != '<expr>':
            tgt, how = resolve_attr(fi, recv, name), 'import'
            if not tgt and ref.get('path') and LANGS[fi.lang].get('use_tree'):
                m = resolve_use(ref['path'], fi)           # a::b::call() written out in full
                tgt = m and (lookup(m, name) or method_of(lookup(m, recv), name))
            if not tgt:
                cls_node = body_of.get(cls_id, (None, None))[1] if cls_id else None
                t = var_type(fi, recv, [body_of[caller][1]] + ([cls_node] if cls_node is not None else []))
                if t:
                    tgt, how = method_of(t, name), 'type'
        if not tgt and len(name) >= 4 and name.lower() not in COMMON_NAMES and recv not in fi.imported_names \
                and name not in fi.imported_names and name not in params_of(caller):
            near = imports[fi.mod] | {fi.mod}
            cands = [k for k in name_index.get(name, []) if symbols[k]['kind'] != 'class'
                     and (symbols[k]['mod'] in near or os.path.dirname(symbols[k]['file']) == os.path.dirname(fi.file))]
            if len(cands) == 1:
                tgt, how = cands[0], 'name'
        if tgt and symbols[tgt]['kind'] == 'class':
            tgt = next((method_of(tgt, c) for c in CTOR if method_of(tgt, c)), tgt)
        if tgt and tgt != caller and (caller, tgt) not in calls:
            calls[(caller, tgt)] = (ref['line'], how)
            how_count[how] += 1

# ---------------------------------------------------------------- areas and output
subs = defaultdict(lambda: dict(mods=[], lines=0, doc='', is_pkg=False))
for m, v in modules.items():
    subs[v['area']]['mods'].append(m)
    subs[v['area']]['lines'] += v['lines']
for a, v in subs.items():
    if a in modules:
        v['doc'], v['is_pkg'] = modules[a]['doc'], modules[a]['is_pkg']
for (a, b), (l, h) in calls.items():                       # a confident call is a dependency even without an import
    if h != 'name':
        imports[symbols[a]['mod']].add(symbols[b]['mod'])
for m in modules:
    imports[m].discard(m)
langs = defaultdict(int)
for fi in infos:
    langs[fi.lang] += 1
data = dict(name=INFO.get('name') or os.path.basename(repo), pkg=PKG, blob=INFO.get('blob', ''), sha=INFO.get('sha', ''),
            prefix=INFO.get('prefix', ''), dirty=INFO.get('dirty', False), date=datetime.date.today().isoformat(),
            skipped=SKIPPED, unsupported=OTHERS, langs=langs, modules=modules, subsystems=subs, symbols=symbols,
            calls=sorted([a, b, l, h] for (a, b), (l, h) in calls.items()),
            imports={k: sorted(v) for k, v in imports.items() if v})
json.dump(data, open(out, 'w'))
specs = sum(len(fi.imports) for fi in infos)
resolved = sum(1 for fi in infos for i in fi.imports if resolve_spec(i['spec'], fi))
print(f'{data["name"]}: {dict(langs)}, {len(modules)} modules, {len(subs)} areas, {len(symbols)} symbols, '
      f'{len(calls)} calls {dict(how_count)}, imports resolved to a repo file {resolved}/{specs}')
if SKIPPED:
    print(f'  skipped: {", ".join(SKIPPED[:12])}' + (f' and {len(SKIPPED) - 12} more' if len(SKIPPED) > 12 else ''))
if OTHERS:
    print(f'  not mapped, language not supported: {", ".join(OTHERS[:8])}')
if not symbols:
    print('  warning: no functions or classes were found, so the map shows files only')
