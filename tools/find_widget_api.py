#!/usr/bin/env python3
"""
Read-only: list the service calls the BookMyShow cinema widget knows about,
by reading its public JavaScript. Looks for a seat-layout call that bot 1's
plain-request approach could use. Plain requests, honest User-Agent.
Usage: python3 find_widget_api.py
"""
import re, urllib.parse, urllib.request, urllib.error

UA = {"User-Agent": "bmstracker/1.0 (personal ticket alert bot)"}
START = ["https://www.prasadz.com/", "https://cinemas.bookmyshow.com/"]


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return "ERR", str(e)


scripts, frames = [], []
for page in START:
    st, html = get(page)
    print(f"{page} -> HTTP {st}, {len(html)} chars")
    for src in re.findall(r'<(?:script|iframe)[^>]+src=["\']([^"\']+)', html, re.I):
        u = urllib.parse.urljoin(page, src)
        if "bookmyshow" in u or page.startswith("https://cinemas"):
            (frames if "iframe" in src else scripts).append(u)
    for u in re.findall(r'https?://[a-z0-9.-]*bookmyshow\.com[^\s"\'<>)]*', html):
        print("   link:", u[:140])
    # inline scripts too
    scripts.append(("inline", page, html))

names, apis = set(), set()
seen = set()
for s in scripts:
    if isinstance(s, tuple):
        body, label = s[2], f"inline {s[1]}"
    else:
        if s in seen or len(seen) >= 20:
            continue
        seen.add(s)
        st, body = get(s)
        label = f"{s[:110]} ({st}, {len(body)} chars)"
    found_n = set(re.findall(r'["\'/](get[A-Z][A-Za-z]{3,40}|[a-zA-Z]*[Ss]eat[A-Za-z]{2,40})["\'?/]', body))
    found_a = set(re.findall(r'["\'](/api/[A-Za-z0-9/_-]{3,80})', body))
    found_a |= set(re.findall(r'(https?://[a-z0-9.-]*bookmyshow\.com/api/[A-Za-z0-9/_-]{2,80})', body))
    if found_n or found_a:
        print("\n" + label)
        for x in sorted(found_a)[:25]:
            print("   api path:", x)
        for x in sorted(found_n)[:40]:
            print("   name:", x)
    names |= found_n; apis |= found_a

print("\n== seat-related names found ==")
for x in sorted(n for n in names | apis if re.search(r"seat|layout", n, re.I)):
    print("  ", x)
print("done")
