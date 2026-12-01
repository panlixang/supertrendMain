# -*- coding: utf-8 -*-
import urllib.request, re, posixpath

BASE = "http://43.108.10.84:5174"
seen, routes = set(), set()

def fetch(u, depth=0):
    if u in seen or depth > 6:
        return
    seen.add(u)
    try:
        s = urllib.request.urlopen(BASE + u, timeout=15).read().decode("utf-8", "ignore")
    except Exception:
        return
    routes.update(re.findall(r'["\'](/api/[A-Za-z0-9_/?=&%.-]+)["\']', s))
    cur = u.rsplit("/", 1)[0]
    for m in re.findall(r'from\s+["\'](\.{0,2}[^"\':]+\.jsx?)["\']', s):
        fetch(posixpath.normpath(posixpath.join(cur, m)), depth + 1)

fetch("/src/main.jsx")
print("seen modules:", len(seen))
for r in sorted(routes):
    print(r)
