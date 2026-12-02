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

# --- diffing
def res(shows_):
    return {"status": "ok", "venue": "Prasads Multiplex: Hyderabad", "shows": shows_}

state = {}
_, _, base = tracker.parse_venue_json(two_eight, D, "doomsday")
m = tracker.diff_api(cfg, state, "Prasads", D, res(base), first_run=True)
assert len(m) == 1 and m[0][0].startswith("✅ Already open") and m[0][1:] == (False, True), m
assert tracker.diff_api(cfg, state, "Prasads", D, res(base), first_run=False) == [], "no change -> silent"

added = base + [{"sid": "4", "event_code": "ET00439706", "name": "Avengers: Doomsday - English",
                 "time": "11:30 AM", "screen": "", "avail": "3", "label": "available"}]
m = tracker.diff_api(cfg, state, "Prasads", D, res(added), first_run=False)
assert len(m) == 1 and m[0][0].startswith("➕ New Doomsday shows") and "11:30 AM" in m[0][0], m
assert m[0][1:] == (True, False), "new shows go to everyone"

def setv(lst, sid, avail):
    return [dict(s, avail=avail, label=tracker.AVAIL_LABEL[avail]) if s["sid"] == sid else s for s in lst]

# sold out (0) -> bookable: urgent, to everyone
reopened = setv(added, "2", "2")
m = tracker.diff_api(cfg, state, "Prasads", D, res(reopened), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🚨 TICKETS AVAILABLE again") and m[0][1:] == (True, False), m

# bookable level change (2 -> 1) -> silent
assert tracker.diff_api(cfg, state, "Prasads", D, res(setv(reopened, "2", "1")), first_run=False) == []

# bookable -> sold out: admin only
m = tracker.diff_api(cfg, state, "Prasads", D, res(setv(setv(reopened, "2", "1"), "4", "0")), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🔴 Sold out") and m[0][1:] == (False, True), m

# venue with nothing listed, then shows appear -> BOOKINGS OPEN (urgent, everyone)
st2 = {}
assert tracker.diff_api(cfg, st2, "AMB Cinemas", D, res([]), first_run=True) == []
m = tracker.diff_api(cfg, st2, "AMB Cinemas", D, res(base), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🚨 BOOKINGS OPEN") and m[0][1:] == (True, False), m

print("API TESTS PASSED")
