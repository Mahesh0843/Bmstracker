#!/usr/bin/env python3
"""
Doomsday BookMyShow tracker
---------------------------
Watches BookMyShow Hyderabad for Avengers: Doomsday shows at Prasads,
Allu Cinemas and AMB Cinemas on Dec 17 & 18, and pings you on Telegram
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
            "Prasads · Allu Cinemas · AMB Cinemas · 17 & 18 Dec\n\n"
            "I'll message you the moment bookings open or new shows are added.\n\n"
            "/status — what's open right now\n"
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
                         f"— but not yet at Prasads/Allu/AMB. Watching…\n{url}", False))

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
    return ("🔔 Avengers: Doomsday — Hyderabad (Prasads / Allu / AMB, 17 & 18 Dec)\n\n"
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
