#!/usr/bin/env python3
"""
Read-only, plain requests to the cinema widget (honest User-Agent):
1. what getSeatLayoutInfo returns for one show,
2. which base address the widget's seat-map calls use,
3. which of the widget's own /api/ routes deal with seats or inventory.
Most important lines are printed last.
"""
import json, re, sys, urllib.parse, urllib.request, urllib.error

VENUE, SESSION, DATE, EVENT = (sys.argv[1:] + ["PRHN", "259854", "20261217", "ET00439706"][len(sys.argv) - 1:])[:4]
UA = {"User-Agent": "bmstracker/1.0 (personal ticket alert bot)", "Accept": "application/json,*/*"}
BASE = "https://cinemas.bookmyshow.com"


def get(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return "ERR", str(e)


def chunks_of(page_url):
    st, html = get(page_url)
    return st, [urllib.parse.urljoin(BASE, s) for s in re.findall(r'src="(/_next/static/[^"]+\.js)"', html)]


# collect JS from home page and likely seat pages
pages = [BASE + "/", f"{BASE}/seatlayout?venueCode={VENUE}&sessionId={SESSION}&eventCode={EVENT}&dateCode={DATE}",
         f"{BASE}/seat-layout/{EVENT}/{VENUE}/{SESSION}/{DATE}"]
all_js = []
for p in pages:
    st, cs = chunks_of(p)
    print(f"page {p[len(BASE):][:70]} -> HTTP {st}, {len(cs)} scripts")
    all_js += cs
all_js = list(dict.fromkeys(all_js))[:40]

routes, ctx_base, ctx_prim, ctx_inv, ctx_nav = set(), [], [], [], []
for u in all_js:
    st, js = get(u)
    routes |= set(re.findall(r'["\'`](/api/[A-Za-z0-9/_-]{3,60})', js))
    for m in re.finditer(r"api/v2/mobile/booking/movies", js):
        ctx_base.append(js[max(0, m.start() - 260): m.start() + 20])
    for m in re.finditer(r"seatlayout/v1/primary|SEAT_LAYOUT|seatLayoutPrimary", js):
        ctx_prim.append(js[max(0, m.start() - 150): m.end() + 150])
    for m in re.finditer(r"mobile/inventory|INVENTORY", js):
        ctx_inv.append(js[max(0, m.start() - 150): m.end() + 150])
    for m in re.finditer(r'["\'`]/seat[-a-z]*["\'`/?]', js):
        ctx_nav.append(js[max(0, m.start() - 80): m.end() + 80])


def show(title, items, n=3, w=420):
    print(f"\n== {title} ({len(items)}) ==")
    for s in list(dict.fromkeys(items))[:n]:
        print("--", " ".join(s.split())[:w])


st, body = get(f"{BASE}/api/getSeatLayoutInfo?" + urllib.parse.urlencode(
    {"eventCode": EVENT, "dateCode": DATE, "venueCode": VENUE}))
print(f"\n== getSeatLayoutInfo HTTP {st} ==")
try:
    d = json.loads(body)["data"]
    print("data keys:", list(d))
    print("venue keys:", list(d.get("venue", {})))
    sts = d.get("showTimes") or []
    print(f"{len(sts)} showTimes; first keys:", list(sts[0]) if sts else None)
    mine = next((s for s in sts if str(s.get("sessionId")) == SESSION), None)
    if mine:
        print("this show:", json.dumps(mine)[:500])
except Exception as e:
    print("parse error", e, body[:200])

show("widget page links to seat pages", ctx_nav)
show("code using inventory", ctx_inv)
show("code using seatlayout primary", ctx_prim)
show("base address of seat-map calls", ctx_base, n=2, w=300)
print("\n== widget /api routes ==")
print(" ", ", ".join(sorted(routes)))
