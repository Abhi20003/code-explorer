"""Write the AI layer: area and file summaries, design notes and walkthroughs. Rebuilds ai.json from the saved replies.

usage: gen_ai.py <repo_root> <graph.json> <ai_dir> cached|spend
  cached  never calls Claude; uses what is saved and writes plan_areas.json: the price range of each missing call
  spend   calls `claude -p` for replies that are missing or whose source changed
"""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from concurrent.futures import ThreadPoolExecutor
from ai_common import Layer, dicts, digest, load, save
from claude_call import UNTRUSTED

repo, graph_path, ai_dir, mode = sys.argv[1:5]
L = Layer(repo, graph_path, ai_dir, mode)
G, S, M, SUB = L.G, L.S, L.M, L.G['subsystems']
CATS = ['Messaging', 'Reliability', 'Concurrency', 'Orchestration', 'Scheduling', 'Storage',
        'Observability', 'Coordination', 'Security', 'Configuration', 'Extensibility']
UTIL = re.compile(r'(^|\.)(utils?|helpers?|_state|exceptions|local|five|constants)(\.|$)')


def numbered(mod, cap):
    return '\n\n'.join(f'----- {f}\n' + '\n'.join(f'{i+1}| {t}' for i, t in enumerate(L.lines(f)))
                       for f in L.mod_files(mod))[:cap]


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

{UNTRUSTED}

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
    at = L.find(n)
    if not at:
        return None
    f, line = at
    return dict(file=f, line=line, mod=L.mod_of.get(f), sym=L.symbol_at(f, line), concept=n.get('concept') or '',
                text=n.get('text') or '', tradeoff=n.get('tradeoff') or '',
                category=n.get('category') if n.get('category') in CATS else 'Configuration')


def sym_index(subs):
    mods = {m for sub in subs for m in SUB[sub]['mods']}
    return '\n'.join(f'{k}  [{s["file"]}:{s["line"]}-{s["end"]}]  {s["doc"][:70]}'
                     for k, s in S.items() if s['mod'] in mods and s['kind'] != 'class')


def verify_steps(steps):
    out = []
    for st in steps:
        s = S.get(st.get('sym'))
        if not s:
            continue
        at = L.find(dict(st, file=s['file']), s['line'], s['end'], least=1)
        out.append(dict(sym=st['sym'], line=at and at[1], title=st.get('title') or '', text=st.get('text') or ''))
    calls = {(a, b) for a, b, *_ in G['calls']}
    for a, b in zip(out, out[1:]):
        b['hop'] = 'call' if (a['sym'], b['sym']) in calls else 'indirect'
    return out


# ---------- 1. areas ----------
TOTAL = sum(v['lines'] for v in SUB.values()) or 1
areas = [s for s in SUB if not UTIL.search(s) and SUB[s]['lines'] >= min(300, 0.03 * TOTAL)]
batches, cur, size = [], [], 0                             # pack small areas into one call; by name, so batches stay the same
for s in sorted(areas):
    if cur and size + SUB[s]['lines'] > 6000:
        batches.append(cur)
        cur, size = [], 0
    cur.append(s)
    size += SUB[s]['lines']
if cur:
    batches.append(cur)


def ask_areas(batch):
    prompt = area_prompt(batch)
    k = min(sum(SUB[s]['lines'] for s in batch), 12000) / 1000
    return L.reply('areas_' + digest(*batch)[:16], prompt, digest(prompt), (0.02 + 0.04 * k, 0.12 + 0.09 * k))


with ThreadPoolExecutor(6) as ex:
    outs = [r for r in ex.map(ask_areas, batches)]
current = {L.raw('areas_' + digest(*b)[:16]) for b in batches}
earlier = [p for p in glob.glob(os.path.join(glob.escape(ai_dir), 'raw', 'areas_*.json')) if p not in current]
if L.spend:
    for p in earlier:                                      # replaced by the replies above
        os.remove(p)
elif None in outs:                                         # areas were split or renamed: show the earlier notes meanwhile
    for r in filter(None, map(load, earlier)):
        outs.append(L.used(r))
        L.stale = True

ai = dict(areas={}, files={}, notes=[], tours=[], prs=[], learn={}, stats=dict(notes_claimed=0, notes_verified=0))
seen = set()
for r in filter(None, outs):
    got = r.get('areas') if isinstance(r.get('areas'), dict) else {}
    for name, a in got.items():
        if not isinstance(a, dict):
            continue
        name = name if name in SUB else next((x for x in SUB if x.endswith('.' + name)), None)
        if name and name not in ai['areas']:
            start = a.get('start_here') if isinstance(a.get('start_here'), list) else []
            ai['areas'][name] = dict(summary=a.get('summary') or '', start_here=[k for k in start if isinstance(k, str) and k in S])
        if isinstance(a.get('files'), dict):
            ai['files'].update({m: t for m, t in a['files'].items() if m in M and isinstance(t, str)})
        for n in dicts(a.get('notes')):
            v = verify_note(n)
            if v and (v['file'], v['line'], v['concept']) in seen:
                continue
            ai['stats']['notes_claimed'] += 1
            if v:
                seen.add((v['file'], v['line'], v['concept']))
                ai['notes'].append(v)
ai['stats']['notes_verified'] = len(ai['notes'])

# ---------- 2. walkthroughs ----------
core, acc = [], 0
for s in sorted(areas, key=lambda s: -SUB[s]['lines']):   # biggest areas covering ~80% of the code
    if acc >= 0.8 * TOTAL or len(core) >= 8:
        break
    core.append(s); acc += SUB[s]['lines']
tour_prompt = f"""You are writing guided walkthroughs for a code explorer of the {G['pkg']} repository (you are running inside its checkout; use Read/Grep to check code). {UNTRUSTED}
Area summaries:
{json.dumps({s: ai['areas'].get(s, {}).get('summary', '') for s in core}, indent=1)}

Symbol index (id [file:lines] doc), the ONLY ids you may use:
{sym_index(core)}

Write 3 walkthroughs an engineer new to this codebase would need on day one: the main end-to-end flows (e.g. what happens from the entry point to the main user action, and the most important data path). Each walkthrough follows the real execution path in order, 6-10 steps. Each step = one symbol from the index plus the one line in it that matters.
Return JSON: {{"tours":[{{"id":"kebab-id","title":"...","question":"the question this answers, as an engineer would ask it","steps":[{{"sym":"<id from index>","line":<int>,"quote":"exact substring of that line","title":"3-6 words","text":"1-3 sentences: what happens here and what hands off to the next step. If the next step is reached indirectly (callback, message over the broker, another process) say so."}}]}}]}}
{RULES}"""
source = digest(*(f + '\n' + '\n'.join(L.lines(f)) for s in sorted(core) for m in sorted(SUB[s]['mods']) for f in L.mod_files(m)))
tr = L.reply('tours', tour_prompt, digest(tour_prompt.split('Symbol index')[1], source), (0.05, 0.50), tools=True) if core else None
used = set()
for i, t in enumerate(dicts((tr or {}).get('tours'))):
    steps = verify_steps(dicts(t.get('steps')))
    if not steps:
        continue
    slug = re.sub(r'[^a-z0-9]+', '-', str(t.get('id') or '').lower()).strip('-')[:60] or f'tour-{i + 1}'   # becomes a file name
    while slug in used:
        slug += '-2'
    used.add(slug)
    ai['tours'].append(dict(id=slug, title=t.get('title') or slug, question=t.get('question') or '', steps=steps))

previous = load(os.path.join(ai_dir, 'ai.json'), {})
ai['prs'], ai['learn'] = previous.get('prs', []), previous.get('learn', {})      # gen_learn.py rebuilds these
ai['stale'], ai['revs'] = L.stale, sorted(r[:7] for r in L.revs if r)
ai['stats']['cost'] = L.cost
save(os.path.join(ai_dir, 'ai.json'), ai)
if not L.spend:
    save(os.path.join(ai_dir, 'plan_areas.json'), L.plan)
if ai['areas'] or L.spend:
    st = ai['stats']
    steps = [s for t in ai['tours'] for s in t['steps']]
    print(f"notes verified {st['notes_verified']}/{st['notes_claimed']}, tours {len(ai['tours'])}, tour steps with verified line "
          f"{sum(1 for s in steps if s['line'])}/{len(steps)}, cost of this run ${L.spent:.2f}"
          + (' (some are older than the code)' if L.stale else ''))
