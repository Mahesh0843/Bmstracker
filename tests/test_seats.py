"""Offline tests for seat-class tiers. No network."""
import argparse, json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import tracker

D = "20261217"


def cat(name, price, avail):
    return {"PriceDesc": name, "CurPrice": price, "AvailStatus": avail}


def show(sid, t, cats, screen="AUDI 1"):
    return {"SessionId": sid, "ShowTime": t, "AvailStatus": "1", "ScreenName": screen, "Categories": cats}


def reply(children, venue="AMB Cinemas: Gachibowli"):
    return {"ShowDetails": [{"Date": D, "Venues": {"VenueName": venue},
                             "Event": [{"ChildEvents": children}]}]}


def child(name, shows):
    return {"EventName": name, "EventCode": "ET00439706", "ShowTimes": shows}


cfg = {"city": "hyderabad", "movie_slug": "avengers-doomsday", "event_codes": ["ET00439706"],
       "seat_tiers": {"enabled": True, "language": "english", "tiers": {}}}

# --- parsing keeps seat classes
st, venue, shows = tracker.parse_venue_json(reply([
    child("Avengers: Doomsday - English", [show(1, "10:30 PM", [cat("RECLINER", "650.00", "3"),
                                                                 cat("PRIME", "350.00", "1"),
                                                                 cat("CLASSIC", "250.00", "0")])]),
    child("Avengers: Doomsday (Telugu) - Telugu", [show(2, "09:00 AM", [cat("RECLINER", "650.00", "3"),
                                                                          cat("PRIME", "350.00", "3")])]),
]), D, "doomsday")
assert len(shows) == 2 and [c["name"] for c in shows[0]["cats"]] == ["RECLINER", "PRIME", "CLASSIC"]

# --- language filter: English only
assert [s["sid"] for s in tracker.seat_shows(cfg, shows)] == ["1"]

# --- tiers by price: dearest = legendary
m = tracker.class_tiers(cfg, "AMB Cinemas", shows[0]["cats"])
assert m == {"RECLINER": "legendary", "PRIME": "rare", "CLASSIC": "uncommon"}, m
assert tracker.tiers_now(cfg, "AMB Cinemas", shows[0]) == {"legendary": ["RECLINER"], "rare": ["PRIME"]}, \
    "sold-out CLASSIC is not listed"

# --- one class only: no tiering
one = [{"name": "EXECUTIVE", "price": "295.00", "avail": "1"}]
assert tracker.class_tiers(cfg, "Prasads", one) == {"EXECUTIVE": None}

# --- config keywords override price
cfg_kw = dict(cfg, seat_tiers=dict(cfg["seat_tiers"], tiers={"AMB Cinemas": {"legendary": ["prime"], "rare": ["recliner"]}}))
assert tracker.class_tiers(cfg_kw, "AMB Cinemas", shows[0]["cats"]) == \
    {"RECLINER": "rare", "PRIME": "legendary", "CLASSIC": None}

# --- message format
msg = tracker.fmt_seat_show(cfg, "AMB Cinemas", venue, D, shows[0],
                            tracker.tiers_now(cfg, "AMB Cinemas", shows[0]))
print(msg, "\n")
assert msg.startswith("🏆🏆 RECLINER ₹650 AVAILABLE 🏆🏆") and "AUDI 1" in msg
assert "💎 PRIME (₹350) — almost full" in msg and "Legendary" not in msg and "Rare" not in msg
no_leg = dict(shows[0], cats=[dict(c, avail="0") if c["name"] == "RECLINER" else c for c in shows[0]["cats"]])
assert not tracker.fmt_seat_show(cfg, "AMB", venue, D, no_leg, tracker.tiers_now(cfg, "AMB", no_leg)).startswith("🏆")

# --- full loop: one message when a show becomes bookable (new or reopened), with its seat classes
replies = {}
def fake_check(code, date, match):
    st, v, sh = tracker.parse_venue_json(replies[code], date, match)
    return {"status": st, "venue": v, "shows": sh}
tracker.check_venue_api = fake_check
tracker.time.sleep = lambda s: None
tracker.random.uniform = lambda a, b: 0
sent = []
tracker.send_alert = lambda cfg_, text, urgent=False, admin_only=False: sent.append((text, urgent, admin_only))
subs = lambda: [x for x in sent if not x[2]]

loop_cfg = dict(cfg, venues={"AMB Cinemas": ["amb"], "AAA Cinemas": ["aaa"]},
                venue_codes={"AMB Cinemas": ["AMBH"], "AAA Cinemas": ["ACAS"]},
                dates=[D], movie_match="doomsday", poll_seconds_min=1, poll_seconds_max=1, repeat_open_alert=1)
amb_cats = [cat("RECLINER", "650.00", "0"), cat("PRIME", "350.00", "1"), cat("CLASSIC", "250.00", "3")]
aaa_cats = [cat("RECLINER", "350.00", "3"), cat("GOLD", "295.00", "1")]
replies["AMBH"] = reply([child("Avengers: Doomsday - English", [show(11, "10:30 PM", amb_cats)])])
replies["ACAS"] = reply([child("Avengers: Doomsday - English", [])], venue="AAA Cinemas: Ameerpet")
once = argparse.Namespace(once=True, dump=False)

tracker.run_api(loop_cfg, once)                       # round 1 (first run): admin only
assert not subs(), f"round 1 must not alert subscribers: {sent}"
sent.clear()
tracker.run_api(loop_cfg, once)                       # nothing changed
assert not subs(), sent

# AMB recliners free up on an existing show -> NOT a new show -> silent
replies["AMBH"] = reply([child("Avengers: Doomsday - English",
                               [show(11, "10:30 PM", [dict(amb_cats[0], AvailStatus="3")] + amb_cats[1:])])])
sent.clear()
tracker.run_api(loop_cfg, once)
assert not subs(), f"seats freeing up on an existing show must be silent: {sent}"

# a NEW show opens at AAA -> exactly ONE message, with banner and classes inside
replies["ACAS"] = reply([child("Avengers: Doomsday - English", [show(21, "07:30 PM", aaa_cats, "SCREEN 1")])],
                        venue="AAA Cinemas: Ameerpet")
sent.clear()
tracker.run_api(loop_cfg, once)
assert len(subs()) == 1, f"exactly one notification: {sent}"
text, urgent, _ = subs()[0]
print(text, "\n")
assert text.startswith("🏆🏆 RECLINER ₹350 AVAILABLE 🏆🏆\n🆕 NEW SHOW at") and urgent
assert "07:30 PM" in text and "SCREEN 1" in text and "GOLD (₹295) — almost full" in text and "AMB" not in text

# it sells out (silent) and reopens -> ONE message again
replies["ACAS"] = reply([child("Avengers: Doomsday - English",
                               [dict(show(21, "07:30 PM", [dict(c, AvailStatus="0") for c in aaa_cats]),
                                     AvailStatus="0")])],
                        venue="AAA Cinemas: Ameerpet")
tracker.run_api(loop_cfg, once)
replies["ACAS"] = reply([child("Avengers: Doomsday - English", [show(21, "07:30 PM", aaa_cats)])],
                        venue="AAA Cinemas: Ameerpet")
sent.clear()
tracker.run_api(loop_cfg, once)
assert len(subs()) == 1 and "🔁 Seats back at" in subs()[0][0] and "RECLINER (₹350)" in subs()[0][0], \
    f"reopened show -> exactly one message: {sent}"

print(tracker.seats_summary(loop_cfg, {("AAA Cinemas", D): fake_check("ACAS", D, "doomsday")}))
print("SEAT TESTS PASSED")
