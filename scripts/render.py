"""Embed a graph.json (from code_graph.py) and the AI layer, if there is one, into the explorer page.

usage: render.py <graph.json> <out.html> [ai.json]
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from page import build, write

graph, out = sys.argv[1:3]
ai = None
if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
    ai = json.load(open(sys.argv[3], encoding='utf-8'))
    if not (ai.get('areas') or ai.get('tours') or ai.get('learn')):
        ai = None
size = write(out, build('explore_template.html', ['fonts-sans.css'], graph=json.load(open(graph, encoding='utf-8')), ai=ai))
print(f'{out} ({size} KB)')
