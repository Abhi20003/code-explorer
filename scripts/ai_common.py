"""Shared by gen_ai.py and gen_learn.py: the saved replies, and checking what they cite against the source.

ai/raw/*.json holds what Claude wrote (paid for). ai.json is rebuilt from it on every run, so citations are always
checked against the current code. Each reply stores a key made from its inputs; when the key no longer matches, the
reply is outdated: an --ai run asks again, a free run still shows it and the page says so."""
import hashlib, json, os
from claude_call import ask
from target import inside


def digest(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode('utf-8', 'replace') + b'\0')
    return h.hexdigest()


def dicts(x):
    return [d for d in x if isinstance(d, dict)] if isinstance(x, list) else []


def load(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, value):
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(value, f, indent=1)
    os.replace(path + '.tmp', path)


class Layer:
    def __init__(self, repo, graph_path, ai_dir, mode):
        self.repo, self.dir, self.spend = repo, ai_dir, mode == 'spend'
        self.G = load(graph_path)
        self.S, self.M = self.G['symbols'], self.G['modules']
        self.files, self.plan, self.stale, self.cost, self.spent = {}, [], False, 0.0, 0.0
        self.revs = set()
        self.by_file = {}
        for k, s in self.S.items():
            self.by_file.setdefault(s['file'], []).append(k)
        self.mod_of = {f: m for m in self.M for f in self.mod_files(m)}

    def mod_files(self, mod):
        return self.M[mod].get('files') or [self.M[mod]['file']]

    def raw(self, name):
        return os.path.join(self.dir, 'raw', name + '.json')

    def reply(self, name, prompt, key, price, tools=False, timeout=900, keyless_ok=False):
        """The saved reply if its inputs haven't changed. Otherwise: ask (spend mode), or add it to the plan and return
        the outdated one, if any."""
        old = load(self.raw(name))
        if old is not None and (old.get('_key') == key or keyless_ok and '_key' not in old):
            return self.used(old)
        if self.spend:
            new = ask(prompt, self.repo, tools, timeout)
            self.spent += new['_cost']
            new.update(_key=key, _sha=self.G.get('sha', ''))
            save(self.raw(name), new)
            return self.used(new)
        self.plan.append(price)
        if old is not None:
            self.stale = True
            self.used(old)
        return old

    def used(self, r):
        self.cost += r.get('_cost') or 0
        self.revs.add(r.get('_sha') or '')
        return r

    def lines(self, file):
        """Lines of a file inside the repository, or [] for anything else (the path may come from an AI reply)."""
        if file not in self.files:
            p = os.path.join(self.repo, file)
            ok = file and not os.path.isabs(file) and inside(self.repo, p) and os.path.isfile(p) and '.git' not in file.split('/')
            self.files[file] = open(p, encoding='utf-8', errors='replace').read().split('\n') if ok else []
        return self.files[file]

    def find(self, c, lo=1, hi=10**9, least=8):
        """-> (file, line) where the quoted text really is: within 3 lines of the cited one, or at the only place in the
        range that has it (later edits move lines). None when it isn't there."""
        f, ln, q = c.get('file'), c.get('line'), c.get('quote')
        if not (isinstance(f, str) and isinstance(ln, int) and isinstance(q, str) and len(q.strip()) >= least):
            return None
        pre = self.G.get('prefix') or ''                   # mapping a subfolder: diffs name files from the repository root
        if pre and f.startswith(pre) and not self.lines(f):
            f = f[len(pre):]
        ls, q = self.lines(f), q.strip()
        ok = lambda n: lo <= n <= hi and 1 <= n <= len(ls) and q in ls[n - 1]
        hit = next((n for n in (ln + d for d in (0, -1, 1, -2, 2, -3, 3)) if ok(n)), None)
        if hit is None:
            every = [n for n in range(1, len(ls) + 1) if ok(n)]
            hit = every[0] if len(every) == 1 else None
        return (f, hit) if hit else None

    def symbol_at(self, file, line):
        return min((k for k in self.by_file.get(file, []) if self.S[k]['line'] <= line <= self.S[k]['end']),
                   key=lambda k: self.S[k]['end'] - self.S[k]['line'], default=None)
