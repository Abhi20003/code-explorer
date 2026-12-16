"""Render every PR design page (ai['learn']) and walkthrough page (ai['tours']) as standalone scrolling pages.
Code snippets are cut from the graph's symbol sources; each links back into the explorer at that line.

usage: render_pages.py <graph.json> <ai.json> <out_dir> <explorer.html (relative to out_dir)>
"""
import json, os, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from page import build
from page import write as save

graph_path, ai_path, out_dir, explorer = sys.argv[1:5]
if not os.path.exists(ai_path):
    sys.exit()
G, AI = json.load(open(graph_path)), json.load(open(ai_path))
S, M, SUB = G['symbols'], G['modules'], G['subsystems']
HL = {'tsx': 'typescript'}
REPO = G.get('name') or G['pkg']


def short(sid):
    s = S[sid]
    return f"{s['cls']}.{s['name']}" if s['cls'] else s['name']


def area(sid):
    a = M[S[sid]['mod']]['area']
    return '(top level)' if a == G['pkg'] else a.replace(G['pkg'] + '.', '')


EXT_LANG = {'.py': 'python', '.go': 'go', '.java': 'java', '.js': 'javascript', '.mjs': 'javascript', '.ts': 'typescript',
            '.tsx': 'typescript', '.rs': 'rust', '.sh': 'bash', '.html': 'xml', '.json': 'json', '.yml': 'yaml',
            '.yaml': 'yaml', '.toml': 'ini', '.md': 'markdown', '.sql': 'sql', '.mod': 'go'}


def file_snip(c, added_by_file):
    """A cited line outside parsed code: show the stored slice, link to the file on GitHub when the repo has one."""
    f, start, lines = c['file'], c['start'], c['lines']
    blob = G.get('blob') or ''
    return dict(file=f, where=f'line {c["line"]}', start=start, lines=lines, focus=c['line'],
                lang=EXT_LANG.get(os.path.splitext(f)[1], 'plaintext'),
                added=sorted(n for n in added_by_file.get(f, ()) if start <= n < start + len(lines)),
                href=f"{blob}{urllib.parse.quote(f)}#L{c['line']}" if blob else '', link='View file ↗')


def snip(c, added_by_file, pr_id=None):
    if not c.get('sym'):
        return file_snip(c, added_by_file)
    s = S[c['sym']]
    line = c.get('line') or s['line']
    src = s['src'].split('\n')
    a, b = max(0, line - s['line'] - 6), min(len(src), line - s['line'] + 8)
    state = {'t': 'sym', 'id': c['sym'], 'line': line}
    if pr_id:
        state['pr'] = pr_id
    return dict(file=s['file'], where=short(c['sym']), start=s['line'] + a, lines=src[a:b], focus=line,
                lang=HL.get(M[s['mod']]['lang'], M[s['mod']]['lang']),
                added=sorted(n for n in added_by_file.get(s['file'], ()) if s['line'] + a <= n < s['line'] + b),
                href=f"{explorer}#{urllib.parse.quote(json.dumps(state, separators=(',', ':')))}")


made = set()


def write(name, page):
    made.add(name)
    size = save(os.path.join(out_dir, name), build('page_template.html', ['fonts-sans.css', 'fonts-serif.css'], page=page))
    print(f"{os.path.join(out_dir, name)} ({size} KB, {len(page['snips'])} code snippets)")


for pr_id, L in (AI.get('learn') or {}).items():
    pr = next(p for p in AI['prs'] if p['id'] == pr_id)
    added = {}
    for k, lines in (pr.get('added') or {}).items():
        added.setdefault(S[k]['file'] if k in S else M[k]['file'], set()).update(lines)
    snips = {}
    for b in L['boxes']:
        if b.get('code'):
            snips['b:' + b['id']] = snip(b['code'], added, pr_id)
    for i, p in enumerate(L['patterns']):
        if p.get('elsewhere'):
            snips[f'p:{i}'] = snip(p['elsewhere'], added, pr_id)
    for i, q in enumerate(L['quiz']):
        if q.get('code'):
            snips[f'q:{i}'] = snip(q['code'], added, pr_id)
    label = pr.get('label') or f"#{pr['number']}"
    write(f'learn-{pr_id}.html', dict(kind='pr', repo=REPO, explorer=explorer, snips=snips, learn=L,
                                      label=label if label.startswith('commit') else f'Pull request {label}'))

for t in AI.get('tours') or []:
    steps = [st for st in t['steps'] if st.get('sym') in S]
    boxes, snips = [], {}
    for i, st in enumerate(steps):
        bid = f's{i}'
        boxes.append(dict(id=bid, label=st['title'], sub=short(st['sym']), group=area(st['sym']), status='unchanged',
                          what=st['text'], why='', pattern='', watch_out='',
                          hop='Called directly by the previous step.' if st.get('hop') == 'call' and i else ''))
        snips['b:' + bid] = snip(st, {})
    ids = [b['id'] for b in boxes]
    links = [dict(**{'from': a, 'to': b}, label='calls' if steps[j + 1].get('hop') == 'call' else '')
             for j, (a, b) in enumerate(zip(ids, ids[1:]))]
    verified = sum(1 for st in steps if st.get('line'))
    L = dict(title=t['title'], problem=t.get('question') or '', idea='', boxes=boxes, links=links, after_path=ids,
             before_path=[], patterns=[], decisions=[], quiz=[], verified=[verified, len(steps)])
    write(f"tour-{t['id']}.html", dict(kind='tour', repo=REPO, explorer=explorer, snips=snips, learn=L, label='Walkthrough'))

listing = os.path.join(os.path.dirname(ai_path), 'pages.json')             # drop walkthrough pages that no longer exist
earlier = json.load(open(listing)) if os.path.exists(listing) else []
for name in set(earlier) - made:
    if os.path.basename(name) == name and name.startswith('tour-') and os.path.exists(os.path.join(out_dir, name)):
        os.remove(os.path.join(out_dir, name))
json.dump(sorted(made), open(listing, 'w'))
