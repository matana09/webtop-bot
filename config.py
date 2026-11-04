import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
WEBTOP_USERNAME = os.getenv("WEBTOP_USERNAME", "")
WEBTOP_PASSWORD = os.getenv("WEBTOP_PASSWORD", "")
WEBTOP_DATA = os.getenv("WEBTOP_DATA", "")
WEBTOP_BASE_URL = os.getenv("WEBTOP_BASE_URL", "")
SIGNATURE_PUBLIC_URL = os.getenv("SIGNATURE_PUBLIC_URL", "").strip()
SIGNATURE_HOST = os.getenv("SIGNATURE_HOST", "127.0.0.1")
SIGNATURE_PORT = int(os.getenv("SIGNATURE_PORT", "8765"))

_raw_ids = [item.strip() for item in os.getenv("ALLOWED_CHAT_IDS", "").split(",") if item.strip()]
if any(not item.isdigit() for item in _raw_ids):
    raise ValueError("ALLOWED_CHAT_IDS must contain only comma-separated numbers")
ALLOWED_CHAT_IDS: list[int] = [int(item) for item in _raw_ids]

if not TELEGRAM_TOKEN:
    raise ValueError("TELEGRAM_TOKEN is not set in .env")
if not WEBTOP_USERNAME or not WEBTOP_PASSWORD:
    raise ValueError("WEBTOP_USERNAME and WEBTOP_PASSWORD must be set in .env")
if SIGNATURE_HOST not in {"127.0.0.1", "localhost"}:
    raise ValueError("SIGNATURE_HOST must stay on loopback (127.0.0.1 or localhost)")
if not 1 <= SIGNATURE_PORT <= 65535:
    raise ValueError("SIGNATURE_PORT must be between 1 and 65535")
if SIGNATURE_PUBLIC_URL and not SIGNATURE_PUBLIC_URL.startswith("https://"):
    raise ValueError("SIGNATURE_PUBLIC_URL must use HTTPS")
