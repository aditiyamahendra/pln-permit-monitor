# PLN Permit Monitor

Automated PLN working-permit monitor with a Telegram bot interface, running locally on Linux (including low-RAM ARM SBCs) using either **Lightpanda** or **Chromium (Playwright)**.

## Features

- Scheduled checks between **07:00–21:59 WIB** (every 20, 30, or 60 minutes)
- Supports **Lightpanda** (low RAM, 1 browser context at a time) or **Chromium** (parallel account/tab checks)
- Telegram bot (`bot.py`) with interactive menus, instant cached PDF resends, and encrypted account management (`v1:` HMAC-SHA256 CTR)
- Auto-purges expired archived permits (non-pinned) when `tgl_selesai <= now`
- Shared `flock` lock (`/tmp/pln-permit-monitor.lock`) so scheduled runs and manual checks never collide

## Requirements

- Linux with `systemd --user` and `flock` (`util-linux`)
- Python 3 + dependencies from `requirements.txt` (`requests`, `playwright`, etc.)
- Browser engine:
  - **Lightpanda** binary (e.g. `~/.local/bin/lightpanda`) if choosing low-RAM mode
  - **Chromium** (`playwright install chromium`) if choosing parallel mode
- A Telegram bot token and target chat/group ID

## Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/aditiyamahendra/pln-permit-monitor.git
   cd pln-permit-monitor
   ```

2. **Install Python dependencies** (inside your `.venv` or system Python)
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   # Only needed if using Chromium:
   playwright install chromium
   ```

3. **Add accounts** (optional local file, never committed)
   Create `accounts.local.json` (`chmod 600`) or add accounts later via the Telegram bot's encrypted wizard.

4. **Run the interactive installer**
   ```bash
   ./install.sh
   ```
   The installer asks 5 questions:
   1. **Browser engine:** `1) Lightpanda` (forces `max_concurrent_accounts: 1`) or `2) Chromium` (lets you choose parallel accounts/tabs)
   2. **Parallel tabs/accounts:** shown only when Chromium is selected (default `2`)
   3. **Refresh interval:** `20`, `30`, or `60` minutes (default `60`, `07:00–21:59 WIB`)
   4. **Auto-start on boot (`Y/n`):**
      - `Y`: enables/starts the systemd user services and runs `loginctl enable-linger $USER` (on headless servers, run `sudo loginctl enable-linger $USER` once if prompted)
      - `n`: writes the unit files without enabling auto-start
   5. **Telegram credentials (`.env`):** if `.env` doesn't exist, prompts for `TELEGRAM_TOKEN` (hidden input) and `TELEGRAM_CHAT_ID` (optional—can be added later via `/chatid`), then writes `.env` with `chmod 600`. If `.env` already exists, defaults to keeping it (`[Y/n]`).

Re-run `./install.sh` anytime to switch between Lightpanda and Chromium, change concurrency, or adjust the refresh interval. Existing `.env`, `accounts.local.json`, `state.json`, and encrypted accounts are never overwritten.

## User Guide (Telegram Bot)

| Command | Description |
| --- | --- |
| `/start` / `/help` | Show main menu and available commands |
| `/status` | Show tracked permits and current status |
| `/users` | List monitored accounts (plus encrypted Add/Remove User wizard) |
| `/check` | Trigger an immediate live scan |
| `/watch` | Manage watch URLs |
| `/find` | Search tracked permits |
| `/pdf` | Fetch or resend a cached permit PDF (with `refresh` option) |
| `/cancel` | Cancel the current interactive prompt/wizard |
| `/chatid` | Display the current Telegram chat ID |

## Managing Services & Logs

Check status and timer schedule:
```bash
systemctl --user status pln-permit-bot.service pln-permit-monitor.timer
systemctl --user list-timers pln-permit-monitor.timer
```

Follow live logs:
```bash
journalctl --user -u pln-permit-bot.service -u pln-permit-monitor.service -f
```

Start manually (if auto-start was disabled during install):
```bash
# Include lightpanda.service when using Lightpanda:
systemctl --user start lightpanda.service pln-permit-monitor.timer pln-permit-bot.service
```

## Configuration (`config.json`)

- `browser_engine`: `"lightpanda"` or `"chromium"`
- `max_concurrent_accounts`: `1` for Lightpanda, or `>= 1` for Chromium
- `lookback_days`: how many days back to scan
- `max_scan_pages`: maximum pagination depth per account
- `encrypted_accounts`: encrypted account store managed by the bot

## Security Notes

- Never commit `.env`, `accounts.local.json`, or `.sessions/` (all ignored in `.gitignore`).
- Keep credential files readable only by your user (`chmod 600 .env accounts.local.json`).
