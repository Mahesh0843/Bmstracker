import os, http.server, json, sys, threading, functools
from pathlib import Path

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import tracker
from playwright.sync_api import sync_playwright

FIX = Path(__import__("tempfile").mkdtemp())
FIX.mkdir(exist_ok=True)

def chip(t, tag, color):
    return (f'<div class="chip" style="border:1px solid {color};color:{color}">'
            f'<div>{t}</div><div style="font-size:10px">{tag}</div></div>')

def card(name, chips):
    return (f'<div class="venue"><div class="row"><a><span>{name}</span></a>'
            f'<span>INFO</span></div><div class="times">{"".join(chips)}</div>'
            f'<div>Cancellation available</div></div>')

def page(cards):
    return ('<html><body><h1>Avengers: Doomsday - English</h1>'
            '<div>Wed 16 Dec</div><div>Thu 17 Dec</div>'
            + "".join(cards) + "</body></html>")

v1 = [
    card("PVR: Nexus Mall, Kukatpally", [chip("09:00 AM", "4DX", "rgb(74,189,93)")]),
    card("AMB Cinemas: Gachibowli", [chip("12:01 AM", "DOLBY ATMOS", "rgb(74,189,93)"),
                                     chip("06:30 AM", "", "rgb(255,153,0)")]),
    card("Allu Cinemas: Kokapet", [chip("10:00 AM", "", "rgb(160,160,160)")]),
]
v2 = v1 + [card("Prasads: Large Screen", [chip("03:00 AM", "PCX", "rgb(74,189,93)")])]
v2[1] = card("AMB Cinemas: Gachibowli", [chip("12:01 AM", "DOLBY ATMOS", "rgb(74,189,93)"),
                                         chip("06:30 AM", "", "rgb(255,153,0)"),
                                         chip("11:45 PM", "", "rgb(74,189,93)")])

d = FIX / "buytickets" / "X" ; d.mkdir(parents=True, exist_ok=True)
def write(v): (d / "20261217").write_text(page(v))
write(v1)
(d / "20261218").write_text('<html><head><meta http-equiv="refresh" content="0;url=/buytickets/X/20261217"></head></html>')

H = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
class Q(H.func):
    def log_message(self, *a): pass
    def guess_type(self, p): return "text/html"
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8765), functools.partial(Q, directory=str(FIX)))
threading.Thread(target=srv.serve_forever, daemon=True).start()

tracker.booking_url = lambda cfg, code, date: f"http://127.0.0.1:8765/buytickets/X/{date}"
alerts = []
tracker.send_alert = lambda cfg, text, urgent=False, **kw: alerts.append((urgent, text))
tracker.time.sleep = lambda s: None

cfg = json.loads((Path(tracker.CONFIG_PATH)).read_text())
cfg["venues"] = {k: [x.lower() for x in v] for k, v in cfg["venues"].items()}
cfg["repeat_open_alert"] = 1

with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True, **({"executable_path": os.environ["CHROME_PATH"]} if os.environ.get("CHROME_PATH") else {}))
    p = b.new_page()

    r = tracker.check_page(p, cfg, "X", "20261217")
    print("RUN1", r["status"], json.dumps(r["venues"], indent=1))
    assert r["status"] == "ok" and set(r["venues"]) == {"AMB Cinemas", "Allu Cinemas"}
    assert "PVR" not in json.dumps(r["venues"])
    state = {}
    tracker.diff_and_alert(cfg, state, "X", "20261217", r, first_run=True)
    print("summary:\n" + tracker.summary_line(cfg, {("X","20261217"): r}))

    r18 = tracker.check_page(p, cfg, "X", "20261218")
    print("DEC18", r18["status"], r18.get("detail"))
    assert r18["status"] == "date_not_open"

    write(v2)
    r = tracker.check_page(p, cfg, "X", "20261217")
    alerts.clear()
    opened = tracker.diff_and_alert(cfg, state, "X", "20261217", r, first_run=False)
    for u, t in alerts: print("---", "URGENT" if u else "", "\n" + t)
    assert any("BOOKINGS OPEN: Prasads" in t for _, t in alerts)
    assert any("New shows at AMB" in t and "11:45 PM" in t for _, t in alerts)
    assert len(alerts) == 2

    alerts.clear()
    tracker.diff_and_alert(cfg, state, "X", "20261217", r, first_run=False)
    assert not alerts, "no repeat alerts on unchanged page"
    b.close()
print("\nALL TESTS PASSED")
