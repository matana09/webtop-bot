# Webtop Telegram Bot

[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![python-telegram-bot](https://img.shields.io/badge/python--telegram--bot-22.7-26A5E4.svg)](https://python-telegram-bot.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-lightgrey.svg)](#requirements)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/matana09/webtop-bot/pulls)

A Telegram bot that pulls a student's data from **SmartSchool / Webtop**
school system and shows it in Telegram: schedule, homework, grades, discipline
events and school messages — plus a daily summary and a weekly schedule image.

The bot runs on your computer. Credentials and imported browser sessions are
local configuration, excluded from Git. WEBTOP receives authentication requests;
Telegram or your optional WhatsApp gateway receives the school content you
request. The optional signature canvas uses a public HTTPS tunnel.

## Preview

These project previews use synthetic example content. They contain no real
student, parent, school, account, location, or signature data.

| Main menu and schedule | Homework cards |
|---|---|
| ![Synthetic preview of the Telegram bot main menu](docs/images/main-menu.svg) | ![Synthetic homework card preview](docs/images/homework.svg) |

![Synthetic preview of the parent signature Mini App with an empty canvas](docs/images/signature.svg)

## Features

- 🗓️ **Schedule** — daily and weekly views, rendered as an image
- 📚 **Homework** — browse day by day, with image cards and original file downloads
- 📊 **Grades**, 📋 **discipline events**, 📬 **school messages and attachments**
- ✍️ **Parent signatures** — draw a signature in a Telegram Mini App, preview it,
  then confirm before it is sent to Webtop
- 🌴 **Vacations & holidays** — an optional private calendar in
  `vacation_calendar.py`
- 🎒 **Packing list** — optional per-subject supplies in `supplies.py`
- 🔔 **Notifications** — polls every 10 minutes for anything new
- 🕔 **Daily summary** at 17:00, **tomorrow's schedule** at 19:00

## Requirements

- Python 3.11 or newer
- A Telegram bot token
- A Webtop / SmartSchool parent or student account
- Optional for the signature canvas: the official `cloudflared` executable at
  `tools/cloudflared.exe` on Windows

## Setup

> מדריך התקנה מפורט בעברית: [INSTALL.he.md](INSTALL.he.md) —
> וגם כ-PDF להדפסה: [install-guide-he.pdf](install-guide-he.pdf)

**1. Install dependencies**

```bash
pip install -r requirements.txt
```

**2. Create your settings file**

Create a local `.env` file for your own account. Never send passwords, cookies,
or pairing codes in Telegram, WhatsApp, issues, or pull requests. Authentication
is sent to WEBTOP; requested messages and attachments are sent through the
selected chat service.

Make the file by copying the example:

```
copy .env.example .env
```

On macOS or Linux use `cp .env.example .env` instead.

**3. Put your details in that file**

Open `.env` in a text editor (Notepad is fine). You'll see a line for each
setting. Type your value straight after the `=` sign — no quotes, no spaces
around the `=`.

| Line in the file | What to type there | Where to get it |
|---|---|---|
| `TELEGRAM_TOKEN=` | Your bot's token | Message [@BotFather](https://t.me/BotFather) on Telegram, send `/newbot`, follow the prompts, copy the long code it gives you |
| `WEBTOP_USERNAME=` | **Your Webtop username** | Exactly what you type on the Webtop/SmartSchool website when you log in |
| `WEBTOP_PASSWORD=` | **Your Webtop password** | The same password you use on that website |
| `ALLOWED_CHAT_IDS=` | Leave empty for now | Filled in at step 5 |
| `WEBTOP_DATA=` | Leave empty | Only needed if login fails — see below |
| `WEBTOP_BASE_URL=` | Leave empty | Only for schools on a non-default server |
| `SIGNATURE_PUBLIC_URL=` | Leave empty | Uses a Cloudflare Quick Tunnel when `tools/cloudflared.exe` is installed; otherwise set your own HTTPS tunnel URL |
| `SIGNATURE_HOST=` | `127.0.0.1` | Keep this on loopback so the canvas server is not exposed directly |
| `SIGNATURE_PORT=` | `8765` | Local port for the signature canvas |

So a finished file looks something like this:

```
TELEGRAM_TOKEN=paste_the_token_from_BotFather_here
WEBTOP_USERNAME=your_webtop_username
WEBTOP_PASSWORD=your_webtop_password
WEBTOP_DATA=
WEBTOP_BASE_URL=
ALLOWED_CHAT_IDS=
SIGNATURE_PUBLIC_URL=
SIGNATURE_HOST=127.0.0.1
SIGNATURE_PORT=8765
```

Save and close the file.

> **Windows tip:** Notepad likes to save as `.env.txt`. In the Save dialog set
> *Save as type* to **All Files**, or the bot won't find your settings.

> **If login fails** with a message about credentials: your school may need an
> extra key. Open the Webtop site in your browser, press `F12` → **Network**
> tab → log in normally → click the `LoginByUserNameAndPassword` request →
> copy the `data` value from the request body into `WEBTOP_DATA=`.

**4. Start the bot for the first time**

```
python bot.py
```

Leave this window open. If your username and password are right, it prints
`Login OK` with the student's name.

**5. Lock the bot to your own chat**

With the bot running, open Telegram, find your bot, and send it `/myid`.
It replies with your chat ID — a number like `123456789`.

Put that number after `ALLOWED_CHAT_IDS=` in your `.env` file, save it, then
stop the bot (`Ctrl+C`) and start it again.

> **This step is not optional.** Until you set it, the bot refuses every command
> except `/myid`. That is deliberate — without it, anyone who found your bot
> could read the student's data.

**6. Run it for real**

```bash
python bot.py
```

On Windows you can install it as a background task that starts at login:

```powershell
.\setup_autostart.ps1
```

## Commands

| Command | What it does |
|---|---|
| `/start` | Main menu with today's schedule |
| `/summary` | Today's summary right now |
| `/testschedule` | Tomorrow's schedule right now |
| `/vacations` | Upcoming vacations, and whether today is one |
| `/myid` | Show your chat ID (for setup) |
| `/clear` | Delete the bot's messages from the chat |
| `/0` | Reconnect to Webtop |

## Private local configuration

The public versions of `schedule_overrides.py`, `supplies.py`, and
`vacation_calendar.py` contain empty examples. If you customize them, treat the
changes as private: they can identify a child, class, teachers, school, city, or
after-school program. Review `git diff` before every commit and never publish
those local values.

## Browser-cookie login (Windows)

Cookie import is optional. Sign in normally on the official WEBTOP website,
including any verification it requires. Run `python reconnect_webtop.py`, open
`http://127.0.0.1:8767/`, and paste only your own `webToken` cookie into the local
form. The receiver validates it with WEBTOP and stores it under `logs/` using
Windows account encryption. The bot must run under that same Windows account.
The cookie is never entered into a chat or checked into this repository.

For automatic transfer from Chrome, follow
[the session helper instructions](chrome-session-helper/README.md). Use the
helper shipped in this repository; its public identity is independent of any
private installation. A new cookie does not extend its server-side expiry.
The existing password login remains a fallback when no imported cookie exists.

## Optional WhatsApp adapter

`whatsapp_bot.py` connects to a separately installed OpenWA gateway. Copy
`.env.whatsapp.example` to `.env.whatsapp` and set the local gateway URL, API-key
file, session ID, bot number, allowed sender numbers, webhook secret, and family
group ID. The gateway must send signed `message.received` webhooks to
`http://127.0.0.1:8766/webhook` using the configured HMAC secret. Keep the gateway
on loopback and run `python whatsapp_bot.py`. The adapter starts the cookie
receiver too; do not also start `reconnect_webtop.py` on the same port.

Free-text requests are parsed locally without a model API. Automatic alerts go
to the configured family group. This repository contains no gateway account,
telephone numbers, real group IDs, or browser profile.

School reminders use `school_calendar.json`, which is ignored by Git. Copy
`school_calendar.example.json` and fill it in locally. Without a local file the
empty example is used, so no real school dates are assumed. Timetable overrides,
supplies, and vacations also ship empty. Keep your personal configuration local.
The older printable guide describes Telegram setup; use the instructions above
for cookie import and WhatsApp.

## Security

- **The bot never asks for your password in Telegram.** It is read once from
  `.env` on your own machine. If anything claiming to be this bot asks you to
  type a password into a chat, it is not this bot.
- `.env`, `.device_id`, `logs/`, runtime state, tunnel files, keys, and common
  credential files are gitignored. **Never force-add them.**
- Access is **fail-closed**: an empty `ALLOWED_CHAT_IDS` denies everyone rather than allowing everyone.
- Every update passes a single authorization gate before any handler runs, with per-chat rate limiting.
- A random device id is generated on first run and stored in `.device_id`. It is local to your install.
- The raw-data debug command is not included. Application diagnostics avoid
  deliberate username, chat-ID, and complete API-payload dumps. Treat all runtime
  logs and delivery databases as private and never publish them.
- The signature server binds only to loopback. Submissions require a short-lived,
  single-use launch token plus authenticated Telegram Mini App data, and the
  endpoint limits body size and request rate.

If you fork or share your copy, double-check with `git status` that none of those
files are staged.

## Offline checks

Run `python tools/run_offline_tests.py` to test with fake credentials, temporary
state, and external network access blocked. On Windows this includes a DPAPI
round trip using only a dummy value. Run `node chrome-session-helper/background.test.cjs`
for the browser helper. No test requires your own school cookie.

## Disclaimer

Not affiliated with or endorsed by SmartSchool. Use it with your own account, for
your own family's data, at your own risk.

## License

MIT — see [LICENSE](LICENSE).
