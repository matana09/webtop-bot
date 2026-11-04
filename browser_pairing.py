"""Pair the narrowly scoped Chrome helper with this PC's loopback receiver."""
import secrets
from pathlib import Path

from browser_session import _crypt

EXTENSION_ID = 'nbikapbelofbaobmdpbomjjhgdigmaed'
EXTENSION_ORIGIN = 'chrome-extension://' + EXTENSION_ID
PAIRING_FILE = Path(__file__).resolve().parent / 'logs' / 'browser-pairing.dpapi'


def read_pairing():
    try:
        return _crypt(PAIRING_FILE.read_bytes(), decrypt=True).decode('ascii')
    except (OSError, UnicodeError):
        return None


def pairing_code():
    current = read_pairing()
    if current:
        return current
    value = secrets.token_urlsafe(32)
    PAIRING_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = PAIRING_FILE.with_suffix('.tmp')
    temporary.write_bytes(_crypt(value.encode('ascii')))
    temporary.replace(PAIRING_FILE)
    return value


def authorized(origin, authorization):
    expected = read_pairing()
    return bool(origin == EXTENSION_ORIGIN and expected and
                secrets.compare_digest(authorization or '', 'Bearer ' + expected))
