#!/usr/bin/env python3
"""
Doomsday BookMyShow tracker
---------------------------
Watches BookMyShow Hyderabad for Avengers: Doomsday shows at Prasads,
Allu Cinemas, AMB Cinemas and AAA Cinemas on Dec 17 & 18, and pings you on Telegram
and/or ntfy the moment bookings open or new shows get added.

Secrets come from environment variables (see .env.example):
  TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_ID, PROXY_URL (optional)

Usage:
  python tracker.py                 # run forever (bot + tracker)
  python tracker.py --once          # one check, print result, exit
  python tracker.py --test-alert    # send a test message to your phone
  python tracker.py --dump          # save page text + screenshot for debugging
"""

import argparse
import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", HERE))   # /data inside Docker
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = HERE / "config.json"
STATE_PATH = DATA_DIR / "state.json"
SUBS_PATH = DATA_DIR / "subscribers.json"
PROFILE_DIR = DATA_DIR / "bms_profile"
DUMP_DIR = DATA_DIR / "dumps"

TIME_RE = re.compile(r"\b(\d{1,2}:\d{2}\s?[AP]M)\b", re.I)
BLOCK_MARKERS = (
    "access denied", "attention required", "verify you are human",
    "just a moment", "are you a robot", "request blocked", "captcha",
    "you have been blocked", "you are unable to access", "cloudflare ray id",
)


# ----------------------------------------------------------------- utils
def log(msg):
    print(f"[{datetime.now():%d %b %H:%M:%S}] {msg}", flush=True)


def pretty_date(code):
    return datetime.strptime(code, "%Y%m%d").strftime("%a %d %b")


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.replace(path)


def booking_url(cfg, code, date):
    return (f"https://in.bookmyshow.com/movies/{cfg['city']}/{cfg['movie_slug']}"
            f"/buytickets/{code}/{date}")


# ----------------------------------------------------------- telegram bot
class TelegramBot:
    """Public bot: /start subscribes, /stop unsubscribes, /status shows what's
    open right now. Alerts are broadcast to every subscriber; tracker health
    messages go only to the admin."""

    HELP = ("🎬 Avengers: Doomsday — Hyderabad ticket alerts\n"
            "Prasads · Allu Cinemas · AMB Cinemas · AAA Cinemas · 17 & 18 Dec\n\n"
            "I'll message you the moment bookings open or new shows are added.\n\n"
            "/status — what's open right now\n"
            "/seats — which seat classes have seats, with prices\n"
            "/stop — stop alerts\n"
            "/start — resume alerts")

    def __init__(self, token, admin_id=None, api=None):
        self.token = token
        self.admin_id = str(admin_id) if admin_id else None
        self.api = (api or os.environ.get("TELEGRAM_API", "https://api.telegram.org")).rstrip("/")
        self.subs = set(map(str, load_json(SUBS_PATH, [])))
        if self.admin_id:
            self.subs.add(self.admin_id)
        self.lock = threading.Lock()
        self.status_text = "⏳ First check is still running — try again in a minute."
        self.seats_text = "💺 Seat classes aren't being tracked yet."
        self.classes_text = "no classes seen yet"
        self.offset = 0

    def _call(self, method, params, timeout=20):
        data = urllib.parse.urlencode(params).encode()
        with urllib.request.urlopen(f"{self.api}/bot{self.token}/{method}",
                                    data, timeout=timeout) as r:
            return json.loads(r.read())

    def _save(self):
        save_json(SUBS_PATH, sorted(self.subs))

    def send(self, chat_id, text):
        try:
            self._call("sendMessage", {"chat_id": chat_id, "text": text,
                                       "disable_web_page_preview": "true"})
            return True
        except urllib.error.HTTPError as e:
            if e.code in (400, 403):  # user blocked the bot / chat gone
                with self.lock:
                    if str(chat_id) != self.admin_id:
                        self.subs.discard(str(chat_id))
                        self._save()
                log(f"Removed subscriber {chat_id} ({e.code})")
            elif e.code == 429:
                time.sleep(5)
                return self.send(chat_id, text)
            else:
                log(f"Telegram {e.code} for {chat_id}")
        except Exception as e:
            log(f"Telegram send failed: {e}")
        return False

    def broadcast(self, text):
        with self.lock:
            targets = list(self.subs)
        ok = sum(self.send(c, text) for c in targets if not time.sleep(0.05))
        log(f"Broadcast to {ok}/{len(targets)} subscribers")
        return ok

    def to_admin(self, text):
        if self.admin_id:
            self.send(self.admin_id, text)

    def handle(self, msg):
        chat = str(msg["chat"]["id"])
        cmd = (msg.get("text") or "").split("@")[0].split()[0:1]
        cmd = cmd[0].lower() if cmd else ""
        if cmd == "/start":
            with self.lock:
                new = chat not in self.subs
                self.subs.add(chat)
                self._save()
            ok = self.send(chat, ("✅ Subscribed!\n\n" if new else "You're already subscribed.\n\n")
                           + self.HELP + "\n\n" + self.status_text)
            if new and ok:
                self.to_admin(f"➕ New subscriber ({len(self.subs)} total)")
        elif cmd == "/stop":
            with self.lock:
                self.subs.discard(chat)
                self._save()
            self.send(chat, "🔕 Alerts stopped. Send /start to resume.")
        elif cmd == "/status":
            self.send(chat, self.status_text)
        elif cmd == "/seats":
            self.send(chat, self.seats_text)
        elif cmd == "/classes" and chat == self.admin_id:
            self.send(chat, "🎟 Seat classes seen (dearest first):\n" + self.classes_text)
        elif cmd == "/subs" and chat == self.admin_id:
            self.send(chat, f"👥 {len(self.subs)} subscribers")
        else:
            self.send(chat, self.HELP)

    def poll_forever(self):
        while True:
            try:
                res = self._call("getUpdates", {"offset": self.offset, "timeout": 25,
                                                "allowed_updates": '["message"]'},
                                 timeout=35)
                for upd in res.get("result", []):
                    self.offset = upd["update_id"] + 1
                    if "message" in upd:
                        self.handle(upd["message"])
            except Exception as e:
                log(f"Bot polling error: {e}")
                time.sleep(5)

    def start(self):
        threading.Thread(target=self.poll_forever, daemon=True).start()
        log(f"Telegram bot polling. {len(self.subs)} subscribers loaded.")


BOT = None  # set in run()


# ---------------------------------------------------------------- alerts
def send_alert(cfg, text, urgent=False, admin_only=False):
    sent = False
    if BOT:
        if admin_only:
            BOT.to_admin(text)
        else:
            BOT.broadcast(text)
        sent = True
    topic = cfg.get("ntfy_topic")
    if topic:
        try:
            req = urllib.request.Request(
                f"https://ntfy.sh/{topic}", data=text.encode("utf-8"),
                headers={"Title": "Doomsday tracker",
                         "Priority": "urgent" if urgent else "default",
                         "Tags": "rotating_light" if urgent else "film_projector"})
            urllib.request.urlopen(req, timeout=15)
            sent = True
        except Exception as e:
            log(f"ntfy failed: {e}")
    if urgent:
        print("\a", end="", flush=True)  # terminal beep
    if not sent:
        log("(no alert channel configured — message below)")
    print(text, flush=True)


# --------------------------------------------------------------- parsing
# Runs inside the page. For every element whose own text looks like one of
# our venue names, find the smallest ancestor that also contains a showtime:
# that's the venue's card. Then collect the showtime chips inside it.
EXTRACT_JS = r"""
(keywords) => {
  const TIME = /\b\d{1,2}:\d{2}\s?[AP]M\b/i;
  const kw = keywords.map(k => k.toLowerCase());
  const out = [];
  const seen = new Set();
  const all = document.querySelectorAll('body *');
  for (const el of all) {
    if (el.children.length > 3) continue;
    const t = (el.innerText || '').trim();
    if (!t || t.length > 90 || TIME.test(t)) continue;
    const low = t.toLowerCase();
    if (!kw.some(k => low.includes(k))) continue;
    // use the deepest element holding the name (skip wrappers like "Name INFO")
    if ([...el.children].some(ch => kw.some(k =>
        (ch.innerText || '').toLowerCase().includes(k)))) continue;
    // climb to the venue card
    let card = el.parentElement, hops = 0;
    while (card && hops < 12 && !TIME.test(card.innerText || '')) {
      card = card.parentElement; hops++;
    }
    if (!card || seen.has(card)) continue;
    const cardText = card.innerText || '';
    if (cardText.length > 4000) continue;          // climbed too far
    seen.add(card);
    const shows = [];
    for (const c of card.querySelectorAll('*')) {
      const ct = (c.innerText || '').trim();
      if (!TIME.test(ct) || ct.length > 60) continue;
      // keep the outermost small element that holds a single time
      const m = ct.match(/\b\d{1,2}:\d{2}\s?[AP]M\b/gi) || [];
      if (m.length !== 1) continue;
      const p = c.parentElement;
      const pt = p ? (p.innerText || '').trim() : '';
      const pm = pt.match(/\b\d{1,2}:\d{2}\s?[AP]M\b/gi) || [];
      if (p && p !== card && pm.length === 1 && pt.length <= 60) continue;
      // walk down to the chip that actually carries BMS's colour code
      let node = c, border = '', color = '', cs = getComputedStyle(c);
      while (node) {
        const s = getComputedStyle(node);
        if (!border && s.borderStyle !== 'none' && parseFloat(s.borderWidth) > 0)
          border = s.borderColor;
        color = s.color;
        node = [...node.children].find(ch => TIME.test(ch.innerText || ''));
      }
      shows.push({text: ct, color: color, border: border,
                  disabled: c.getAttribute('aria-disabled') === 'true' ||
                            cs.cursor === 'not-allowed' ||
                            parseFloat(cs.opacity) < 0.6});
    }
    out.push({title: t, shows});
  }
  return out;
}
"""


def classify_rgb(rgb):
    """Rough BMS colour code: green=available, orange/yellow=fast filling,
    red=almost full, grey=sold out."""
    m = re.findall(r"\d+", rgb or "")
    if len(m) < 3:
        return ""
    r, g, b = map(int, m[:3])
    if abs(r - g) < 25 and abs(g - b) < 25:
        return "sold out?" if r > 120 else ""
    if g > r + 30 and g > b:
        return "available"
    if r > 180 and g > 120 and b < 100:
        return "filling fast"
    if r > g + 60 and r > b + 60:
        return "almost full"
    return ""


def normalize_show(raw):
    text = " ".join(raw["text"].split())
    tm = TIME_RE.search(text)
    if tm:
        t = tm.group(1).upper().replace(" ", "")
        t = t[:-2] + " " + t[-2:]  # "10:30PM" -> "10:30 PM"
    else:
        t = text
    tag = TIME_RE.sub("", text).strip(" -·|")
    status = "sold out" if raw.get("disabled") else (
        classify_rgb(raw.get("border")) or classify_rgb(raw.get("color")))
    return {"time": t, "tag": tag.upper(), "status": status}


def parse_text_fallback(text, venues):
    """Used if the DOM approach finds nothing: walk the visible text, start a
    block at our venue name, stop at the next line that looks like a venue."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    venue_like = re.compile(r"^[A-Za-z][^:]{1,60}:\s.{2,80}$")
    result = {}
    for i, line in enumerate(lines):
        low = line.lower()
        for label, kws in venues.items():
            if any(k in low for k in kws) and not TIME_RE.search(line):
                shows = []
                for nxt in lines[i + 1:i + 60]:
                    if venue_like.match(nxt) and not TIME_RE.search(nxt):
                        break
                    for tm in TIME_RE.findall(nxt):
                        tag = TIME_RE.sub("", nxt).strip()
                        shows.append({"text": f"{tm} {tag}"})
                if shows:
                    result.setdefault(label, {})[line] = [normalize_show(s) for s in shows]
    return result


def group_dom_results(raw_cards, venues):
    result = {}
    for card in raw_cards:
        low = card["title"].lower()
        for label, kws in venues.items():
            if any(k in low for k in kws) and card["shows"]:
                shows = [normalize_show(s) for s in card["shows"]]
                uniq = {(s["time"], s["tag"]): s for s in shows}
                result.setdefault(label, {})[card["title"]] = list(uniq.values())
    return result


# ------------------------------------------------------------------ check
def check_page(page, cfg, code, date, dump=False):
    """Returns dict: status in {ok, date_not_open, blocked, error}, venues."""
    url = booking_url(cfg, code, date)
    all_kws = [k for kws in cfg["venues"].values() for k in kws]
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_function(
                "() => /\\d{1,2}:\\d{2}\\s?[AP]M/i.test(document.body.innerText)",
                timeout=20000)
        except Exception:
            pass  # no showtimes visible — could be legit (not open yet)
        page.wait_for_timeout(1500)  # let lazy lists render
        # scroll to force lazy-loaded venues
        for _ in range(6):
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(400)
        text = page.inner_text("body")
        final_url = page.url
        raw = page.evaluate(EXTRACT_JS, all_kws)
    except Exception as e:
        return {"status": "error", "detail": str(e)[:200], "venues": {}}

    if dump:
        DUMP_DIR.mkdir(exist_ok=True)
        stem = DUMP_DIR / f"{code}_{date}"
        stem.with_suffix(".txt").write_text(f"URL: {final_url}\n\n{text}")
        page.screenshot(path=str(stem.with_suffix(".png")), full_page=True)
        log(f"Dumped {stem}.txt/.png")

    low = text.lower()
    if any(m in low for m in BLOCK_MARKERS) and not TIME_RE.search(text):
        return {"status": "blocked", "detail": final_url, "venues": {}}
    if date not in final_url:
        return {"status": "date_not_open", "detail": final_url, "venues": {}}

    venues = group_dom_results(raw, cfg["venues"])
    if not venues:
        venues = parse_text_fallback(text, cfg["venues"])
    has_any_show = bool(TIME_RE.search(text))
    return {"status": "ok", "venues": venues, "date_has_shows": has_any_show}


# ------------------------------------------------------------- diffing
def fmt_shows(shows):
    parts = []
    for s in sorted(shows, key=lambda s: datetime.strptime(s["time"], "%I:%M %p")
                    if TIME_RE.fullmatch(s["time"]) else datetime.min):
        bit = s["time"]
        if s["tag"]:
            bit += f" {s['tag']}"
        if s["status"]:
            bit += f" ({s['status']})"
        parts.append(bit)
    return "\n   • " + "\n   • ".join(parts)


def diff_and_alert(cfg, state, code, date, res, first_run):
    """Compare a check result with stored state; send alerts. Returns
    list of 'opened' URLs so we can auto-open the browser."""
    key = f"{code}|{date}"
    prev = state.setdefault("seen", {}).setdefault(key, {})
    url = booking_url(cfg, code, date)
    opened = []
    msgs = []

    if res.get("date_has_shows") and not state.setdefault("date_open", {}).get(key):
        state["date_open"][key] = True
        if not res["venues"] and not first_run:
            msgs.append((f"📅 {pretty_date(date)} is now open on BookMyShow Hyderabad "
                         f"— but not yet at Prasads/Allu/AMB/AAA. Watching…\n{url}", False))

    for label, titles in res["venues"].items():
        for title, shows in titles.items():
            old = set(prev.get(title, []))
            now = {f"{s['time']}|{s['tag']}" for s in shows}
            new_keys = now - old
            if not old and now:
                head = ("✅ Already open" if first_run else "🚨 BOOKINGS OPEN")
                msgs.append((f"{head}: {title}\n🎬 Avengers: Doomsday — {pretty_date(date)}"
                             f"{fmt_shows(shows)}\n\n👉 {url}", not first_run))
                if not first_run:
                    opened.append(url)
            elif new_keys:
                added = [s for s in shows if f"{s['time']}|{s['tag']}" in new_keys]
                msgs.append((f"➕ New shows at {title} — {pretty_date(date)}"
                             f"{fmt_shows(added)}\n\n👉 {url}", True))
                opened.append(url)
            prev[title] = sorted(old | now)

    for text, urgent in msgs:
        repeats = cfg.get("repeat_open_alert", 1) if urgent and "BOOKINGS OPEN" in text else 1
        for i in range(max(1, repeats)):
            # first snapshot goes to admin only; subscribers see it via /start or /status
            send_alert(cfg, text, urgent=urgent, admin_only=first_run)
            if i < repeats - 1:
                time.sleep(15)
    return opened


def summary_line(cfg, results):
    lines = []
    for (code, date), res in results.items():
        st = res["status"]
        if st != "ok":
            nice = {"date_not_open": "date not open on BMS yet",
                    "blocked": "⚠️ blocked by BMS", "error": "⚠️ page error"}
            lines.append(f"{pretty_date(date)}: {nice.get(st, st)}")
            continue
        for label in cfg["venues"]:
            got = res["venues"].get(label)
            n = sum(len(v) for v in got.values()) if got else 0
            lines.append(f"{pretty_date(date)} · {label}: {n} show{'s' if n > 1 else ''}" if n
                         else f"{pretty_date(date)} · {label}: not yet")
    return "\n".join(lines)


# ------------------------------------------------------- new movie watcher
MOVIES_JS = r"""
() => {
  const out = {};
  for (const a of document.querySelectorAll('a[href*="/movies/"]')) {
    const m = a.href.match(/\/movies\/[^/]+\/([^/?#]+)\/(ET\d+)/i);
    if (!m) continue;
    const id = m[2].toUpperCase();
    const txt = (a.innerText || '').split('\n').map(x => x.trim()).filter(Boolean);
    const title = txt.find(t => t.length > 2 && !/^(\d|UA|A$|U$|S$|\u2605)/.test(t) && !/votes|%|interested/i.test(t));
    if (!out[id] || (title && !out[id].title))
      out[id] = {slug: m[1], title: title || ''};
  }
  return out;
}
"""


def pretty_slug(slug):
    return " ".join(w.capitalize() for w in slug.split("-"))


def check_new_movies(page, cfg, state, first_run):
    """Watch the Hyderabad movie listing; alert when a movie appears that we
    haven't seen. First run only records a baseline (no alert spam)."""
    url = f"https://in.bookmyshow.com/explore/movies-{cfg['city']}"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)
        for _ in range(8):
            page.mouse.wheel(0, 5000)
            page.wait_for_timeout(500)
        found = page.evaluate(MOVIES_JS)
    except Exception as e:
        log(f"Movie list check failed: {str(e)[:120]}")
        return
    if not found:
        log("Movie list: nothing parsed (page blocked or layout changed)")
        return
    known = state.setdefault("movies", {})
    new = {k: v for k, v in found.items() if k not in known}
    for k, v in found.items():
        known[k] = v["title"] or pretty_slug(v["slug"])
    log(f"Movie list: {len(found)} movies, {len(new)} new")
    if first_run or not state.get("movies_baselined"):
        state["movies_baselined"] = True
        return
    for k, v in new.items():
        title = v["title"] or pretty_slug(v["slug"])
        link = f"https://in.bookmyshow.com/movies/{cfg['city']}/{v['slug']}/{k}"
        send_alert(cfg, f"🆕 New movie listed in {cfg['city'].title()}: {title}\n\n👉 {link}",
                   urgent=False)


def reminder_text(cfg):
    code = cfg["event_codes"][0]
    page = f"https://in.bookmyshow.com/movies/{cfg['city']}/{cfg['movie_slug']}/{code}"
    links = "\n".join(f"{pretty_date(d)}: {booking_url(cfg, code, d)}" for d in cfg["dates"])
    return ("🔔 Avengers: Doomsday — Hyderabad (Prasads / Allu / AMB / AAA, 17 & 18 Dec)\n\n"
            "Turn on BookMyShow's own alert so you hear the moment bookings open:\n"
            f"1. Open {page}\n"
            "2. Tap the 🔔 Notify me / Interested button and allow notifications "
            "in the BookMyShow app.\n\n"
            f"Check booking directly:\n{links}")


def run_reminder_bot(cfg):
    """No-browser mode: the bot answers /start and /status with the BMS links
    and re-sends a 'tap Notify me' reminder every reminder_hours."""
    BOT.status_text = reminder_text(cfg)
    BOT.start()
    hours = cfg.get("reminder_hours", 24)
    log(f"Reminder mode (no scraping). Reminder every {hours}h." if hours
        else "Reminder mode (no scraping). Periodic reminders off.")
    last = time.time()
    while True:
        time.sleep(30)
        if hours and time.time() - last >= hours * 3600:
            BOT.broadcast(reminder_text(cfg))
            last = time.time()


# ------------------------------------------------ API mode (no browser)
# Prasads' own site (prasadz.com) embeds BookMyShow's cinema widget, which
# reads showtimes from this JSON API. It answers plain requests, so no
# browser is needed. We identify ourselves honestly via the User-Agent.
API_BASE = "https://cinemas.bookmyshow.com/api"
API_UA = "bmstracker/1.0 (personal ticket alert bot)"
# Checked against BMS seat pages: 0 = "seats are sold out", 1 = "ALMOST FULL".
AVAIL_LABEL = {"0": "sold out", "1": "almost full", "2": "filling fast", "3": "available"}


def bookable(code):
    return code in ("1", "2", "3")


def api_get(path, params, timeout=30):
    url = f"{API_BASE}/{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": API_UA,
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        raise ValueError("non-JSON reply (blocked?)")


def parse_venue_json(data, date, match):
    """Pull the shows whose movie name contains `match` out of a
    getShowtimesByVenue reply. Returns (status, venue_name, shows)."""
    details = (data or {}).get("ShowDetails") or []
    if not details:
        return "date_not_open", "", []
    sd = details[0]
    # an unopened date silently returns another day's shows: check the echo
    if sd.get("Date") != date:
        return "date_not_open", "", []
    venue_name = (sd.get("Venues") or {}).get("VenueName", "")
    shows = []
    for ev in sd.get("Event") or []:
        for ch in ev.get("ChildEvents") or []:
            name = ch.get("EventName", "")
            if match not in name.lower():
                continue
            for s in ch.get("ShowTimes") or []:
                code = str(s.get("AvailStatus", ""))
                shows.append({
                    "sid": str(s.get("SessionId")),
                    "event_code": ch.get("EventCode", ""),
                    "name": name,
                    "time": s.get("ShowTime", ""),
                    "screen": s.get("ScreenName", ""),
                    "avail": code,
                    "label": AVAIL_LABEL.get(code, f"status {code}"),
                    "cats": [{"name": (c.get("PriceDesc") or "").strip(),
                              "avail": str(c.get("AvailStatus", "")),
                              "price": c.get("CurPrice", "")}
                             for c in (s.get("Categories") or [])],
                })
    return "ok", venue_name, shows


def check_venue_api(code, date, match):
    try:
        data = api_get("getShowtimesByVenue", {"venueCode": code, "dateCode": date})
    except urllib.error.HTTPError as e:
        st = "blocked" if e.code in (403, 429, 503) else "error"
        return {"status": st, "detail": f"HTTP {e.code}", "shows": [], "venue": ""}
    except ValueError as e:
        return {"status": "blocked", "detail": str(e), "shows": [], "venue": ""}
    except Exception as e:
        return {"status": "error", "detail": str(e)[:150], "shows": [], "venue": ""}
    st, vname, shows = parse_venue_json(data, date, match)
    return {"status": st, "venue": vname, "shows": shows}


def discover_venue_codes(cfg, state):
    """Look up venue codes by name in BMS's cinema list, for venues that
    have none yet (e.g. Allu Cinemas). Found codes are kept in state."""
    known = state.setdefault("venue_codes", {})
    missing = [l for l in cfg["venues"] if not (cfg.get("venue_codes", {}).get(l) or known.get(l))]
    if not missing:
        return
    try:
        venues = api_get("getCinemaList", {"cinemaListCall": "true"}, timeout=90).get("venues") or []
    except Exception as e:
        log(f"Venue discovery failed: {str(e)[:120]}")
        return
    for label in missing:
        kws = cfg["venues"][label]
        hits = [v["VenueCode"] for v in venues
                if any(k in (v.get("VenueName") or "").lower() for k in kws)]
        if hits:
            known[label] = hits
            log(f"Discovered venue code(s) for {label}: {hits}")
            send_alert(cfg, f"🔎 Now also tracking {label} ({', '.join(hits)})", admin_only=True)
        else:
            close = sorted({v.get("VenueName", "") for v in venues
                            if any(w in (v.get("VenueName") or "").lower()
                                   for k in kws for w in k.split()[:1])})[:8]
            log(f"No venue code found for {label} in {len(venues)} cinemas. Similar: {close}")
            if not state.setdefault("warned_no_code", {}).get(label):
                state["warned_no_code"][label] = True
                send_alert(cfg, f"⚠️ Couldn't find {label} on BookMyShow's cinema list, so it "
                                f"isn't being tracked.\nSimilar names: {', '.join(close) or 'none'}\n\n"
                                f"Fix: open {label} in BookMyShow, copy the 4-letter code from the "
                                f"URL (…/buytickets/XXXX/…) and add it under venue_codes in config.json.",
                           admin_only=True)


def venue_codes(cfg, state):
    out = {}
    for label in cfg["venues"]:
        codes = cfg.get("venue_codes", {}).get(label) or state.get("venue_codes", {}).get(label) or []
        if codes:
            out[label] = codes
    return out


def fmt_api_shows(shows):
    lines = []
    for s in sorted(shows, key=lambda s: (datetime.strptime(s["time"], "%I:%M %p")
                                          if TIME_RE.fullmatch(s["time"] or "") else datetime.min,
                                          s["name"])):
        lines.append(f"{s['time']} — {s['name'].replace('Avengers: Doomsday', '').strip(' -') or '2D'}"
                     f" ({s['label']})")
    return "\n   • " + "\n   • ".join(lines)


def seat_lines(cfg, label, show):
    """Seat classes with seats for one English show, as extra lines."""
    if not cfg.get("seat_tiers", {}).get("enabled") or not seat_shows(cfg, [show]):
        return [], None
    tiers = tiers_now(cfg, label, show)
    cats = {c["name"]: c for c in show["cats"]}
    lines = [f"      {TIER_ICON[t]} {n} ({fmt_price(cats[n]['price'])}) — "
             f"{AVAIL_LABEL.get(cats[n]['avail'], '')}" for t in TIERS for n in tiers.get(t, [])]
    top = " / ".join(f"{n} {fmt_price(cats[n]['price'])}" for n in tiers.get("legendary", []))
    return lines, top or None


def diff_api(cfg, state, label, date, res, first_run):
    """Compare by SessionId. Returns list of (text, urgent, admin_only).
    A show is announced whenever it becomes bookable: newly listed, or
    seats freed up again after it sold out. One message per batch, with
    the seat classes for those shows inside it."""
    key = f"{label}|{date}"
    prev = state.setdefault("api_seen", {}).get(key)
    now = {s["sid"]: s for s in res["shows"]}
    fresh = [s for s in now.values() if bookable(s["avail"])
             and (prev is None or s["sid"] not in prev or not bookable(prev[s["sid"]]))]
    # shows that have ever been bookable: anything else opening is a NEW show
    ever_all = state.setdefault("api_ever", {})
    if key not in ever_all:   # updating a running bot: everything already seen counts as known
        ever_all[key] = sorted((prev or {}).keys())
    ever = set(ever_all[key])
    msgs = []
    if fresh:
        title = res.get("venue") or label
        link = booking_url(cfg, fresh[0]["event_code"] or cfg["event_codes"][0], date)
        new = [s for s in fresh if s["sid"] not in ever]
        back = [s for s in fresh if s not in new]
        banners = []

        def lines(group):
            out = []
            for s in sorted(group, key=show_sort_key):
                out.append(f"   • {s['time']} — {s['name'].replace('Avengers: Doomsday', '').strip(' -') or '2D'}"
                           f"{' · ' + s['screen'] if s.get('screen') else ''} ({s['label']})")
                extra, top = seat_lines(cfg, label, s)
                out += extra
                if top:
                    banners.append(top)
            return out

        if first_run:
            parts = [f"✅ Available now: {title}", f"🎬 Avengers: Doomsday — {pretty_date(date)}"] + lines(fresh)
        else:
            parts = []
            if new:
                parts += [f"🆕 NEW SHOW{'S' if len(new) > 1 else ''} at {title}",
                          f"🎬 Avengers: Doomsday — {pretty_date(date)}"] + lines(new)
            if back:
                if new:
                    parts += ["", "🔁 Also seats back on:"] + lines(back)
                else:
                    parts += [f"🔁 Seats back at {title}",
                              f"🎬 Avengers: Doomsday — {pretty_date(date)}"] + lines(back)
        banner = f"🏆🏆 {' / '.join(dict.fromkeys(banners))} AVAILABLE 🏆🏆\n" if banners and not first_run else ""
        msgs.append((banner + "\n".join(parts) + f"\n\n👉 {link}", not first_run, first_run))
    ever_all[key] = sorted(ever | {sid for sid, s in now.items() if bookable(s["avail"])})
    state["api_seen"][key] = {sid: s["avail"] for sid, s in now.items()}
    return msgs


def api_summary(cfg, results):
    lines = []
    for (label, date), res in results.items():
        st = res["status"]
        if st == "ok":
            avail = [s for s in res["shows"] if bookable(s["avail"])]
            head = f"{pretty_date(date)} · {label}:"
            if avail:
                lines.append(f"{head} {len(avail)} show{'s' if len(avail) != 1 else ''} available"
                             + fmt_api_shows(avail))
            else:
                lines.append(f"{head} sold out" if res["shows"] else f"{head} not yet")
        else:
            nice = {"date_not_open": "date not open yet", "blocked": "⚠️ blocked",
                    "error": "⚠️ error", "no_code": "not tracked yet (no venue code)"}
            lines.append(f"{pretty_date(date)} · {label}: {nice.get(st, st)}")
    return "\n".join(lines)


# ------------------------------------------------ seat-class tiers
# BookMyShow's public showtime data gives availability per seat class
# (e.g. RECLINER, EXECUTIVE), not per row. Classes are mapped to tiers:
# per-venue keywords from config, else by price (dearest = Legendary).
TIERS = ("legendary", "rare", "uncommon")
TIER_ICON = {"legendary": "🏆", "rare": "💎", "uncommon": "✨"}


def class_tiers(cfg, label, cats):
    """Map each seat-class name to a tier (or None)."""
    conf = (cfg.get("seat_tiers", {}).get("tiers") or {}).get(label)
    out = {}
    if conf:
        for c in cats:
            low = c["name"].lower()
            out[c["name"]] = next((t for t in TIERS if any(k in low for k in conf.get(t, []))), None)
        return out
    priced = sorted({c["name"]: c for c in cats}.values(),
                    key=lambda c: -float(c["price"] or 0))
    if len(priced) < 2:                   # one class only: no tiering possible
        return {c["name"]: None for c in cats}
    for i, c in enumerate(priced):
        out[c["name"]] = TIERS[i] if i < len(TIERS) else None
    return out


def seat_shows(cfg, shows):
    lang = (cfg.get("seat_tiers", {}).get("language") or "").lower()
    return [s for s in shows if s.get("cats") and (not lang or lang in s["name"].lower())]


def tiers_now(cfg, label, show):
    """{tier: [class names with seats]} for one show."""
    mapping = class_tiers(cfg, label, show["cats"])
    got = {}
    for c in show["cats"]:
        t = mapping.get(c["name"])
        if t and bookable(c["avail"]):
            got.setdefault(t, []).append(c["name"])
    return got


def fmt_price(p):
    try:
        return f"₹{float(p):g}"
    except (TypeError, ValueError):
        return ""


def fmt_seat_show(cfg, label, venue, date, show, tiers):
    """One screen + show. Uses the theatre's own class names and prices;
    the icon only marks how prized the class is (🏆 top, 💎 next, ✨ third)."""
    cats = {c["name"]: c for c in show["cats"]}
    lines = []
    if "legendary" in tiers:
        top = " / ".join(f"{n} {fmt_price(cats[n]['price'])}" for n in tiers["legendary"])
        lines.append(f"🏆🏆 {top} AVAILABLE 🏆🏆")
    edition = show["name"].replace("Avengers: Doomsday", "").strip(" -") or "2D"
    screen = f" · {show['screen']}" if show.get("screen") else ""
    lines.append(f"{venue or label}{screen} · {pretty_date(date)} {show['time']}")
    lines.append(f"🎬 {edition}")
    for t in TIERS:
        for n in tiers.get(t, []):
            c = cats[n]
            lines.append(f"{TIER_ICON[t]} {n} ({fmt_price(c['price'])}) — {AVAIL_LABEL.get(c['avail'], '')}")
    return "\n".join(lines)


def show_sort_key(s):
    try:
        return datetime.strptime(s["time"], "%I:%M %p")
    except (ValueError, KeyError):
        return datetime.min


def seats_summary(cfg, results):
    lines = []
    for (label, date), res in results.items():
        if res["status"] != "ok":
            continue
        for s in sorted(seat_shows(cfg, res["shows"]), key=show_sort_key):
            now = tiers_now(cfg, label, s)
            if now:
                lines.append(fmt_seat_show(cfg, label, res.get("venue"), date, s, now))
    if not lines:
        return "💺 None of the tracked seat classes have seats right now."
    return "💺 Seats by class right now\n\n" + "\n\n".join(lines)


def classes_summary(results):
    """Admin helper: every seat class seen, per venue, with price."""
    seen = {}
    for (label, _), res in results.items():
        for s in res.get("shows", []):
            for c in s.get("cats", []):
                seen.setdefault(label, {})[c["name"]] = c["price"]
    return "\n".join(f"{l}: " + ", ".join(f"{n} ₹{p}" for n, p in sorted(v.items(), key=lambda x: -float(x[1] or 0)))
                     for l, v in seen.items()) or "no classes seen yet"


def run_api(cfg, args):
    match = cfg.get("movie_match", "doomsday").lower()
    state = load_json(STATE_PATH, {})
    first_run = not state.get("initialized")
    fail_streak, warned_blocked = 0, False
    last_heartbeat, rounds = time.time(), 0
    log("Tracker started (API mode, no browser).")
    while True:
        missing = [l for l in cfg["venues"] if not (cfg.get("venue_codes", {}).get(l)
                                                     or state.get("venue_codes", {}).get(l))]
        if rounds % (6 if missing else cfg.get("discover_every", 72)) == 0:
            discover_venue_codes(cfg, state)
        codes = venue_codes(cfg, state)
        results = {}
        for date in cfg["dates"]:
            for label in cfg["venues"]:
                if label not in codes:
                    results[(label, date)] = {"status": "no_code", "shows": []}
                    continue
                parts = []
                for code in codes[label]:
                    parts.append(check_venue_api(code, date, match))
                    time.sleep(random.uniform(1, 3))
                oks = [p for p in parts if p["status"] == "ok"]
                if oks:
                    merged = {"status": "ok", "venue": oks[0]["venue"],
                              "shows": [s for p in oks for s in p["shows"]]}
                else:
                    merged = next((p for p in parts if p["status"] in ("blocked", "error")),
                                  parts[0])
                results[(label, date)] = merged
                log(f"{label} {pretty_date(date)} → {merged['status']} "
                    f"{len(merged['shows'])} shows {merged.get('detail', '')}")
                if merged["status"] == "ok":
                    # one message per new batch of shows; never repeated
                    for text, urgent, admin_only in diff_api(cfg, state, label, date, merged, first_run):
                        send_alert(cfg, text, urgent=urgent, admin_only=admin_only)
        rounds += 1

        checked = [r for r in results.values() if r["status"] != "no_code"]
        bad = [r for r in checked if r["status"] in ("blocked", "error")]
        fail_streak = fail_streak + 1 if checked and len(bad) == len(checked) else 0
        if fail_streak >= 3 and not warned_blocked:
            send_alert(cfg, "⚠️ Tracker can't read the BookMyShow cinema API (blocked or "
                            "erroring 3 times in a row). Check manually meanwhile!",
                       urgent=True, admin_only=True)
            warned_blocked = True
        if fail_streak == 0 and warned_blocked:
            send_alert(cfg, "✅ Tracker is reading BookMyShow again.", admin_only=True)
            warned_blocked = False

        summary = api_summary(cfg, results)
        if BOT:
            links = "\n".join(f"{pretty_date(d)}: {booking_url(cfg, cfg['event_codes'][0], d)}"
                              for d in cfg["dates"])
            if cfg.get("seat_tiers", {}).get("enabled"):
                BOT.seats_text = seats_summary(cfg, results)
                BOT.classes_text = classes_summary(results)
            BOT.status_text = (f"📊 Status at {datetime.now():%d %b %I:%M %p}\n\n{summary}"
                               f"\n\n🎟 Book:\n{links}")
        if first_run:
            send_alert(cfg, "👀 Doomsday tracker is live (API mode).\n\n" + summary, admin_only=True)
            state["initialized"] = True
            first_run = False
        elif time.time() - last_heartbeat > cfg.get("heartbeat_hours", 6) * 3600:
            subs = f"\n👥 {len(BOT.subs)} subscribers" if BOT else ""
            send_alert(cfg, "💓 Still watching." + subs + "\n\n" + summary, admin_only=True)
            last_heartbeat = time.time()
        save_json(STATE_PATH, state)

        if args.once or args.dump:
            print("\n" + summary)
            if cfg.get("seat_tiers", {}).get("enabled"):
                print("\n🎟 Seat classes seen (dearest first):\n" + classes_summary(results))
                print("\n" + seats_summary(cfg, results))
            return
        wait = random.randint(cfg["poll_seconds_min"], cfg["poll_seconds_max"])
        log(f"Next check in {wait}s")
        time.sleep(wait)


# ------------------------------------------------------------------- main
def run(args):
    cfg = load_json(CONFIG_PATH, None)
    if cfg is None:
        sys.exit("config.json missing or invalid")
    cfg["venues"] = {k: [x.lower() for x in v] for k, v in cfg["venues"].items()}

    global BOT
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or cfg.get("telegram_bot_token")
    admin = os.environ.get("TELEGRAM_ADMIN_ID") or cfg.get("telegram_chat_id")
    if token:
        BOT = TelegramBot(token, admin)
    else:
        log("No TELEGRAM_BOT_TOKEN set — alerts will only print here.")

    if args.test_alert:
        send_alert(cfg, "🧪 Doomsday tracker test — alerts are working.", urgent=True)
        return
    if cfg.get("bot_only"):
        if not BOT:
            sys.exit("bot_only needs TELEGRAM_BOT_TOKEN")
        run_reminder_bot(cfg)
        return
    if BOT and not (args.once or args.dump):
        BOT.start()
    if cfg.get("source") == "api":
        run_api(cfg, args)
        return

    from playwright.sync_api import sync_playwright

    state = load_json(STATE_PATH, {})
    first_run = not state.get("initialized")
    fail_streak = 0
    warned_blocked = False
    last_heartbeat = time.time()
    rounds = 0

    with sync_playwright() as pw:
        launch = dict(
            user_data_dir=str(PROFILE_DIR),
            headless=cfg.get("headless", True) and not args.show,
            viewport={"width": 1366, "height": 900},
            locale="en-IN", timezone_id="Asia/Kolkata",
            args=["--disable-blink-features=AutomationControlled"],
        )
        if cfg.get("browser_channel"):
            launch["channel"] = cfg["browser_channel"]
        proxy = os.environ.get("PROXY_URL") or cfg.get("proxy_url")
        if proxy:  # e.g. http://user:pass@host:port  (Indian residential proxy)
            p = urllib.parse.urlparse(proxy)
            launch["proxy"] = {"server": f"{p.scheme}://{p.hostname}:{p.port}"}
            if p.username:
                launch["proxy"].update(username=urllib.parse.unquote(p.username),
                                       password=urllib.parse.unquote(p.password or ""))
            log(f"Using proxy {p.hostname}:{p.port}")
        ctx = pw.chromium.launch_persistent_context(**launch)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        log("Tracker started. Ctrl+C to stop.")
        while True:
            results = {}
            for code in cfg["event_codes"]:
                for date in cfg["dates"]:
                    res = check_page(page, cfg, code, date, dump=args.dump)
                    results[(code, date)] = res
                    log(f"{code} {pretty_date(date)} → {res['status']} "
                        f"{list(res['venues'].keys()) or ''} {res.get('detail', '')}")
                    if res["status"] == "ok":
                        opened = diff_and_alert(cfg, state, code, date, res, first_run)
                        if opened and cfg.get("auto_open_browser"):
                            for u in dict.fromkeys(opened):
                                webbrowser.open(u)
                    page.wait_for_timeout(random.randint(2000, 5000))

            rounds += 1
            if cfg.get("watch_new_movies", True) and rounds % cfg.get("movies_check_every", 3) == 1:
                check_new_movies(page, cfg, state, first_run)

            bad = [r for r in results.values() if r["status"] in ("blocked", "error")]
            fail_streak = fail_streak + 1 if len(bad) == len(results) else 0
            if fail_streak >= 3 and not warned_blocked:
                send_alert(cfg, "⚠️ Tracker can't read BookMyShow (blocked or erroring "
                                "3 times in a row). BMS is probably blocking this server's "
                                "IP — set PROXY_URL to an Indian residential proxy. "
                                "Check BMS manually meanwhile!",
                           urgent=True, admin_only=True)
                warned_blocked = True
            if fail_streak == 0 and warned_blocked:
                send_alert(cfg, "✅ Tracker is reading BookMyShow again.", admin_only=True)
                warned_blocked = False

            if BOT:
                links = "\n".join(f"{pretty_date(d)}: {booking_url(cfg, c, d)}"
                                  for (c, d), r in results.items() if r["status"] == "ok")
                BOT.status_text = (f"📊 Status at {datetime.now():%d %b %I:%M %p}\n\n"
                                   + summary_line(cfg, results)
                                   + (f"\n\n🎟 Book:\n{links}" if links else ""))

            if first_run:
                send_alert(cfg, "👀 Doomsday tracker is live.\n\n" + summary_line(cfg, results),
                           admin_only=True)
                state["initialized"] = True
                first_run = False
            elif time.time() - last_heartbeat > cfg.get("heartbeat_hours", 6) * 3600:
                subs = f"\n👥 {len(BOT.subs)} subscribers" if BOT else ""
                send_alert(cfg, "💓 Still watching." + subs + "\n\n" + summary_line(cfg, results),
                           admin_only=True)
                last_heartbeat = time.time()
            save_json(STATE_PATH, state)

            # long-running server: if every check keeps failing, restart the browser
            if fail_streak and fail_streak % 5 == 0:
                log("Restarting browser after repeated failures")
                try:
                    ctx.close()
                except Exception:
                    pass
                ctx = pw.chromium.launch_persistent_context(**launch)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()

            if args.once or args.dump:
                print("\n" + summary_line(cfg, results))
                break
            wait = random.randint(cfg["poll_seconds_min"], cfg["poll_seconds_max"])
            log(f"Next check in {wait}s")
            time.sleep(wait)
        ctx.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="single check then exit")
    ap.add_argument("--dump", action="store_true", help="save page text/screenshot")
    ap.add_argument("--show", action="store_true", help="show the browser window")
    ap.add_argument("--test-alert", action="store_true", help="send a test alert")
    try:
        run(ap.parse_args())
    except KeyboardInterrupt:
        log("Stopped.")
