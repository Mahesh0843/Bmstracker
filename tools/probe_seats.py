#!/usr/bin/env python3
"""
Seat-layout probe (read-only test, does not touch the running bot).

Opens one BookMyShow seat-layout page in headless Chromium and reports:
  1. whether the page loads or is blocked,
  2. the seats per row (free / total), ordered by position, and where the
     screen is, so we can tell which rows are the "last" ones,
  3. which network requests carried seat data (a lighter API we could use).

Seat reading is adapted from 07ak01/BookMyShowWithTelegramNotification
(MIT licence): BMS draws the map on a react-konva canvas, so we read the
Konva scene graph. Sold seats are filled grey.

Usage:
  python tools/probe_seats.py <seat-layout-url>
"""

import json
import re
import sys
import time

from playwright.sync_api import sync_playwright

BLOCK = re.compile(r"access denied|attention required|just a moment|verify you are human|"
                   r"captcha|you have been blocked|sorry, you have been blocked", re.I)

EXTRACT_JS = r"""
() => {
  const content = document.querySelector('.konvajs-content');
  if (!content) return {error: 'no konva canvas'};
  const isStage = o => o && typeof o === 'object' && typeof o.getClassName === 'function'
                       && o.getClassName() === 'Stage';
  let stage = null;
  for (let el = content; el && !stage; el = el.parentElement) {
    const fk = Object.keys(el).find(k => k.startsWith('__reactFiber'));
    for (let f = fk && el[fk]; f && !stage; f = f.return) {
      if (isStage(f.stateNode)) stage = f.stateNode;
      else if (f.ref && isStage(f.ref.current)) stage = f.ref.current;
      for (let h = f.memoizedState; h && !stage && typeof h === 'object'; h = h.next) {
        const v = h.memoizedState;
        if (isStage(v)) stage = v; else if (v && isStage(v.current)) stage = v.current;
      }
    }
  }
  if (!stage) return {error: 'konva stage not found'};
  const seatGroups = stage.find(n => n.getClassName() === 'Group' && /^Seat-/.test(n.id()));
  const texts = stage.find('Text');
  const rowLabels = texts
    .filter(t => /^[A-Z]{1,3}$/.test(t.text()) && !/^Seat-/.test((t.getParent() || {attrs: {}}).attrs.id || ''))
    .map(t => ({row: t.text(), y: t.getAbsolutePosition().y}));
  const screen = texts.filter(t => /screen|eyes this way/i.test(t.text()))
    .map(t => ({text: t.text(), y: t.getAbsolutePosition().y}));
  const seats = [];
  for (const g of seatGroups) {
    const text = g.findOne('Text'), rect = g.findOne('Rect');
    if (!text || !rect || !/^\d+$/.test(text.text())) continue;
    const y = text.getAbsolutePosition().y;
    let best = null;
    for (const r of rowLabels) {
      const d = Math.abs(r.y - y);
      if (d < 8 && (!best || d < best.d)) best = {row: r.row, d};
    }
    const fill = String(rect.fill() || '').toUpperCase();
    const sold = /E5E5E5|D9D9D9|CCCCCC/.test(fill);
    seats.push({row: best ? best.row : '?', y: Math.round(y), sold,
                fill, stroke: String(rect.stroke() || '').toUpperCase()});
  }
  return {seats, screen};
}
"""


def dismiss_popups(page):
    for text in ("Accept", "I Agree", "Continue", "Select Seats", "Proceed"):
        btn = page.get_by_role("button", name=re.compile(rf"^\s*{text}\s*$", re.I))
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=2000)
                page.wait_for_timeout(500)
        except Exception:
            pass


def probe_widget_api(url):
    """Cheap first check: does the cinema-widget service bot 1 already uses
    say anything about seats for this show? (No browser, ~7 requests.)"""
    import urllib.parse, urllib.request, urllib.error
    m = re.search(r"/(ET\d+)/([A-Z0-9]+)/(\d+)/(\d{8})", url)
    if not m:
        return
    event, venue, session, date = m.groups()
    base = "https://cinemas.bookmyshow.com/api"
    ua = {"User-Agent": "bmstracker/1.0 (personal ticket alert bot)", "Accept": "application/json"}

    def get(u):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=ua), timeout=25) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except Exception as e:
            return "ERR", str(e).encode()

    print("== Widget service check ==")
    st, body = get(f"{base}/getShowtimesByVenue?" + urllib.parse.urlencode({"venueCode": venue, "dateCode": date}))
    found = False
    try:
        for sd in json.loads(body).get("ShowDetails") or []:
            for ev in sd.get("Event") or []:
                for ch in ev.get("ChildEvents") or []:
                    for s in ch.get("ShowTimes") or []:
                        if str(s.get("SessionId")) == session:
                            found = True
                            print("Show fields:", ", ".join(sorted(s.keys())))
                            for c in (s.get("Categories") or [])[:6]:
                                print("   category:", json.dumps(c)[:200])
    except Exception as e:
        print("showtimes parse error:", e)
    if not found:
        print(f"Show {session} not found in getShowtimesByVenue (HTTP {st})")
    q = urllib.parse.urlencode({"venueCode": venue, "sessionId": session, "eventCode": event, "dateCode": date})
    for name in ("getSeatLayout", "getSeatLayoutData", "seatLayout", "GetSeatLayout", "getSeatsLayout"):
        st, body = get(f"{base}/{name}?{q}")
        text = body[:5000].decode("utf-8", "replace")
        seaty = bool(re.search(r"seat|row", text, re.I))
        print(f"   {name}: HTTP {st}, {len(body)} bytes, mentions seats/rows: {seaty}")
        if st == 200 and seaty:
            print("      sample:", " ".join(text.split())[:300])
    print()


def main(url):
    seat_requests = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(locale="en-IN", viewport={"width": 1400, "height": 1000})

        def on_response(resp):
            u = resp.url
            if re.search(r"seat|layout|showtime", u, re.I) and resp.request.resource_type in ("xhr", "fetch"):
                seat_requests.append(f"{resp.status} {resp.headers.get('content-type', '')[:30]} "
                                     f"{u.split('?')[0][:140]}")
        page.on("response", on_response)

        t0 = time.time()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=60000)
            status = resp.status if resp else None
        except Exception as e:
            print(f"RESULT: page did not load: {e}")
            return
        result = {}
        for _ in range(30):
            dismiss_popups(page)
            result = page.evaluate(EXTRACT_JS)
            if result.get("seats"):
                page.wait_for_timeout(1500)
                result = page.evaluate(EXTRACT_JS)
                break
            page.wait_for_timeout(1000)
        body = page.inner_text("body")[:2000]
        title = page.title()
        browser.close()

    print(f"HTTP status: {status}   page title: {title!r}   time: {time.time() - t0:.0f}s")
    print("Seat-related data requests seen:")
    for r in dict.fromkeys(seat_requests):
        print("   ", r)
    seats = result.get("seats") or []
    if not seats:
        if BLOCK.search(title) or BLOCK.search(body):
            print("RESULT: BLOCKED by BookMyShow bot protection")
        else:
            print(f"RESULT: no seat layout found ({result.get('error', 'unknown')})")
            print("Page text start:", " ".join(body.split())[:400])
        return

    rows = {}
    for s in seats:
        r = rows.setdefault(s["row"], {"y": [], "free": 0, "total": 0})
        r["y"].append(s["y"]); r["total"] += 1; r["free"] += 0 if s["sold"] else 1
    ordered = sorted(rows.items(), key=lambda kv: sum(kv[1]["y"]) / len(kv[1]["y"]))
    print(f"RESULT: OK, {len(seats)} seats in {len(rows)} rows")
    print("Screen marker:", result.get("screen") or "not found")
    print("Rows from top of map to bottom (row: free/total, y):")
    for name, r in ordered:
        print(f"   {name:>3}: {r['free']:>3}/{r['total']:<3} y={sum(r['y']) // len(r['y'])}")
    fills = {}
    for s in seats:
        fills[(s["fill"], s["stroke"], s["sold"])] = fills.get((s["fill"], s["stroke"], s["sold"]), 0) + 1
    print("Seat colours (fill, stroke, counted as sold?): count")
    for k, v in sorted(fills.items(), key=lambda kv: -kv[1])[:8]:
        print("   ", k, v)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    probe_widget_api(sys.argv[1])
    main(sys.argv[1])
