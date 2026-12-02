#!/usr/bin/env bash
# One-shot setup for a fresh Ubuntu server (Oracle Cloud, AWS, etc.)
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/Mahesh0843/bmstracker/main/deploy/setup.sh | \
#     TELEGRAM_BOT_TOKEN=123:abc TELEGRAM_ADMIN_ID=111 bash
set -euo pipefail

: "${TELEGRAM_BOT_TOKEN:?set TELEGRAM_BOT_TOKEN}"
: "${TELEGRAM_ADMIN_ID:?set TELEGRAM_ADMIN_ID}"
REPO="${REPO:-https://github.com/Mahesh0843/bmstracker.git}"
DIR="${DIR:-$HOME/bmstracker}"

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi
command -v git >/dev/null || sudo apt-get install -y git

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only || echo "git pull failed; continuing with the existing checkout"
else
  git clone "$REPO" "$DIR"
fi
cd "$DIR"

cat > .env <<ENV
TELEGRAM_BOT_TOKEN=$TELEGRAM_BOT_TOKEN
TELEGRAM_ADMIN_ID=$TELEGRAM_ADMIN_ID
PROXY_URL=${PROXY_URL:-}
ENV
chmod 600 .env

sudo docker compose build
echo "== Checking whether BookMyShow lets this server in =="
sudo docker compose run --rm tracker python tracker.py --once || true
echo
echo "If the lines above show 'blocked' or 'error', set PROXY_URL and re-run this script."
echo "Otherwise starting the tracker now..."
sudo docker compose up -d
sudo docker compose logs --tail 20
