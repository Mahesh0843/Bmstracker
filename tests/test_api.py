"""Offline tests for API mode (cinemas.bookmyshow.com JSON). No network."""
import os, sys, tempfile, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import tracker


def show(sid, t, avail="1"):
    return {"SessionId": sid, "ShowTime": t, "AvailStatus": avail, "ScreenName": "S1"}


def reply(date, children, venue="Prasads Multiplex: Hyderabad"):
    return {"ShowDetails": [{"Date": date, "Venues": {"VenueName": venue},
                             "Event": [{"EventTitle": "x", "ChildEvents": children}]}]}


def child(name, code, shows):
    return {"EventName": name, "EventCode": code, "ShowTimes": shows}


D = "20261218"
cfg = {"city": "hyderabad", "movie_slug": "avengers-doomsday", "event_codes": ["ET00439706"]}

# --- parsing
two_eight = reply(D, [
    child("Avengers: Doomsday - English", "ET00439706", [show(1, "08:00 AM")]),
    child("Avengers: Doomsday (MS-Infinity Vsn 3D) - English", "ET00526306",
          [show(2, "08:00 AM", "0"), show(3, "08:00 AM", "1")]),
    child("Dune: Part Three - English", "ET00491771", [show(9, "11:05 AM", "2")]),
])
st, venue, shows = tracker.parse_venue_json(two_eight, D, "doomsday")
assert st == "ok" and venue.startswith("Prasads")
assert len(shows) == 3, "all three Doomsday editions, Dune excluded"
assert {s["sid"] for s in shows} == {"1", "2", "3"}, "two 08:00 AM 3D sessions stay separate"
labels = {s["sid"]: s["label"] for s in shows}
assert labels == {"1": "almost full", "2": "sold out", "3": "almost full"}, labels
assert tracker.parse_venue_json(reply(D, [child("Dune", "E", [show(9, "1:00 PM", "2")])]),
                                D, "dune")[2][0]["label"] == "filling fast"

# an unopened date makes the API answer with another day: must not count as open
st, _, _ = tracker.parse_venue_json(reply("20261202", two_eight["ShowDetails"][0]["Event"][0]["ChildEvents"]),
                                    D, "doomsday")
assert st == "date_not_open"
assert tracker.parse_venue_json({"ShowDetails": []}, D, "doomsday")[0] == "date_not_open"

# --- blocked / non-JSON
def boom(*a, **k): raise ValueError("non-JSON reply (blocked?)")
real = tracker.api_get
tracker.api_get = boom
assert tracker.check_venue_api("PRHN", D, "doomsday")["status"] == "blocked"
def forbidden(*a, **k): raise urllib.error.HTTPError("u", 403, "Forbidden", {}, None)
tracker.api_get = forbidden
assert tracker.check_venue_api("PRHN", D, "doomsday")["status"] == "blocked"
tracker.api_get = real

# --- diffing: a show is announced whenever it becomes bookable (new or reopened)
def res(shows_):
    return {"status": "ok", "venue": "Prasads Multiplex: Hyderabad", "shows": shows_}

state = {}
_, _, base = tracker.parse_venue_json(two_eight, D, "doomsday")
def setv(lst, sid, avail):
    return [dict(s, avail=avail, label=tracker.AVAIL_LABEL[avail]) if s["sid"] == sid else s for s in lst]

# base: sid 1 almost full, sid 2 sold out, sid 3 almost full
m = tracker.diff_api(cfg, state, "Prasads", D, res(base), first_run=True)
assert len(m) == 1 and m[0][0].startswith("✅ Available now") and m[0][1:] == (False, True), m
assert "sold out" not in m[0][0] and m[0][0].count("•") == 2, "sold-out shows are never listed"
assert tracker.diff_api(cfg, state, "Prasads", D, res(base), first_run=False) == [], "no change -> silent"

# a new show that is already sold out -> silent
sold_new = base + [{"sid": "5", "event_code": "ET00439706", "name": "Avengers: Doomsday - English",
                    "time": "02:00 PM", "screen": "", "avail": "0", "label": "sold out", "cats": []}]
assert tracker.diff_api(cfg, state, "Prasads", D, res(sold_new), first_run=False) == []

# a new bookable show -> ONE urgent message to everyone, lists only that show
added = sold_new + [{"sid": "4", "event_code": "ET00439706", "name": "Avengers: Doomsday - English",
                     "time": "11:30 AM", "screen": "", "avail": "3", "label": "available", "cats": []}]
m = tracker.diff_api(cfg, state, "Prasads", D, res(added), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🆕 NEW SHOW at") and "11:30 AM" in m[0][0], m
assert m[0][1:] == (True, False) and m[0][0].count("•") == 1

# sid 5 was listed sold out and opens for the first time -> still a NEW show
m = tracker.diff_api(cfg, state, "Prasads", D, res(setv(added, "5", "2")), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🆕 NEW SHOW at") and "02:00 PM" in m[0][0], m

# shows sell out (silent), then free up seats again -> ONE message listing the reopened shows
sold = setv(setv(setv(added, "1", "0"), "4", "0"), "5", "0")
assert tracker.diff_api(cfg, state, "Prasads", D, res(sold), first_run=False) == []
m = tracker.diff_api(cfg, state, "Prasads", D, res(setv(sold, "4", "3")), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🔁 Seats back at") and "NEW" not in m[0][0], m
assert "11:30 AM" in m[0][0] and m[0][0].count("•") == 1 and m[0][1:] == (True, False), m

# a new show AND a reopened one in the same round -> ONE message, new first
both = setv(sold, "5", "3") + [{"sid": "6", "event_code": "ET00439706", "name": "Avengers: Doomsday - English",
                                "time": "09:00 PM", "screen": "", "avail": "3", "label": "available", "cats": []}]
m = tracker.diff_api(cfg, state, "Prasads", D, res(both), first_run=False)
assert len(m) == 1, m
txt = m[0][0]
assert txt.startswith("🆕 NEW SHOW at") and "🔁 Also seats back on:" in txt, txt
assert txt.index("09:00 PM") < txt.index("🔁") < txt.index("02:00 PM"), txt
print(txt, "\n")
# availability level changes while bookable -> silent
assert tracker.diff_api(cfg, state, "Prasads", D, res(setv(both, "6", "1")), first_run=False) == []

# venue with nothing (or only sold-out shows), then bookable shows -> TICKETS AVAILABLE
st2 = {}
assert tracker.diff_api(cfg, st2, "AMB Cinemas", D, res([]), first_run=True) == []
assert tracker.diff_api(cfg, st2, "AMB Cinemas", D, res(setv(setv(base, "1", "0"), "3", "0")), first_run=False) == []
m = tracker.diff_api(cfg, st2, "AMB Cinemas", D, res(base), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🆕 NEW SHOWS at") and m[0][1:] == (True, False), m

# updating a running bot: shows it already knew as bookable stay quiet
old = {"api_seen": {f"Prasads|{D}": {"1": "1", "2": "0", "3": "1"}}}
assert tracker.diff_api(cfg, old, "Prasads", D, res(base), first_run=False) == [], "no burst on upgrade"

# status summary: available shows only
summ = tracker.api_summary(cfg, {("Prasads", D): res(base), ("AMB Cinemas", D): res(setv(base, "1", "0") and setv(setv(setv(base, "1", "0"), "3", "0"), "2", "0"))})
assert "2 shows available" in summ and "AMB Cinemas: sold out" in summ and "sold out)" not in summ, summ

print("API TESTS PASSED")
