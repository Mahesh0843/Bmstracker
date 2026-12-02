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
assert len(m) == 1 and m[0][0].startswith("✅ Already open") and m[0][1] is False
assert tracker.diff_api(cfg, state, "Prasads", D, res(base), first_run=False) == [], "no change -> silent"

added = base + [{"sid": "4", "event_code": "ET00439706", "name": "Avengers: Doomsday - English",
                 "time": "11:30 AM", "screen": "", "avail": "1", "label": "available"}]
m = tracker.diff_api(cfg, state, "Prasads", D, res(added), first_run=False)
assert len(m) == 1 and m[0][0].startswith("➕ New Doomsday shows") and "11:30 AM" in m[0][0], m

flipped = [dict(s, avail="2", label="filling fast") if s["sid"] == "2" else s for s in added]
m = tracker.diff_api(cfg, state, "Prasads", D, res(flipped), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🔄 Availability changed") and "filling fast" in m[0][0], m

# venue with nothing listed, then shows appear -> BOOKINGS OPEN (urgent)
st2 = {}
assert tracker.diff_api(cfg, st2, "AMB Cinemas", D, res([]), first_run=True) == []
m = tracker.diff_api(cfg, st2, "AMB Cinemas", D, res(base), first_run=False)
assert len(m) == 1 and m[0][0].startswith("🚨 BOOKINGS OPEN") and m[0][1] is True, m

print("API TESTS PASSED")
