#!/usr/bin/env bash
# Read-only seat probe. Reuses the live bot's image (already has Chromium)
# in a separate throwaway container: no bot token, no data folder, so the
# live bot is untouched. Usage (as root, e.g. Azure Run command):
#   curl -fsSL https://raw.githubusercontent.com/Mahesh0843/bmstracker/seats/deploy/probe-seats.sh | bash -s '<seat-layout-url>'
set -euo pipefail
URL="${1:-https://in.bookmyshow.com/movies/hyd/seat-layout/ET00439706/PRHN/259854/20261217}"
IMG=$(docker inspect -f '{{.Config.Image}}' doomsday-tracker)
D=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/Mahesh0843/bmstracker/seats/tools/probe_seats.py -o "$D/probe_seats.py"
docker run --rm --shm-size 1g -v "$D:/probe:ro" "$IMG" python /probe/probe_seats.py "$URL" 2>&1 | tail -60
rm -rf "$D"
