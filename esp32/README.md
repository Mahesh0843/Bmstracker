# BMS tracker on ESP32-S3 (N16R8)

Same job as the Azure bot: checks Prasads, Allu, AMB and AAA for Avengers: Doomsday
(17 and 18 Dec) every ~4 minutes and sends **one** Telegram message only when a **new show
timing** is added, with each theatre's own seat classes and prices. Commands: `/start`,
`/stop`, `/status`, `/seats` (admin: `/classes`, `/subs`).

**Verified:** the alert logic produces byte-identical messages to the Python bot
(`esp32/test`), and the sketch compiles for ESP32-S3 N16R8 in GitHub Actions.
**Not yet verified:** running on a real board. Watch the first hour.

## Flash it (needs a computer once, over USB)

Easiest: download `bms_tracker.ino.merged.bin` from the latest *esp32-build* run on GitHub
(Actions → latest run → Artifacts), then either:

- **Browser:** open <https://espressif.github.io/esp-launchpad/> in desktop Chrome/Edge,
  connect the board, choose the file, address `0x0`, Program.
- **Command line:** `pip install esptool` then
  `esptool.py --chip esp32s3 write_flash 0x0 bms_tracker.ino.merged.bin`

Plug into the **UART** USB-C port. If it won't connect, hold **BOOT**, tap **RST**, release BOOT.

## First-time setup (from your phone)

1. Power the board. Join the Wi-Fi **BMS-Tracker-Setup** and open any page.
2. Enter: your home Wi-Fi name and password, your bot token, your Telegram ID.
3. Save. It restarts, joins your Wi-Fi and messages you "tracker is live".

To change Wi-Fi/bot settings later: hold **BOOT** while powering on for 3 seconds.

## Arduino IDE (if you edit the code)

Board `ESP32S3 Dev Module`, PSRAM `OPI PSRAM`, Flash Size `16MB`, Partition Scheme
`8M with spiffs (3MB APP/1.5MB SPIFFS)`, USB CDC On Boot `Enabled`. Library: ArduinoJson 7.

## Notes

- Theatres, dates and seat-class keywords are in `bms_tracker/config.h`.
- TLS certificate checks are off by default (`TLS_INSECURE 1`) so it works everywhere. The
  `0` setting also compiles, but is untested on hardware.
- Subscribers and seen shows are saved on flash, so a power cut doesn't resend old alerts.
- Don't run this and the Azure bot with the **same** bot token at the same time: Telegram
  only lets one of them receive commands. Stop the Azure bot first, or use a second bot token.
