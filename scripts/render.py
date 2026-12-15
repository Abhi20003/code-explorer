"""Embed a graph.json (from code_graph.py) and optional ai.json (from gen_ai.py) into the explorer page.

usage: render.py <graph.json> <out.html> [ai.json]
"""
import json, os, sys

graph, out = sys.argv[1:3]
ai = open(sys.argv[3]).read() if len(sys.argv) > 3 else 'null'
safe = lambda t: t.replace('</', '<\\/')
tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'templates', 'explore_template.html'), encoding='utf-8').read()
html = tpl.replace('/*DATA*/null', safe(open(graph).read())).replace('/*AI*/null', safe(ai))
open(out, 'w', encoding='utf-8').write(html)
print(f'{out} ({len(html) // 1024} KB)')
