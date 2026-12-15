"""Generate a "learn this PR" page: a concept diagram of the mechanism, the patterns and decisions behind it,
and self-check questions. Every code citation is verified against the checkout; unverifiable ones are dropped.
Adds ai['learn'][<pr id>] to an existing ai.json.

usage: python3 gen_learn.py <repo_root> <graph.json> <ai.json> <pr_id> <diff_file> <stated_aim_file>
"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from claude_call import ask

repo, graph_path, ai_path, pr_id, diff_path, aim_path = sys.argv[1:7]
G = json.load(open(graph_path))
S = G['symbols']
AI = json.load(open(ai_path))
pr = next(p for p in AI['prs'] if p['id'] == pr_id)
raw = os.path.join(os.path.dirname(ai_path), 'raw', f'learn_{pr_id}.json')

prompt = f"""You are teaching a software engineer the design of a change they shipped (an AI assistant wrote much of the code).
Goal: after this, they understand the concepts, the mechanism, and the design patterns precisely enough to explain and defend the change in a design discussion.
You are running inside the repository checkout at or after this change; use Read/Grep to read surrounding code, callers and tests before you answer.

Stated aim of the change (PR description or commit message):
{open(aim_path).read()[:6000]}

Diff:
{open(diff_path).read()[:60000]}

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

if os.path.exists(raw):
    L = json.load(open(raw))
else:
    L = ask(prompt, repo, tools=True, timeout=1200)
    json.dump(L, open(raw, 'w'), indent=1)

by_file = {}
for k, s in S.items():
    by_file.setdefault(s['file'], []).append(k)
claimed = verified = 0


def verify(c):
    """-> {sym, line} if the quote is on (or within 3 lines of) the cited line. Lines outside parsed code (templates,
    scripts, go.mod) keep the file and a slice of its text instead of a symbol."""
    global claimed, verified
    if not c:
        return None
    claimed += 1
    f, ln, q = c.get('file', ''), c.get('line'), (c.get('quote') or '').strip()
    p = os.path.join(repo, f)
    if not (isinstance(ln, int) and len(q) >= 12 and os.path.exists(p)):
        return None
    ls = open(p, encoding='utf-8').read().splitlines()
    hit = next((n for n in [ln + d for d in (0, -1, 1, -2, 2, -3, 3)] if 1 <= n <= len(ls) and q in ls[n - 1]), None)
    if hit is None:
        return None
    sym = min((k for k in by_file.get(f, []) if S[k]['line'] <= hit <= S[k]['end']),
              key=lambda k: S[k]['end'] - S[k]['line'], default=None)
    verified += 1
    if not sym:
        a, b = max(0, hit - 7), min(len(ls), hit + 7)
        return dict(file=f, line=hit, start=a + 1, lines=ls[a:b])
    return dict(sym=sym, line=hit)


ids = {b['id'] for b in L.get('boxes', [])}
out = dict(title=L.get('title'), problem=L.get('problem'), idea=L.get('idea'),
           boxes=[dict(b, code=verify(b.get('code'))) for b in L.get('boxes', [])],
           links=[l for l in L.get('links', []) if l.get('from') in ids and l.get('to') in ids],
           before_path=[x for x in L.get('before_path', []) if x in ids],
           after_path=[x for x in L.get('after_path', []) if x in ids],
           patterns=[dict(p, elsewhere=verify(p.get('elsewhere'))) for p in L.get('patterns', [])],
           decisions=L.get('decisions', []),
           quiz=[dict(q, code=verify(q.get('code'))) for q in L.get('quiz', [])],
           cost=L.get('_cost'))
out['verified'] = [verified, claimed]
AI.setdefault('learn', {})[pr_id] = out
json.dump(AI, open(ai_path, 'w'), indent=1)
print(f"{pr_id}: {len(out['boxes'])} boxes, {len(out['links'])} links, {len(out['patterns'])} patterns, "
      f"{len(out['quiz'])} questions, citations verified {verified}/{claimed}, cost ${out['cost'] or 0:.2f}")
