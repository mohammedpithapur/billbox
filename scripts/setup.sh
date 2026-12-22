#!/usr/bin/env bash
# One-command BillBox setup for Linux / WSL2 with OpenClaw already installed.
#   TELEGRAM_BOT_TOKEN=... TELEGRAM_USER_ID=... bash scripts/setup.sh
set -euo pipefail
cd "$(dirname "$0")/.."
REPO=$(pwd)
say() { printf '\n== %s\n' "$*"; }

say "Checking tools"
for bin in python3 docker openclaw; do
  command -v "$bin" >/dev/null || { echo "missing: $bin"; exit 1; }
done
command -v pdftotext >/dev/null || echo "tip: sudo apt install poppler-utils (or: pip install pypdf)"

say "Installing the billbox command"
python3 -m venv "$HOME/.billbox-venv"
"$HOME/.billbox-venv/bin/pip" install -q -e "$REPO"
mkdir -p "$HOME/.local/bin"
ln -sf "$HOME/.billbox-venv/bin/billbox" "$HOME/.local/bin/billbox"
ln -sf "$HOME/.billbox-venv/bin/billbox-admin" "$HOME/.local/bin/billbox-admin"
BILLBOX_BIN="$HOME/.billbox-venv/bin/billbox"

say "Building the reader's sandbox image (no network at run time)"
docker build -q -t billbox-reader:latest openclaw/sandbox

say "Setting up the planner workspace and skill"
WS="$HOME/.openclaw/workspace-billbox"
mkdir -p "$WS"
cp -r openclaw/planner/. "$WS/"

say "Adding the billbox agent to OpenClaw"
: "${TELEGRAM_BOT_TOKEN:?set TELEGRAM_BOT_TOKEN (from @BotFather)}"
: "${TELEGRAM_USER_ID:?set TELEGRAM_USER_ID (your numeric Telegram id)}"
PATCH=$(mktemp --suffix .json5)
python3 - "$PATCH" <<'PY'
import os, sys
t = open("openclaw/openclaw.example.json5").read()
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_USER_ID"):
    t = t.replace("${%s}" % k, os.environ[k])
open(sys.argv[1], "w").write(t)
PY
openclaw config patch --file "$PATCH"
rm -f "$PATCH"
openclaw approvals allowlist add --agent billbox "$BILLBOX_BIN"

say "Scheduling the inbox check, the 9 AM due check and the monthly summary"
bash ./openclaw/automations.sh || echo "automations: add them later with: bash openclaw/automations.sh"

say "Red-team self-test"
"$BILLBOX_BIN" redteam

cat <<MSG

Done. Next:
  billbox-admin accounts add torrent_power <your account number>   # confirm your real accounts
  billbox drop ~/Downloads/bill.pdf && billbox scan --reader openclaw
  Then message your bot: "anything due this week?"
MSG
