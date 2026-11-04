"""Share rejected-password-login backoff across bots and process restarts."""
import os
import sqlite3
import uuid
from pathlib import Path
from webtop import WebtopLoginError


class LoginRetryPending(WebtopLoginError):
    """Waiting for a retry or another bot; no new school rejection occurred."""

RETRY_DELAYS = (3600, 7200, 14400, 21600)
RETRY_FILE = Path(os.getenv('WEBTOP_LOGIN_RETRY_FILE') or
                  Path(__file__).resolve().parent / 'logs' / 'webtop-login-retries.sqlite')


class LoginBackoff:
    def __init__(self, path=None):
        self.path = Path(path or RETRY_FILE)
        self.owner = uuid.uuid4().hex

    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)
        db.execute('''CREATE TABLE IF NOT EXISTS login_retry (
            id INTEGER PRIMARY KEY CHECK(id=1), failures INTEGER NOT NULL,
            retry_at REAL NOT NULL, lease_until REAL NOT NULL, owner TEXT NOT NULL)''')
        db.execute("INSERT OR IGNORE INTO login_retry VALUES (1,0,0,0,'')")
        db.commit()
        return db

    def claim(self, now):
        db = self.connect()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                retry_at, lease = db.execute('SELECT retry_at,lease_until FROM login_retry WHERE id=1').fetchone()
                if max(retry_at, lease) > now:
                    return False, max(retry_at, lease)
                # Only one bot may attempt password sign-in at a time. A killed
                # process cannot retain the lease indefinitely.
                db.execute('UPDATE login_retry SET lease_until=?,owner=? WHERE id=1', (now + 180, self.owner))
                return True, 0
        finally:
            db.close()

    def failed(self, now):
        db = self.connect()
        try:
            with db:
                db.execute('BEGIN IMMEDIATE')
                failures, owner = db.execute('SELECT failures,owner FROM login_retry WHERE id=1').fetchone()
                if owner != self.owner:
                    return 0  # A newer successful cookie already cleared this attempt.
                failures = min(failures + 1, len(RETRY_DELAYS))
                retry_at = now + RETRY_DELAYS[failures - 1]
                db.execute("UPDATE login_retry SET failures=?,retry_at=?,lease_until=0,owner='' WHERE id=1",
                           (failures, retry_at))
                return retry_at
        finally:
            db.close()

    def release(self):
        db = self.connect()
        try:
            with db:
                db.execute("UPDATE login_retry SET lease_until=0,owner='' WHERE id=1 AND owner=?", (self.owner,))
        finally:
            db.close()

    def succeeded(self):
        db = self.connect()
        try:
            with db:
                db.execute("UPDATE login_retry SET failures=0,retry_at=0,lease_until=0,owner='' WHERE id=1")
        finally:
            db.close()
