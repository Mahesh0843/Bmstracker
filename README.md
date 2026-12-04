# Doomsday BookMyShow Tracker: Telegram bot edition

This is a public Telegram bot. Anyone who sends **/start** to it gets an alert the moment **Avengers: Doomsday** bookings open, or new shows are added, at **Prasads, Allu Cinemas (Kokapet), AMB Cinemas or AAA Cinemas (Ameerpet)** on **17 and 18 Dec**. It runs 24/7 on a server inside Docker.

## Bot commands

| Command | Who | What |
|---|---|---|
| `/start` | anyone | Subscribe and see what's open right now |
| `/status` | anyone | Current shows at the 3 venues + booking links |
| `/stop` | anyone | Unsubscribe |
| `/subs` | admin | Subscriber count |

**What subscribers get:** one message (never repeated) whenever shows become bookable, with their seat classes and prices. Brand-new shows are headed **🆕 NEW SHOW**; shows that sold out and freed up seats again are headed **🔁 Seats back**. If both happen at once, they share one message with the new shows first.

**What only you (the admin) get:** the first snapshot, ⚠️ blocked/error warnings, 💓 a 6-hourly heartbeat with the subscriber count, and a note when someone new subscribes.

Users who block the bot are removed automatically. Subscribers and tracker state live in `./data`, so they survive restarts and redeploys.

---

## 1. Create the bot (2 min)

1. In Telegram, open **@BotFather** → `/newbot` → pick a name and username → copy the **token**.
2. Still in BotFather, send `/setcommands`, pick your bot, and paste:
   ```
   start - Get Doomsday ticket alerts
   status - What's open right now
   stop - Stop alerts
   ```
3. Message **@userinfobot** to get your own numeric user id. That's your admin id.

## 2. Get a server

You need Linux with **at least 2 GB RAM**, because Chromium is memory-hungry. Pick a server in **India** (Hyderabad or Mumbai region), since BMS is friendlier to Indian IPs.

| Option | Cost | Notes |
|---|---|---|
| Oracle Cloud Always Free, `ap-hyderabad-1` | ₹0 | ARM (Ampere A1) instance; the Docker image supports ARM. Free capacity is often "out of host capacity", so keep retrying or use Mumbai |
| DigitalOcean / AWS Lightsail / Hetzner, Mumbai or Bangalore | ~₹400–500/mo | Ready in a minute. Delete it after the 18th |
| Raspberry Pi / old PC at home | ₹0 | A home internet IP has the least chance of being blocked |

## 3. Deploy (5 min)

SSH into the server, then:

```bash
# install Docker (Ubuntu)
curl -fsSL https://get.docker.com | sh

# copy the doomsday-tracker folder up (scp, or git clone your own repo), then:
cd doomsday-tracker
cp .env.example .env
nano .env                 # paste TELEGRAM_BOT_TOKEN and TELEGRAM_ADMIN_ID

docker compose build
```

### Test BEFORE leaving it running: does BMS let this server in?

```bash
docker compose run --rm tracker python tracker.py --once
```

- You see venues and showtimes, or `date not open on BMS yet` → ✅ good. Go on to the next step.
- You see `blocked` or `error` → BMS is blocking this server's IP. Add an **Indian residential proxy** in `.env`:
  `PROXY_URL=http://user:pass@host:port`
  Providers like IPRoyal, Smartproxy or Bright Data sell pay-as-you-go plans, and a few hundred MB is enough. Then run the test again.
- To see exactly what the server sees: `docker compose run --rm tracker python tracker.py --dump`, then open `data/dumps/*.png`.

### Start it

```bash
docker compose up -d
docker compose logs -f     # watch it (Ctrl+C just stops watching)
```

You'll get "👀 Doomsday tracker is live" on Telegram. Now share **t.me/YourBotUsername** with friends and groups.

## Managing it

```bash
docker compose logs --tail 50     # recent activity
docker compose restart            # restart
docker compose down               # stop (keeps subscribers in ./data)
cat data/subscribers.json         # who's subscribed
```

After editing `config.json` (venues, dates, poll speed), run `docker compose up -d --build`.

---

## Config (`config.json`)

| Key | Default | |
|---|---|---|
| `event_codes` | `["ET00439706"]` | Add the Telugu/Hindi version's `ET00…` code from its BMS URL to track it too |
| `dates` | 17 and 18 Dec | `YYYYMMDD` |
| `venues` | Prasads / Allu / AMB | Matching ignores case and looks for the text anywhere in the BMS venue name |
| `poll_seconds_min/max` | 90 / 180 | Keep ≥ 60 to avoid getting blocked |
| `heartbeat_hours` | 6 | Admin heartbeat |

Secrets stay in `.env` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ADMIN_ID`, `PROXY_URL`). Never commit `.env`.

## Run without Docker (optional)

```bash
pip install -r requirements.txt && python -m playwright install --with-deps chromium
export TELEGRAM_BOT_TOKEN=... TELEGRAM_ADMIN_ID=...
python tracker.py
```

## Tests

Offline tests with a mock BookMyShow page and a mock Telegram API (no network needed):

```bash
python tests/test_tracker.py   # parser, date-redirect detection, change alerts
python tests/test_bot.py       # /start /stop /status, broadcast, blocked-user cleanup
```

## One-command deploy (fresh Ubuntu server)

```bash
curl -fsSL https://raw.githubusercontent.com/Mahesh0843/bmstracker/main/deploy/setup.sh | \
  TELEGRAM_BOT_TOKEN=123:abc TELEGRAM_ADMIN_ID=111 bash
```
Installs Docker, clones the repo, writes `.env`, tests BookMyShow access, then starts the bot.

## New-movie alerts

Every ~3 check rounds the tracker also scans BookMyShow's Hyderabad movie list. When a movie appears that wasn't there before, subscribers get a 🆕 alert with the booking link. The first scan only records a baseline. Turn off with `"watch_new_movies": false`; change frequency with `movies_check_every`.

## Seat classes in alerts

BookMyShow's public showtime data gives availability per **seat class** (e.g. RECLINER, GOLD), not per row. For English Doomsday shows, the 🚨 message for shows that become bookable lists their classes with seats, using the theatre's own names and prices:

```
🏆🏆 RECLINER ₹350 AVAILABLE 🏆🏆
🆕 NEW SHOW at AAA Cinemas: Ameerpet
🎬 Avengers: Doomsday — Thu 17 Dec
   • 07:30 PM — English · SCREEN 1 (almost full)
      🏆 RECLINER (₹350) — available
      💎 GOLD (₹295) — almost full
```

The icon shows how prized the class is (🏆 top, 💎 next, ✨ third), set per theatre in `config.json` under `seat_tiers.tiers`. A class freeing up on a show that is already bookable doesn't trigger a message; `/seats` shows the live picture any time, and `/classes` (admin) lists every class with its price.
