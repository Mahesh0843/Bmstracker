#!/usr/bin/env python3
"""
Read-only: find how the cinema widget calls getSeatLayoutInfo, then try it
for one show with plain requests (honest User-Agent), like bot 1.
Usage: python3 probe_widget_seats.py [VENUE] [SESSION] [DATE] [EVENT]
"""
import json, re, sys, urllib.parse, urllib.request, urllib.error

VENUE, SESSION, DATE, EVENT = (sys.argv[1:] + ["PRHN", "259854", "20261217", "ET00439706"][len(sys.argv) - 1:])[:4]
UA = {"User-Agent": "bmstracker/1.0 (personal ticket alert bot)", "Accept": "application/json,*/*"}
BASE = "https://cinemas.bookmyshow.com"


def get(url, data=None, ctype=None):
    h = dict(UA)
    if ctype:
        h["Content-Type"] = ctype
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=25) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return "ERR", str(e)


# 1. find the code that builds the call
st, html = get(BASE + "/")
chunks = list(dict.fromkeys(urllib.parse.urljoin(BASE, s) for s in
                            re.findall(r'src="(/_next/static/[^"]+\.js)"', html)))
snips = []
for u in chunks[:30]:
    st, js = get(u)
    for m in re.finditer(r"getSeatLayoutInfo|seatlayout[\"'`/]", js):
        snips.append(js[max(0, m.start() - 220): m.end() + 260])
print(f"== {len(snips)} code spots mention the seat call (showing up to 5) ==")
for s in list(dict.fromkeys(snips))[:5]:
    print("---", " ".join(s.split())[:480])

# 2. try the call
print(f"\n== trying getSeatLayoutInfo for {VENUE} show {SESSION} on {DATE} ==")
combos = [
    {"venueCode": VENUE, "sessionId": SESSION},
    {"venueCode": VENUE, "sessionId": SESSION, "eventCode": EVENT},
    {"venueCode": VENUE, "sessionId": SESSION, "eventCode": EVENT, "dateCode": DATE},
    {"venueCode": VENUE, "showId": SESSION},
    {"venueCode": VENUE, "transId": "0", "sessionId": SESSION},
]
for c in combos:
    for method in ("GET", "POST"):
        if method == "GET":
            st, body = get(f"{BASE}/api/getSeatLayoutInfo?" + urllib.parse.urlencode(c))
        else:
            st, body = get(f"{BASE}/api/getSeatLayoutInfo", json.dumps(c).encode(), "application/json")
        keys = ""
        try:
            j = json.loads(body)
            keys = list(j)[:10] if isinstance(j, dict) else type(j).__name__
        except Exception:
            pass
        rows = bool(re.search(r"row|seat", body[:20000], re.I))
        print(f"{method} {list(c)}: HTTP {st}, {len(body)} chars, keys={keys}, mentions rows/seats={rows}")
        if st == 200 and rows:
            print("   sample:", " ".join(body.split())[:600])
print("done")
