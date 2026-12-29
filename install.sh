#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
CONFIG_FILE="$APP_DIR/config.json"

# Pick existing venv if present, else fall back to python3
if [[ -x "$APP_DIR/.venv/bin/python" ]]; then
  PY_BIN="$APP_DIR/.venv/bin/python"
elif [[ -x "/mnt/data/apps/gemini-pc-agent/.venv/bin/python" ]]; then
  PY_BIN="/mnt/data/apps/gemini-pc-agent/.venv/bin/python"
else
  PY_BIN="$(command -v python3)"
fi

echo "=== PLN Permit Monitor Installer (v0.1.0) ==="
echo "App dir: $APP_DIR"
echo "Python : $PY_BIN"
echo

# 1. Browser engine
read -rp "Browser engine: [1] Lightpanda (low RAM, 1 tab)  [2] Chromium (parallel tabs) [1]: " ENG_CHOICE
ENG_CHOICE="${ENG_CHOICE:-1}"
if [[ "$ENG_CHOICE" == "2" ]]; then
  ENGINE="chromium"
  # 2. Concurrency (Chromium only)
  while true; do
    read -rp "Max parallel accounts/tabs for Chromium [2]: " CONC
    CONC="${CONC:-2}"
    if [[ "$CONC" =~ ^[1-9][0-9]*$ ]]; then
      break
    fi
    echo "Please enter a positive integer (1, 2, 3, ...)."
  done
else
  ENGINE="lightpanda"
  CONC=1
  echo "Lightpanda selected -> max_concurrent_accounts forced to 1."
fi

# 3. Refresh interval
while true; do
  read -rp "Refresh interval in minutes (20 / 30 / 60) [60]: " INTERVAL
  INTERVAL="${INTERVAL:-60}"
  if [[ "$INTERVAL" == "20" || "$INTERVAL" == "30" || "$INTERVAL" == "60" ]]; then
    break
  fi
  echo "Please enter 20, 30, or 60."
done

case "$INTERVAL" in
  20) ON_CAL="*-*-* 07..21:00,20,40:00 Asia/Jakarta" ;;
  30) ON_CAL="*-*-* 07..21:00,30:00 Asia/Jakarta" ;;
  60) ON_CAL="*-*-* 07..21:00:00 Asia/Jakarta" ;;
esac

# 4. Auto-start after reboot
read -rp "Auto-start on boot? [Y/n]: " AUTOSTART
AUTOSTART="${AUTOSTART:-Y}"

# 5. Telegram credentials (.env)
WRITE_ENV="Y"
if [[ -f "$APP_DIR/.env" ]]; then
  read -rp "Existing .env found. Keep it? [Y/n]: " KEEP_ENV
  KEEP_ENV="${KEEP_ENV:-Y}"
  [[ "$KEEP_ENV" =~ ^[Nn]$ ]] && WRITE_ENV="Y" || WRITE_ENV="N"
fi

if [[ "$WRITE_ENV" == "Y" ]]; then
  while true; do
    read -rsp "Telegram Bot Token (hidden): " TG_TOKEN
    echo
    if [[ -n "$TG_TOKEN" ]]; then
      break
    fi
    echo "Token cannot be empty."
  done
  read -rp "Telegram Chat ID (optional, leave blank to grab later with /chatid): " TG_CHAT_ID
  (
    umask 077
    printf "TELEGRAM_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\n" "$TG_TOKEN" "$TG_CHAT_ID" > "$APP_DIR/.env"
  )
  chmod 600 "$APP_DIR/.env"
  echo "Saved $APP_DIR/.env (mode 600)."
  [[ -n "$TG_CHAT_ID" ]] || echo "NOTE: Add TELEGRAM_CHAT_ID to .env and restart pln-permit-bot.service once you get it via /chatid."
fi

# Update config.json safely (preserve encrypted_accounts, accounts_meta, etc.)
python3 - "$CONFIG_FILE" "$ENGINE" "$CONC" <<'PY'
import json, pathlib, sys
cp = pathlib.Path(sys.argv[1])
cfg = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {}
cfg["browser_engine"] = sys.argv[2]
cfg["max_concurrent_accounts"] = int(sys.argv[3])
cp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY

mkdir -p "$UNIT_DIR"

if [[ "$ENGINE" == "lightpanda" ]]; then
  LP_BIN="$(command -v lightpanda || echo "$HOME/.local/bin/lightpanda")"
  CDP_ENV="Environment=CDP_URL=ws://127.0.0.1:9222"
  LP_DEPS="After=network-online.target lightpanda.service
Wants=lightpanda.service"
  cat <<UNIT > "$UNIT_DIR/lightpanda.service"
[Unit]
Description=Lightpanda Headless Browser (CDP)
After=network-online.target

[Service]
Type=simple
Environment=LIGHTPANDA_DISABLE_TELEMETRY=true
ExecStart=$LP_BIN serve --host 127.0.0.1 --port 9222
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
UNIT
  if [[ ! -x "$LP_BIN" ]]; then
    echo "NOTE: Lightpanda binary not found at $LP_BIN. Install it before starting."
  fi
else
  CDP_ENV="Environment=BROWSER_ENGINE=chromium"
  LP_DEPS="After=network-online.target"
fi

cat <<UNIT > "$UNIT_DIR/pln-permit-monitor.service"
[Unit]
Description=PLN Working Permit Monitor ($ENGINE)
$LP_DEPS

[Service]
Type=oneshot
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
$CDP_ENV
ExecStart=/usr/bin/flock -n /tmp/pln-permit-monitor.lock $PY_BIN $APP_DIR/monitor.py
TimeoutStartSec=300
UNIT

cat <<UNIT > "$UNIT_DIR/pln-permit-monitor.timer"
[Unit]
Description=Run PLN Working Permit Monitor every ${INTERVAL}m (07:00-21:59 WIB)

[Timer]
OnCalendar=$ON_CAL
Persistent=false

[Install]
WantedBy=timers.target
UNIT

cat <<UNIT > "$UNIT_DIR/pln-permit-bot.service"
[Unit]
Description=PLN Working Permit Telegram Bot (long-polling)
$LP_DEPS

[Service]
Type=simple
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
$CDP_ENV
ExecStart=/usr/bin/python3 $APP_DIR/bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload

UNITS=(pln-permit-monitor.timer pln-permit-bot.service)
[[ "$ENGINE" == "lightpanda" ]] && UNITS=(lightpanda.service "${UNITS[@]}")

if [[ "$AUTOSTART" =~ ^[Yy]$ ]]; then
  if ! loginctl enable-linger "$USER" 2>/dev/null; then
    echo "NOTE: Run this once so user services start after reboot:"
    echo "  sudo loginctl enable-linger $USER"
  fi
  systemctl --user enable --now "${UNITS[@]}"
  echo "Enabled and started: ${UNITS[*]}"
else
  systemctl --user disable "${UNITS[@]}" 2>/dev/null || true
  echo "Unit files written (auto-start disabled)."
  echo "Start manually anytime with:"
  echo "  systemctl --user start ${UNITS[*]}"
fi

[[ -f "$APP_DIR/accounts.local.json" ]] || echo "REMINDER: create $APP_DIR/accounts.local.json if using local accounts"

echo
echo "Done: engine=$ENGINE, max_concurrent_accounts=$CONC, interval=${INTERVAL}m, autostart=$AUTOSTART"
