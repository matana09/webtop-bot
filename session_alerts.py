"""Persist school sign-in state and deliver one alert per outage to WhatsApp."""
import asyncio
import os
import sqlite3
from pathlib import Path

STATE_FILE = Path(os.getenv('WEBTOP_AUTH_STATE_FILE') or
                  Path(__file__).resolve().parent / 'logs' / 'school-auth.sqlite')
UNAVAILABLE = ('⚠️ ילקוטון: החיבור ל־WEBTOP דורש חידוש.\n'
               'עד לחידוש החיבור לא אוכל לבדוק מידע חדש מבית הספר.\n'
               'ניסיונות ההתחברות יחזרו אחרי שעה, שעתיים, 4 שעות ואז כל 6 שעות.\n'
               'אם מותקן מסייע Chrome, התחברו ל־WEBTOP במחשב והוא יעביר את העוגייה אוטומטית.\n'
               'לחיבור ידני במחשב: http://127.0.0.1:8767/\n'
               'אין לשלוח סיסמה או עוגייה לקבוצה.')
RESTORED = '✅ ילקוטון: החיבור ל־WEBTOP חודש. בדיקת המידע וההתראות מבית הספר חזרה לפעול.'


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.execute('''CREATE TABLE IF NOT EXISTS auth_state (
        id INTEGER PRIMARY KEY CHECK(id=1), state TEXT NOT NULL,
        revision INTEGER NOT NULL, delivered_state TEXT NOT NULL,
        delivered_revision INTEGER NOT NULL)''')
    return db


def record_auth_state(state, path=None):
    if state not in ('ready', 'blocked'):
        raise ValueError('Unknown school sign-in state')
    db = connect(path or STATE_FILE)
    try:
        with db:
            db.execute('INSERT OR IGNORE INTO auth_state VALUES (1,?,1,?,0)',
                       (state, 'ready'))
            db.execute('UPDATE auth_state SET state=?,revision=revision+1 WHERE id=1 AND state<>?',
                       (state, state))
    finally:
        db.close()


class SessionAlerts:
    def __init__(self, path, gateway, group):
        if not group or not group.endswith('@g.us'):
            raise ValueError('School authentication alerts require a WhatsApp group')
        self.db = connect(path)
        self.gateway, self.group = gateway, group
        self.lock = asyncio.Lock()

    async def run_due(self):
        async with self.lock:
            row = self.db.execute('SELECT state,revision,delivered_state,delivered_revision FROM auth_state WHERE id=1').fetchone()
            if not row:
                return
            state, revision, delivered, delivered_revision = row
            if revision == delivered_revision:
                return
            if state != delivered:
                await self.gateway.send('text', {'chatId': self.group,
                                               'text': UNAVAILABLE if state == 'blocked' else RESTORED},
                                        idempotency_key=f'school-auth:{self.group}:{revision}')
            with self.db:
                self.db.execute('UPDATE auth_state SET delivered_state=?,delivered_revision=? WHERE id=1',
                                (state, revision))

    def status(self):
        row = self.db.execute('SELECT state FROM auth_state WHERE id=1').fetchone()
        return row[0] if row else 'unknown'

    def close(self):
        self.db.close()
