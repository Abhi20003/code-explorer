"""Generate the AI layer (area/file summaries, concept notes, walkthroughs, PR story) with `claude -p`,
then verify every code citation against the source. Writes ai.json.

usage: python3 gen_ai.py <repo_root> <graph.json> <out_dir> [pr_number pr_diff]
"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_call import ask
from concurrent.futures import ThreadPoolExecutor

repo, graph_path, out_dir = sys.argv[1:4]
pr = sys.argv[4:6]
G = json.load(open(graph_path))
S, M, SUB = G['symbols'], G['modules'], G['subsystems']
os.makedirs(f'{out_dir}/raw', exist_ok=True)
CATS = ['Messaging', 'Reliability', 'Concurrency', 'Orchestration', 'Scheduling', 'Storage',
        'Observability', 'Coordination', 'Security', 'Configuration', 'Extensibility']
UTIL = re.compile(r'(^|\.)(utils?|helpers?|_state|exceptions|local|five|constants)(\.|$)')
src_cache = {}

def lines_of(file):
    if file not in src_cache:
        src_cache[file] = open(os.path.join(repo, file), encoding='utf-8').read().splitlines()
    return src_cache[file]

def claude(name, prompt, tools=False):
    path = f'{out_dir}/raw/{name}.json'
    if os.path.exists(path):
        return json.load(open(path))
    body = ask(prompt, repo, tools)
    json.dump(body, open(path, 'w'), indent=1)
    return body

def mod_files(mod):
    return M[mod].get('files') or [M[mod]['file']]

def numbered(mod, cap):
    return '\n\n'.join(f'----- {f}\n' + '\n'.join(f'{i+1}| {t}' for i, t in enumerate(lines_of(f)))
                       for f in mod_files(mod))[:cap]

RULES = f"""Rules for citations: every note must cite ONE line by "file" (repo-relative path), "line" (1-based, as numbered in the source above) and "quote" (an exact substring of that line, at least 12 characters, copied verbatim). Notes whose quote does not match the source are discarded automatically, so copy carefully. "category" must be one of {CATS}.
Audience: a working software engineer at a company who has to change this code, not a student. Be concrete and short. No marketing words. Return ONLY one JSON object, no prose around it."""

def area_prompt(subs):
    mods = sorted(m for sub in subs for m in SUB[sub]['mods'])
    budget, parts = 380_000, []
    for m in mods:
        body = numbered(m, budget)
        budget -= len(body)
        parts.append(f'===== {M[m]["file"]} (module {m}) =====\n{body}')
        if budget <= 0:
            break
    return f"""You are writing the navigation layer for a code explorer. Below is the full source of the area(s) {subs} of the {G['name']} repository.

{chr(10).join(parts)}

Return JSON:
{{"areas": {{"<area name, one entry for each of {subs}>": {{
   "summary": "2-3 sentences: what this area is responsible for and how it fits in the system",
   "start_here": ["up to 3 symbol ids (module.Class.method or module.function) an engineer should read first"],
   "files": {{"<module name>": "one sentence: what this file does / why you'd open it"}}  (one entry per module in the area),
   "notes": [up to 10 objects {{"file","line","quote","concept","category","text","tradeoff"}}]}}}}}}
"notes" mark the lines where an important design mechanism actually lives (e.g. locking and thread safety, retries, caching, persistence and file formats, validation, singletons and shared state, scheduling, fan-out). Only mark what is really in the code. "concept" is a 2-5 word name, "text" one or two sentences on what the line does and why it matters when you change it, "tradeoff" one sentence or "".
{RULES}"""

def verify_note(n):
    f, ln, q = n.get('file', ''), n.get('line'), n.get('quote', '')
    if not (isinstance(ln, int) and os.path.exists(os.path.join(repo, f)) and len(q) >= 8):
        return None
    ls = lines_of(f)
    for cand in [ln] + [ln + d for d in (-1, 1, -2, 2, -3, 3)]:
        if 1 <= cand <= len(ls) and q.strip() in ls[cand - 1]:
            mod = next((m for m, v in M.items() if f in mod_files(m)), None)
            sym = max((k for k, s in S.items() if s.get('file', M[s['mod']]['file']) == f and s['line'] <= cand <= s['end']),
                      key=lambda k: S[k]['line'], default=None)
            return dict(n, line=cand, mod=mod, sym=sym,
                        category=n.get('category') if n.get('category') in CATS else 'Configuration')
    return None

def sym_index(subs):
    rows = []
    for k, s in S.items():
        if any(s['mod'] == m for sub in subs for m in SUB[sub]['mods']) and s['kind'] != 'class':
            rows.append(f'{k}  [{s.get("file") or M[s["mod"]]["file"]}:{s["line"]}-{s["end"]}]  {s["doc"][:70]}')
    return '\n'.join(rows)

def verify_steps(steps):
    out = []
    for st in steps:
        sid = st.get('sym')
        if sid not in S:
            st['_dropped'] = 'unknown symbol'
            continue
        s = S[sid]
        ln, q = st.get('line'), st.get('quote', '')
        ls = lines_of(s.get('file') or M[s['mod']]['file'])
        hit = None
        if isinstance(ln, int) and q:
            for cand in [ln] + [ln + d for d in (-1, 1, -2, 2, -3, 3)]:
                if s['line'] <= cand <= s['end'] and q.strip() in ls[cand - 1]:
                    hit = cand
                    break
        out.append(dict(sym=sid, line=hit, title=st.get('title', ''), text=st.get('text', '')))
    calls = {(a, b) for a, b, *_ in G['calls']}
    for a, b in zip(out, out[1:]):
        b['hop'] = 'call' if (a['sym'], b['sym']) in calls else 'indirect'
    return out

# ---------- 1. areas ----------
TOTAL = sum(v['lines'] for v in SUB.values()) or 1
areas = [s for s in SUB if not UTIL.search(s) and SUB[s]['lines'] >= min(300, 0.03 * TOTAL)]
batches, cur, size = [], [], 0                             # pack small areas into one call
for s in sorted(areas, key=lambda s: SUB[s]['lines']):
    if cur and size + SUB[s]['lines'] > 6000:
        batches.append(cur); cur, size = [], 0
    cur.append(s); size += SUB[s]['lines']
if cur:
    batches.append(cur)
print('areas:', len(areas), 'in', len(batches), 'calls', flush=True)
with ThreadPoolExecutor(6) as ex:
    outs = list(ex.map(lambda b: claude('areas_' + '+'.join(b)[:120], area_prompt(b)), batches))
res = {}
for b, r in zip(batches, outs):
    got = r.get('areas', {b[0]: r} if 'summary' in r else {})
    got = {k if k in SUB else next((a for a in b if a.endswith(k) or k.endswith(a.split('.')[-1])), k): v for k, v in got.items()}
    for a in b:
        res[a] = dict(got.get(a, {}), _cost=0)
    res[b[0]]['_cost'] = r.get('_cost') or 0

ai = dict(areas={}, files={}, notes=[], tours=[], prs=[], stats=dict(notes_claimed=0, notes_verified=0, cost=0.0))
for s, r in res.items():
    ai['stats']['cost'] += r.get('_cost') or 0
    ai['areas'][s] = dict(summary=r.get('summary', ''), start_here=[k for k in r.get('start_here', []) if k in S])
    ai['files'].update({m: t for m, t in r.get('files', {}).items() if m in M})
    for n in r.get('notes', []):
        ai['stats']['notes_claimed'] += 1
        v = verify_note(n)
        if v:
            ai['notes'].append(v)
ai['stats']['notes_verified'] = len(ai['notes'])

# ---------- 2. walkthroughs ----------
core, acc = [], 0
for s in sorted(areas, key=lambda s: -SUB[s]['lines']):   # biggest areas covering ~80% of the code
    if acc >= 0.8 * TOTAL or len(core) >= 8:
        break
    core.append(s); acc += SUB[s]['lines']
tour_prompt = f"""You are writing guided walkthroughs for a code explorer of the {G['pkg']} repository (you are running inside its checkout; use Read/Grep to check code).
Area summaries:
{json.dumps({s: ai['areas'][s]['summary'] for s in core}, indent=1)}

Symbol index (id [file:lines] doc), the ONLY ids you may use:
{sym_index(core)}

Write 3 walkthroughs an engineer new to this codebase would need on day one: the main end-to-end flows (e.g. what happens from the entry point to the main user action, and the most important data path). Each walkthrough follows the real execution path in order, 6-10 steps. Each step = one symbol from the index plus the one line in it that matters.
Return JSON: {{"tours":[{{"id":"kebab-id","title":"...","question":"the question this answers, as an engineer would ask it","steps":[{{"sym":"<id from index>","line":<int>,"quote":"exact substring of that line","title":"3-6 words","text":"1-3 sentences: what happens here and what hands off to the next step. If the next step is reached indirectly (callback, message over the broker, another process) say so."}}]}}]}}
{RULES}"""
tr = claude('tours', tour_prompt, tools=True)
ai['stats']['cost'] += tr.get('_cost') or 0
for t in tr.get('tours', []):
    t['steps'] = verify_steps(t['steps'])
    ai['tours'].append(t)

# ---------- 3. PR ----------
if pr:
    num, diff_path = pr
    diff = open(diff_path).read()
    changed = {}
    cur_file = None
    for line in diff.splitlines():
        if line.startswith('+++ b/'):
            cur_file = line[6:]
        elif line.startswith('@@'):
            n = int(re.search(r'\+(\d+)', line).group(1))
        elif cur_file and not line.startswith(('---', 'diff', 'index')):
            if line.startswith('+'):
                changed.setdefault(cur_file, []).append((n, line[1:]))
                n += 1
            elif not line.startswith('-'):
                n += 1
    added = {}
    for f, rows in changed.items():
        mod = next((m for m in M if f in mod_files(m)), None)
        if not mod:
            continue
        ls = lines_of(f)
        for n, text in rows:
            if not (n <= len(ls) and ls[n - 1] == text):     # later commits moved the line: find the nearest copy
                near = [i + 1 for i in range(max(0, n - 60), min(len(ls), n + 60)) if ls[i] == text and text.strip()]
                n = min(near, key=lambda i: abs(i - n)) if near else None
            if n:
                sid = max((k for k, s in S.items() if s.get('file') == f and s['line'] <= n <= s['end']),
                          key=lambda k: S[k]['line'], default=mod)
                added.setdefault(sid, []).append(n)
    label = f'#{num}' if num.isdigit() else f'commit {num[:7]}'
    pr_prompt = f"""You are explaining a merged change ({label}) to an engineer who has to own this code next. You are running inside the repository checkout (at or after this change); use Read/Grep to look at surrounding code, callers and tests.
Diff:
{diff[:60000]}

Symbols changed (id -> added line numbers in the current checkout): {json.dumps(added)}
Symbol index you may use for steps: ids above plus any of:
{sym_index(core)[:40000]}

Return JSON: {{"title":"what this change does, in plain words (not the commit message)","tldr":"2 sentences, plain words: the problem or feature and how the change addresses it",
"steps":[5-8 steps telling the story in execution order: what was broken and where, then each change, then why it is sufficient. Each {{"sym","line","quote","title","text"}}. Include unchanged code when it is needed to understand the change.],
"risks":[up to 5 {{"text":"what to double-check and why, concrete","file","line","quote","severity":"high|medium|low"}} items a careful reviewer would raise: untested paths, behaviour changes for other callers, assumptions. Verify each by reading the code; do not speculate.]}}
{RULES}"""
    p = claude(f'pr_{num}', pr_prompt, tools=True)
    ai['stats']['cost'] += p.get('_cost') or 0
    risks = []
    for r in p.get('risks', []):
        v = verify_note(dict(r, concept='risk', category='Reliability'))
        risks.append(dict(text=r.get('text'), severity=r.get('severity', 'medium'),
                          sym=v and v['sym'], line=v and v['line']))
    ai['prs'].append(dict(id=f'pr-{num}', number=num, label=label, title=p.get('title'), tldr=p.get('tldr'),
                          steps=verify_steps(p.get('steps', [])), risks=risks, added=added))

json.dump(ai, open(f'{out_dir}/ai.json', 'w'), indent=1)
st = ai['stats']
print(f"notes verified {st['notes_verified']}/{st['notes_claimed']}, tours {len(ai['tours'])}, "
      f"tour steps with verified line {sum(1 for t in ai['tours'] for s in t['steps'] if s['line'])}/"
      f"{sum(len(t['steps']) for t in ai['tours'])}, cost ${st['cost']:.2f}")
