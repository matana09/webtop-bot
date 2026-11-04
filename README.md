# WEBTOP School Bot

[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Cookie import](https://img.shields.io/badge/cookie_import-Windows-blue.svg)](#browser-cookie-login-windows)

A self-hosted bot for **SmartSchool / WEBTOP**, with a Telegram interface and an
optional WhatsApp adapter. View schedules, homework, grades, school messages,
and reminders from your own account.

The public repository ships with **empty school configuration and synthetic
previews**. It contains no real student, parent, teacher, school, account,
telephone number, browser cookie, or private timetable.

## Preview

All content below is synthetic. The signature canvas is empty.

| Telegram menu and schedule | Homework cards |
|---|---|
| ![Synthetic Telegram menu and schedule](docs/images/main-menu.svg) | ![Synthetic homework card](docs/images/homework.svg) |

![Signature Mini App preview with an empty canvas](docs/images/signature.svg)

## Features

| Feature | What it does |
|---|---|
| Schedule | Daily views and a weekly timetable image |
| Homework | Browse by date, search recent homework by topic, and download original attachments |
| School updates | View grades, discipline events, messages, and their attachments |
| Browser-cookie login | Import an existing WEBTOP session locally on Windows; optionally sync it from Chrome |
| Telegram signatures | Draw a signature, review its preview, and confirm before submitting it to WEBTOP |
| Packing lists | Compare today's and tomorrow's supplies using your own local configuration |
| Calendars | Configure vacations, exams, assignments, and advance reminders |
| Automatic updates | Notifications, daily summaries, evening schedules, and WhatsApp connection-status alerts |
| WhatsApp requests | Parse Hebrew requests locally, without a model API |

## Requirements

- Python 3.11 or newer and access to your own WEBTOP account.
- A Telegram bot token from [@BotFather](https://t.me/BotFather).
- **Windows for encrypted cookie import** and the bundled background-task scripts.
  Password-based Telegram use does not require Windows account encryption.
- Optional: Chrome for automatic cookie transfer.
- Optional: a separately installed OpenWA gateway for WhatsApp.
- Optional: your own HTTPS tunnel, or the official `cloudflared` executable at
  `tools/cloudflared.exe`, for the Telegram signature canvas.

## Quick start

Run these commands from a terminal:

```sh
git clone https://github.com/matana09/webtop-bot.git
cd webtop-bot
python -m pip install -r requirements.txt
```

Copy the example settings on Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

On Linux or macOS, use `cp .env.example .env` instead. Edit `.env` locally:

| Setting | Value |
|---|---|
| `TELEGRAM_TOKEN` | Your bot token |
| `WEBTOP_USERNAME` | Your own WEBTOP username |
| `WEBTOP_PASSWORD` | Your own WEBTOP password |
| `ALLOWED_CHAT_IDS` | Your Telegram chat IDs, separated by commas; discover yours with `/myid` |
| `WEBTOP_DATA` | Leave blank unless your institution requires a different login value |
| `WEBTOP_BASE_URL` | Leave blank for the default WEBTOP server |
| `TELEGRAM_NOTIFICATIONS_ENABLED` | Set `false` to disable automatic Telegram notifications |

The current configuration requires a Telegram token, username, and password
even when a browser cookie will be used. To import a cookie before the first
bot startup, follow the next section. Without a saved cookie, the bot attempts
password login.

Start Telegram:

```sh
python bot.py
```

Send `/myid` to your bot, add the returned chat ID to `ALLOWED_CHAT_IDS`, then
restart the process to load the changed settings. An empty allowlist blocks
school-data commands; `/myid` remains available for setup.

On Windows, ensure Notepad saves the file as `.env`, not `.env.txt`.

## Browser-cookie login (Windows)

Sign in normally on the official WEBTOP website, completing any CAPTCHA or
verification it requests. The bot can reuse that existing session.

### Manual import

1. From the project directory, run `python reconnect_webtop.py`.
2. Open `http://127.0.0.1:8767/` on the same computer.
3. In your signed-in WEBTOP tab, open Developer Tools, then
   **Application → Storage → Cookies**. Find `webToken` and copy its value.
4. Paste it into the local reconnect form and select **Validate and reconnect**.
5. Start or continue using the bot under the same Windows account.

The receiver validates the cookie with WEBTOP and saves an encrypted copy at
`logs/webtop-session.dpapi`. Windows account encryption protects the saved file;
it does not extend the session's server-side lifetime.

### Automatic transfer from Chrome

Load the bundled [WEBTOP Session Helper](chrome-session-helper/README.md) as an
unpacked extension and pair it with the local reconnect page. After normal
website sign-in, it transfers the named cookie to the fixed loopback receiver.
It stores a pairing code and cookie hash locally, not the cookie itself, and
rejects redirects during transfer.

The helper does not sign in, bypass CAPTCHA, or renew an expired session by
itself. **Password login remains a fallback when no saved cookie is available;
there is currently no cookie-only mode.**

The WhatsApp adapter starts the reconnect receiver automatically. Run only one
receiver on port `8767`; do not also start `reconnect_webtop.py` in that case.

## Telegram

| Command | Action |
|---|---|
| `/start` or `/1` | Open the main menu |
| `/summary` | Request today's summary |
| `/testschedule` | Request tomorrow's schedule and packing information |
| `/myid` | Show your Telegram chat and user IDs |
| `/menu on`, `/menu off`, `/menu hide` | Control the menu keyboard |
| `/clear` | Clear reachable bot messages and return to the start screen |
| `/0` | Reset the WEBTOP connection |

Use the menu buttons for grades, discipline, messages, homework, and vacations.
The raw-dashboard `/debug` command is not included in the public version.

### Signatures

Eligible parent messages offer a signature button. Draw in the Mini App,
review the preview in Telegram, and confirm before it is submitted to WEBTOP.

Keep `SIGNATURE_HOST=127.0.0.1` and `SIGNATURE_PORT=8765`. Set
`SIGNATURE_PUBLIC_URL` to your HTTPS tunnel URL. If it is blank and
`tools/cloudflared.exe` is installed, the bot starts a Cloudflare Quick Tunnel.
Without either option, the canvas cannot be opened remotely.

### Automatic schedules

The daily summary is scheduled for 17:00 and the evening schedule for 19:00.
Telegram currently uses a **fixed UTC+03:00 offset**. WhatsApp uses
**Asia/Jerusalem**, including daylight-saving changes. Their local delivery
times can therefore differ during winter. The computer and relevant process
must be running; WhatsApp supports same-day catch-up for missed daily jobs.

For Windows background startup, see `setup_autostart.ps1`. Cookie-enabled
processes must run under the Windows account that imported the session.

## WhatsApp (optional)

The adapter connects to a **separate OpenWA installation**. This repository does
not include a gateway account or linked WhatsApp session.

1. Keep the gateway on loopback, normally `http://127.0.0.1:2785`.
2. Copy `.env.whatsapp.example` to `.env.whatsapp` and fill in your own values.
3. Configure the gateway to send signed `message.received` webhooks to
   `http://127.0.0.1:8766/webhook`.
4. Run `python whatsapp_bot.py` from the project directory.

The adapter also reads the shared `.env` settings described above.

| WhatsApp setting | Purpose |
|---|---|
| `OPENWA_URL` | Local gateway URL |
| `OPENWA_API_KEY_FILE` | Path to the gateway's local API-key file |
| `OPENWA_SESSION_ID` | Your gateway session ID |
| `WHATSAPP_BOT_NUMBER` | Expected linked account number, in international digits |
| `WHATSAPP_ALLOWED_NUMBERS` | Allowed senders, separated by commas, in international digits |
| `WHATSAPP_NOTIFICATION_GROUP` | Required family group ID for automatic alerts and reminders |
| `WHATSAPP_WEBHOOK_SECRET` | HMAC secret shared with the gateway |
| `WHATSAPP_PORT` | Adapter port; defaults to `8766` |

Only configured senders can request school data. Group commands require both
the configured group and an allowed sender. Automatic alerts are routed to the
configured family group. Parent signatures remain a Telegram feature.

Example Hebrew requests, using no real school information:

```text
מה יש מחר?
שיעורי בית להיום
היו שיעורי בית בכפל וחילוק?
לוח חופשות
החיבור עובד?
```

## School configuration

| File | Purpose |
|---|---|
| `schedule_overrides.py` | Optional manual timetable; ships empty |
| `supplies.py` | Optional subject and weekday supplies; ships empty |
| `vacation_calendar.py` | Optional vacations and short days; ships empty |
| `school_calendar.example.json` | Empty template for exams, assignments, and reminders |

Copy `school_calendar.example.json` to `school_calendar.json` before adding
school dates. The real JSON file is ignored by Git. Without it, the adapter
uses the empty example. Exam and assignment reminders are configured for
one week and one day beforehand, at 17:00 Asia/Jerusalem.

The Python configuration files are tracked source files. If you add your own
class, teacher, school, or timetable details to them, **do not commit those
changes**. Review `git diff` and the staged files before sharing any copy.

## Privacy and data flow

- **WEBTOP** receives authentication and school-data requests. Cookie validation
  contacts WEBTOP; it is not an offline-only operation.
- **Telegram and WhatsApp** receive the school content you request or configure
  for automatic delivery. The bot is not a local-only viewer.
- **The signature tunnel provider** carries canvas submissions, including
  strokes and Telegram Mini App authentication data. Telegram receives the
  signature preview; WEBTOP receives the confirmed signature.
- **Your computer** stores credentials, encrypted imported sessions, pairing
  state, and runtime logs/databases. Treat all of these as private.
- **GitHub** receives source code and synthetic examples, not your runtime data.
  Ignore rules cover credentials, cookie exports, sessions, logs, databases,
  private attachments, and common backups. Never force-add these files.

Never paste passwords, cookies, or pairing codes into chats, issues, or pull
requests. Ignore rules do not protect tracked source files you personalize,
and they do not prevent manual uploads or copying the entire folder.

## Checks and troubleshooting

Run the Python regression suite with fake credentials, temporary state, and
external networking blocked:

```sh
python -B tools/run_offline_tests.py
```

On Windows this includes a DPAPI round trip with a dummy value. The encryption
check requires a usable Windows account profile. Check the Chrome helper with:

```sh
node chrome-session-helper/background.test.cjs
```

| Symptom | Check |
|---|---|
| Bot denies your commands | Set `ALLOWED_CHAT_IDS`, then restart the bot |
| WEBTOP needs verification | Sign in normally in the browser, then import or sync its new cookie |
| Imported cookie cannot be opened | Run under the same Windows account that imported it |
| Reconnect port is already in use | Keep one receiver; the WhatsApp adapter already starts it |
| Calendars or packing lists are empty | Add your own private configuration; no real school data ships here |
| Signature canvas is unavailable | Configure an HTTPS tunnel or install `cloudflared` separately |

[Hebrew installation guide](INSTALL.he.md) · [Printable guide](install-guide-he.pdf)

The older guides cover Telegram setup. This README and the session helper guide
are the current references for cookie import and WhatsApp.

## License

[MIT](LICENSE). Not affiliated with or endorsed by SmartSchool / WEBTOP.
Use only accounts and school data you are authorized to access.
