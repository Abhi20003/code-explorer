"""Write the design page of a change: a concept diagram of the mechanism, the patterns and decisions behind it, and
self-check questions. Rebuilds ai.json's change pages from the saved replies, so earlier pages stay available.

usage: gen_learn.py <repo_root> <graph.json> <ai_dir> cached|spend [change id]
"""
import glob, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_common import Layer, dicts, digest, load, save
from claude_call import UNTRUSTED

repo, graph_path, ai_dir, mode, wanted = (sys.argv[1:] + [''])[:5]
L = Layer(repo, graph_path, ai_dir, mode)
S, M = L.S, L.M
AI = load(os.path.join(ai_dir, 'ai.json'))
before = {p['id']: p for p in dicts(AI.get('prs')) if 'id' in p}


def make_prompt(aim, diff):
    return f"""You are teaching a software engineer the design of a change they shipped (an AI assistant wrote much of the code).
Goal: after this, they understand the concepts, the mechanism, and the design patterns precisely enough to explain and defend the change in a design discussion.
You are running inside the repository checkout at or after this change; use Read/Grep to read surrounding code, callers and tests before you answer.
{UNTRUSTED}

Stated aim of the change (PR description or commit message):
<description>
{aim[:6000]}
</description>

Diff:
<diff>
{diff[:60000]}
</diff>

Return ONE JSON object:
{{"title": "plain title, what the change does",
 "problem": "2-3 sentences: what was wrong or missing before, in terms of concepts, not code",
 "idea": "2-3 sentences: the core idea of the change",
 "boxes": [4-8 boxes for a mechanism diagram. A box is a part of the mechanism (a component, a piece of state, a decision point, an actor), NOT a file.
   {{"id": "short_snake_id", "label": "2-4 words", "status": "new|changed|unchanged",
     "what": "1-2 sentences: what this part is", "why": "1-2 sentences: its role in this change",
     "code": {{"file", "line", "quote"}} the single best line to see it,
     "pattern": "name of the design pattern or concept it embodies, or empty",
     "watch_out": "one sentence: a limit, caveat or misuse, or empty"}}],
 "links": [{{"from": "box id", "to": "box id", "label": "2-4 words"}}] the flow between boxes,
 "before_path": [box ids: how the flow went before the change], "after_path": [box ids: how it goes now],
 "patterns": [2-4 {{"name", "general": "1-2 sentences: the pattern in general terms, so they recognise it in any codebase",
   "here": "1 sentence: how it is used in this change", "elsewhere": {{"file", "line", "quote"}} another place in this repo that uses the same pattern, or null}}],
 "decisions": [2-4 {{"title", "chosen", "alternative": "a realistic alternative", "why": "why the chosen option", "tradeoff"}}],
 "quiz": [3-4 {{"q": "a question a sharp colleague would ask", "a": "2-3 sentence answer", "code": {{"file", "line", "quote"}}}}]}}

Be precise and honest. If the change applies a pattern incorrectly, or does not achieve its stated aim, say so in the boxes' watch_out, the decisions and the quiz: that is part of learning it.
Citations: "file" is repo-relative, "line" is 1-based in the current checkout, "quote" is an exact substring of that line, at least 12 characters. Citations that do not match are discarded.
Return ONLY the JSON object."""


def change_text(cid, name):
    try:
        with open(os.path.join(ai_dir, 'changes', cid, name), encoding='utf-8') as f:
            return f.read()
    except OSError:
        return ''


def added_lines(diff):
    """Lines the change added, as {symbol or module: [line numbers in the current checkout]}."""
    changed, cur, n, pre = {}, None, 0, L.G.get('prefix') or ''
    for line in diff.splitlines():
        if line.startswith('+++ '):
            cur = line[6:].removeprefix(pre) if line.startswith('+++ b/') else None
        elif line.startswith('@@'):
            m = re.search(r'\+(\d+)', line)
            n = int(m.group(1)) if m else 0
        elif cur and line.startswith('+'):
            changed.setdefault(cur, []).append((n, line[1:]))
            n += 1
        elif cur and not line.startswith(('-', '\\')):
            n += 1
    added = {}
    for f, rows in changed.items():
        if f not in L.mod_of:
            continue
        ls = L.lines(f)
        for n, text in rows:
            if not (0 < n <= len(ls) and ls[n - 1] == text):   # later commits moved the line: find the nearest copy
                near = [i + 1 for i in range(max(0, n - 60), min(len(ls), n + 60)) if ls[i] == text and text.strip()]
                n = min(near, key=lambda i: abs(i - n)) if near else None
            if n:
                added.setdefault(L.symbol_at(f, n) or L.mod_of[f], []).append(n)
    return added


class Page:
    """One reply, reduced to the fields the page uses, with ids we choose and citations that were checked."""
    def __init__(self, r):
        self.claimed = self.verified = 0
        rows = dicts(r.get('boxes'))
        ids = {b['id']: f'b{i}' for i, b in enumerate(rows) if isinstance(b.get('id'), str)}
        path = lambda x: [ids[i] for i in x if isinstance(i, str) and i in ids] if isinstance(x, list) else []
        pick = lambda d, *keys: {k: d.get(k) if isinstance(d.get(k), str) else '' for k in keys}
        self.out = dict(
            pick(r, 'title', 'problem', 'idea'),
            boxes=[dict(pick(b, 'label', 'what', 'why', 'pattern', 'watch_out'), id=f'b{i}', code=self.cite(b.get('code')),
                        status=b.get('status') if b.get('status') in ('new', 'changed') else 'unchanged')
                   for i, b in enumerate(rows)],
            links=[{'from': ids[l['from']], 'to': ids[l['to']], 'label': pick(l, 'label')['label']} for l in dicts(r.get('links'))
                   if isinstance(l.get('from'), str) and isinstance(l.get('to'), str) and l['from'] in ids and l['to'] in ids],
            before_path=path(r.get('before_path')), after_path=path(r.get('after_path')),
            patterns=[dict(pick(p, 'name', 'general', 'here'), elsewhere=self.cite(p.get('elsewhere'))) for p in dicts(r.get('patterns'))],
            decisions=[pick(d, 'title', 'chosen', 'alternative', 'why', 'tradeoff') for d in dicts(r.get('decisions'))],
            quiz=[dict(pick(q, 'q', 'a'), code=self.cite(q.get('code'))) for q in dicts(r.get('quiz'))])
        self.out['verified'] = [self.verified, self.claimed]

    def cite(self, c):
        """-> {sym, line}. Lines outside parsed code (templates, scripts, go.mod) keep the file and a slice of its text."""
        if not isinstance(c, dict):
            return None
        self.claimed += 1
        at = L.find(c, least=12)
        if not at:
            return None
        self.verified += 1
        f, line = at
        sym = L.symbol_at(f, line)
        if sym:
            return dict(sym=sym, line=line)
        ls = L.lines(f)
        a, b = max(0, line - 7), min(len(ls), line + 7)
        return dict(file=f, line=line, start=a + 1, lines=ls[a:b])


saved = [os.path.basename(p)[6:-5] for p in sorted(glob.glob(os.path.join(glob.escape(ai_dir), 'raw', 'learn_*.json')))]
AI['prs'], AI['learn'] = [], {}
for cid in dict.fromkeys(saved + ([wanted] if wanted else [])):
    if not re.fullmatch(r'pr-(\d+|[0-9a-f]{40,64})', cid):
        continue
    diff, aim = change_text(cid, 'change.diff'), change_text(cid, 'aim.txt')
    if cid == wanted:
        r = L.reply(f'learn_{cid}', make_prompt(aim, diff), digest(aim, diff), (0.05, 0.65), tools=True, timeout=1200, keyless_ok=True)
        if not L.spend:
            save(os.path.join(ai_dir, f'plan_{cid}.json'), L.plan)
    else:
        r = load(L.raw(f'learn_{cid}'))
    if not r:
        continue
    num = cid[3:]
    if diff:
        added = added_lines(diff)
    else:                                                  # page made before 0.2, which didn't keep the diff
        added = {k: v for k, v in (before.get(cid, {}).get('added') or {}).items() if k in S or k in M}
    page = Page(r).out
    AI['prs'].append(dict(id=cid, number=num, label=f'#{num}' if len(num) < 40 else f'commit {num[:7]}', added=added))
    AI['learn'][cid] = page
    if cid == wanted:
        print(f"{cid}: {len(page['boxes'])} parts, {len(page['patterns'])} patterns, {len(page['quiz'])} questions, "
              f"citations verified {page['verified'][0]}/{page['verified'][1]}, cost of this run ${L.spent:.2f}")
save(os.path.join(ai_dir, 'ai.json'), AI)
