#!/usr/bin/env bash
# Test a branch on the server WITHOUT touching the live bot.
# Builds it in a separate folder + image, runs ONE check with a throwaway
# data folder, then cleans up. Messages go to the admin only.
# Usage (as root, e.g. Azure Run command):
#   curl -fsSL https://raw.githubusercontent.com/Mahesh0843/bmstracker/BRANCH/deploy/test-branch.sh | bash -s BRANCH
set -euo pipefail
BRANCH="${1:?branch name}"
U=$(ls /home | head -1)
LIVE="/home/$U/bmstracker"
TEST="/tmp/bmstest-$BRANCH"
rm -rf "$TEST"
git clone -q --depth 1 -b "$BRANCH" https://github.com/Mahesh0843/bmstracker "$TEST"
docker build -q -t "bmstest:$BRANCH" "$TEST" >/dev/null
echo "=== one test check of branch $BRANCH (live bot untouched) ==="
docker run --rm --env-file "$LIVE/.env" -e DATA_DIR=/tmp/t \
  "bmstest:$BRANCH" python tracker.py --once 2>&1 | tail -40
docker rmi -f "bmstest:$BRANCH" >/dev/null
rm -rf "$TEST"
echo "=== done, test image and folder removed ==="
