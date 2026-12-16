"""Work out what to map: turn a folder, a GitHub link or owner/name into a checkout, its web address and an output folder."""
import hashlib, json, os, re, subprocess, urllib.parse

NAME = r'[A-Za-z0-9_][A-Za-z0-9_.-]*'


class Problem(Exception):
    """Something the user can fix; shown without a traceback."""


def git(*args, cwd=None, check=True):
    # fsmonitor is a command read from the repository's own config, so it is switched off.
    r = subprocess.run(['git', '-c', 'core.fsmonitor=false', *args], cwd=cwd, capture_output=True, text=True,
                       errors='replace', env={**os.environ, 'GIT_TERMINAL_PROMPT': '0'})
    if r.returncode and check:
        raise Problem(f'git {args[0]} failed: {r.stderr.strip()[-400:]}')
    return r.stdout.strip() if not r.returncode else ''


def parse_github(text):
    """-> dict(owner, name, pr, commit, ref) for any common form of a GitHub link, or None."""
    t = re.split(r'[?#]', text.strip())[0]
    m = re.match(r'^(?:https?://(?:[^/@]*@)?(?:www\.)?github\.com/|(?:www\.)?github\.com/|(?:ssh://)?git@github\.com[:/])(.+)$', t, re.I)
    path = m.group(1) if m else t if re.fullmatch(rf'{NAME}/{NAME}/?', t) else None
    if path is None:
        return None
    parts = [urllib.parse.unquote(p) for p in path.split('/') if p]
    if len(parts) < 2 or not all(re.fullmatch(NAME, p) for p in parts[:2]):
        return None
    out = dict(owner=parts[0], name=re.sub(r'\.git$', '', parts[1]), pr='', commit='', ref='')
    kind, rest = (parts[2] if len(parts) > 2 else ''), parts[3:]
    if kind == 'pull' and rest and rest[0].isdigit():
        out['pr'] = rest[0]
    elif kind == 'commit' and rest and re.fullmatch(r'[0-9a-fA-F]{7,40}', rest[0]):
        out['commit'] = rest[0]
    elif kind in ('tree', 'blob') and rest:
        out['ref'] = '/'.join(rest)
    return out


def checkout(gh, data):
    """Clone (or update) a GitHub repository and check out the linked branch. Returns the folder to map."""
    dest = os.path.join(data, 'repos', gh['owner'], gh['name'])
    label = f"{gh['owner']}/{gh['name']}"
    if os.path.isdir(os.path.join(dest, '.git')):
        print(f'== updating {dest}', flush=True)
        try:
            git('fetch', '-q', '--tags', '--force', 'origin', cwd=dest)
            git('remote', 'set-head', 'origin', '-a', cwd=dest, check=False)
        except Problem:
            print('(could not update; using the existing copy)')
    else:
        print(f'== cloning {label}', flush=True)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        try:
            git('clone', '-q', '--filter=blob:none', f'https://github.com/{label}.git', dest)
        except Problem as e:
            raise Problem(f'could not clone {label}. Check the name; if it is private, clone it yourself and pass the '
                          f'folder.\n{e}')
    # A branch name can contain slashes, so take the longest part of the link that names a commit; the rest is a folder.
    want, sub, bits = 'origin/HEAD', '', gh['ref'].split('/') if gh['ref'] else []
    for n in range(len(bits), 0, -1):
        ref = '/'.join(bits[:n])
        hit = next((r for r in (f'refs/remotes/origin/{ref}', f'refs/tags/{ref}', ref if re.fullmatch(r'[0-9a-fA-F]{7,40}', ref) else '')
                    if r and git('rev-parse', '-q', '--verify', '--end-of-options', r + '^{commit}', cwd=dest, check=False)), None)
        if hit:
            want, sub = hit, '/'.join(bits[n:])
            break
    else:
        if bits:
            raise Problem(f'{label} has no branch, tag or commit matching "{gh["ref"]}"')
    git('checkout', '-q', '--force', '--detach', want, '--', cwd=dest)
    folder = os.path.normpath(os.path.join(dest, sub))
    if not os.path.isdir(folder):                          # a link to a file maps the folder that holds it
        folder = os.path.dirname(folder)
    if not inside(dest, folder) or not os.path.isdir(folder):
        raise Problem(f'no folder "{sub}" in {label}')
    return folder


def inside(root, path):
    root, path = os.path.realpath(root), os.path.realpath(path)
    return path == root or path.startswith(root + os.sep)


def web_url(remote):
    """Public https address of a git remote, without any user name or token in it; '' when the host isn't known."""
    m = re.match(r'^(?:https?|ssh|git)://(?:[^/@]*@)?([A-Za-z0-9.-]+)(?::\d+)?/(.+)$', remote) or \
        re.match(r'^(?:[\w.-]+@)?([A-Za-z0-9.-]+):(?!/)(.+)$', remote)
    if not m:
        return ''
    host, path = m.group(1).lower(), re.sub(r'(\.git)?/*$', '', m.group(2))
    if not re.match(r'^(github|gitlab)\.', host) or not re.fullmatch(r'[\w.-]+(/[\w.-]+)+', path):
        return ''
    return f'https://{host}/{path}'


def describe(folder):
    """What git knows about the folder: commit, its path inside the repository, and the base address for source links."""
    top = git('rev-parse', '--show-toplevel', cwd=folder, check=False)
    sha = git('rev-parse', '-q', '--verify', 'HEAD', cwd=folder, check=False) if top else ''
    prefix = git('rev-parse', '--show-prefix', cwd=folder, check=False) if top else ''
    web = web_url(git('remote', 'get-url', 'origin', cwd=folder, check=False)) if top else ''
    blob = ''
    if web and sha:
        blob = f"{web}/{'-/' if '//gitlab.' in web else ''}blob/{sha}/{urllib.parse.quote(prefix)}"
    base = os.path.basename(top) if top else ''
    name = f'{base}/{prefix.strip("/")}' if prefix else os.path.basename(folder) or 'repo'
    return dict(name=name, sha=sha, prefix=prefix, web=web, blob=blob,
                dirty=bool(sha and git('status', '--porcelain', '--', '.', cwd=folder, check=False)))


def output_dir(data, folder, info):
    """One output folder per mapped folder. The first `api` gets out/api; a different `api` gets out/api-<hash>."""
    key = os.path.realpath(folder)
    name = re.sub(r'[^\w.-]+', '-', info['name']).strip('-.') or 'repo'
    plain = os.path.join(data, 'out', name)
    hashed = f'{plain}-{hashlib.sha256(key.encode()).hexdigest()[:8]}'
    if owner(hashed) == key:
        return hashed
    if not os.path.exists(plain) or owner(plain) == key:
        return plain
    if owner(plain) is None:                               # made before 0.2, which kept no record of the folder
        try:
            with open(os.path.join(plain, 'graph.json')) as f:
                old = json.load(f)
            files = [m['file'] for m in old['modules'].values()]
            same = sum(os.path.exists(os.path.join(folder, f)) for f in files) >= 0.8 * len(files) > 0
            if old['blob'].startswith(info['web'] + '/') if info['web'] and old['blob'].startswith('https://') else same:
                return plain
        except (OSError, ValueError, KeyError):
            pass
    return hashed


def owner(out):
    try:
        with open(os.path.join(out, 'source.json')) as f:
            return json.load(f)['folder']
    except (OSError, ValueError, KeyError):
        return None


def claim(out, folder):
    os.makedirs(out, exist_ok=True)
    key = os.path.realpath(folder)
    if owner(out) not in (None, key):
        raise Problem(f'{out} already holds the map of {owner(out)}. Choose another --out folder.')
    with open(os.path.join(out, 'source.json'), 'w') as f:
        json.dump(dict(folder=key), f)
