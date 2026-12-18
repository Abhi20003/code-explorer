"""Fill an HTML template: embed the data safely, inline the libraries, and lock the page down.

Repository content and AI text end up in these pages, so both are treated as hostile:
- data goes into a JSON block with every `<` escaped, so no source text can end the block or start a tag;
- the Content-Security-Policy allows only this page's own scripts (by hash) and no network requests.
"""
import base64, hashlib, json, os, re

TPL = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates')
LIBS = ['cytoscape.min.js', 'dagre.min.js', 'cytoscape-dagre.js', 'highlight.min.js']

EXT_LANG = {'.py': 'python', '.go': 'go', '.java': 'java', '.js': 'javascript', '.mjs': 'javascript', '.ts': 'typescript',
            '.tsx': 'typescript', '.rs': 'rust', '.sh': 'bash', '.html': 'xml', '.json': 'json', '.yml': 'yaml',
            '.yaml': 'yaml', '.toml': 'ini', '.md': 'markdown', '.sql': 'sql', '.mod': 'go'}


def read(*parts):
    with open(os.path.join(TPL, *parts), encoding='utf-8') as f:
        return f.read()


def embed(value):
    text = json.dumps(value, separators=(',', ':'))        # ASCII only, so U+2028 and lone surrogates are escaped too
    return text.replace('<', '\\u003c')


def build(template, fonts, **data):
    """template: file name in templates/. Each `data` item becomes <script type="application/json" id="data-<name>">."""
    html = read(template)
    assert '</script' not in ''.join(read('vendor', f) for f in LIBS).lower()
    head = '<style>' + '\n'.join(read('vendor', f) for f in fonts + ['github-dark.min.css']) + '</style>\n' + \
        '\n'.join(f'<script>{read("vendor", f)}</script>' for f in LIBS)
    blocks = '\n'.join(f'<script type="application/json" id="data-{k}">{embed(v)}</script>' for k, v in data.items())
    # Hash the scripts before the data goes in, so nothing in the data can add itself to the allow list.
    parts = re.split(r'(<!--(?:HEAD|DATA)-->)', html)
    scripts = [read('vendor', f) for f in LIBS] + re.findall(r'<script>(.*?)</script>', html, re.S)
    hashes = ' '.join("'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() + "'" for s in scripts)
    csp = ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src ' + hashes +
           '; style-src \'unsafe-inline\'; img-src data: blob:; font-src data:; base-uri \'none\'; form-action \'none\'">\n')
    return ''.join({'<!--HEAD-->': csp + head, '<!--DATA-->': blocks}.get(p, p) for p in parts)


def write(path, html):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(html)
    return os.path.getsize(path) // 1024
