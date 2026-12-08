"""Runs a fixed scenario through the Python tracker and prints every message.
test_logic.cpp runs the same scenario through the C++ port; outputs must match."""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import tracker

cfg = json.loads((Path(__file__).resolve().parents[2] / "config.json").read_text())
D1, D2, D3 = "20261217", "20261218", "20261219"

def cat(n, p, a): return {"PriceDesc": n, "CurPrice": p, "AvailStatus": a}
def show(sid, t, a, screen, cats): return {"SessionId": sid, "ShowTime": t, "AvailStatus": a, "ScreenName": screen, "Categories": cats}
def reply(date, shows, venue="AMB Cinemas: Gachibowli"):
    return {"ShowDetails": [{"Date": date, "Venues": {"VenueName": venue}, "Event": [{"ChildEvents": shows}]}]}
def child(name, shows): return {"EventName": name, "EventCode": "ET00439706", "ShowTimes": shows}

EN, TE = "Avengers: Doomsday - English", "Avengers: Doomsday (Telugu) - Telugu"
full = lambda a: [cat("PLATINUM", 650, a), cat("GOLD", 450, "1" if a != "0" else "0"), cat("LOUNGER", 295, a), cat("SILVER", 200, "0")]

def round_(n):
    s1 = ("3" if n != 3 else "0")
    shows = [child(EN, [show(1, "07:00 PM", s1, "AUDI 1", full(s1)),
                        show(2, "10:30 PM", "0" if n < 2 else "2", "AUDI 2", full("0" if n < 2 else "2"))]),
             child(TE, [show(3, "09:00 AM", "3", "AUDI 3", [cat("PRIME", 350, "3")])])]
    if n >= 2:
        shows[0]["ShowTimes"].append(show(4, "01:00 PM", "2", "AUDI 1", [cat("GOLD", 450, "2")]))
    return reply(D1, shows)

state, out = {}, []
results = {}
for n in (1, 2, 3, 4, 5):
    st, venue, shows = tracker.parse_venue_json(round_(min(n, 4)) if n < 5 else round_(4), D1, "doomsday")
    res = {"status": st, "venue": venue, "shows": shows}
    msgs = tracker.diff_api(cfg, state, "AMB Cinemas", D1, res, first_run=(n == 1))
    for text, urgent, admin in msgs:
        out.append(f"--- round {n} urgent={int(urgent)} admin={int(admin)}\n{text}")
    if not msgs:
        out.append(f"--- round {n} (silent)")
    results = {("AMB Cinemas", D1): res, ("Prasads", D1): {"status": "date_not_open", "shows": []},
               ("Allu Cinemas", D2): {"status": "blocked", "shows": []},
               ("AAA Cinemas", D2): {"status": "ok", "venue": "AAA", "shows": []}}
out.append("--- status\n" + tracker.api_summary(cfg, results))
out.append("--- seats\n" + tracker.seats_summary(cfg, results))
out.append("--- classes\n" + tracker.classes_summary(results))
# upgrade case: running bot has api_seen but no api_ever
state2 = {"api_seen": {"AMB Cinemas|" + D1: {"1": "3", "3": "3"}}}
st, venue, shows = tracker.parse_venue_json(round_(1), D1, "doomsday")
m = tracker.diff_api(cfg, state2, "AMB Cinemas", D1, {"status": st, "venue": venue, "shows": shows}, False)
out.append(f"--- upgrade msgs={len(m)}")
print("\n".join(out))
