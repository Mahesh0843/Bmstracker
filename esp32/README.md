# BMS tracker on ESP32-S3 (N16R8)

Same job as the Azure bot: checks Prasads, Allu, AMB and AAA for Avengers: Doomsday
(17 and 18 Dec) every ~4 minutes and sends **one** Telegram message only when a **new show
timing** is added, with each theatre's own seat classes and prices. Commands: `/start`,
`/stop`, `/status`, `/seats` (admin: `/classes`, `/subs`).

**Verified:** the alert logic produces byte-identical messages to the Python bot
(`esp32/test`), and the sketch compiles for ESP32-S3 N16R8 in GitHub Actions.
**Not yet verified:** running on a real board. Watch the first hour.

## Step 1: Flash it (laptop + USB-C cable)

1. On GitHub open **Actions → latest `esp32-build` run → Artifacts**, download
   `bms-tracker-esp32s3-n16r8` and unzip it. Inside is `bms_tracker.ino.merged.bin`.
2. Plug the board into the laptop with a data-capable USB-C cable, using the port marked
   **UART** (or COM). Not every cable carries data; if no port appears, try another cable.
3. Flash with either:
   - **Browser (no install):** open <https://espressif.github.io/esp-launchpad/> in Chrome or
     Edge, click Connect, pick the board's port, choose the file at address `0x0`, click Program.
   - **Command line:** `pip install esptool` then
     `esptool.py --chip esp32s3 write_flash 0x0 bms_tracker.ino.merged.bin`
4. If it won't connect: hold **BOOT**, tap **RST**, release BOOT, then try again.
5. When it says done, unplug and replug (or press **RST**).

## Step 2: First-time setup (laptop or phone)

1. Power the board (laptop USB is fine for now). On your phone or laptop join the Wi-Fi
   **BMS-Tracker-Setup** and open any page (or go to 192.168.4.1).
2. Enter: your home Wi-Fi name and password, your **bot token** (use a second bot, see Notes),
   and your Telegram ID.
3. Save. The board restarts, joins your Wi-Fi and messages you "👀 tracker is live".
4. Open your bot in Telegram, send `/start`, then `/status` to check it answers.

After this it needs only power and Wi-Fi: unplug from the laptop and use any phone charger.

To change Wi-Fi/bot settings later: hold **BOOT** while powering on for 3 seconds.

## If something goes wrong

Open the serial log while the board runs: Arduino IDE → Tools → Serial Monitor (115200 baud),
or `python -m serial.tools.miniterm <port> 115200`. It prints each theatre check and any error.
Copy that output to me and I can fix it quickly.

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
