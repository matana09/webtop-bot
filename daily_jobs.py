"""Persistent same-day catch-up and part-by-part delivery for WhatsApp summaries."""
import asyncio
import hashlib
import json
import logging
import sqlite3
from datetime import datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

logger = logging.getLogger('webtop.daily_jobs')


class RecordingGateway:
    def __init__(self):
        self.parts = []

    async def send(self, kind, payload, **kwargs):
        self.parts.append((kind, payload))
        return {'id': f'prepared-{len(self.parts)}'}


def eligible(name, day):
    import vacation_calendar
    from datetime import timedelta
    if name == 'summary':
        return day.isoweekday() != 6 and not vacation_calendar.on_date(day)
    return day.isoweekday() != 5 and not (
        vacation_calendar.on_date(day) and vacation_calendar.on_date(day + timedelta(days=1)))


class DailyJobs:
    def __init__(self, path, gateway, transport_factory, group, callbacks):
        if not group or not group.endswith('@g.us'):
            raise ValueError('Daily notifications require the configured family group')
        self.gateway, self.transport_factory, self.group = gateway, transport_factory, group
        self.callbacks = callbacks
        self.zone = ZoneInfo('Asia/Jerusalem')
        self.db = sqlite3.connect(path)
        self.db.execute('''CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY, day TEXT, name TEXT, recipient TEXT,
            state TEXT DEFAULT 'pending', delivered_at TEXT)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS parts (
            job_id TEXT, position INTEGER, kind TEXT, payload TEXT,
            sent INTEGER DEFAULT 0, PRIMARY KEY(job_id, position))''')
        self.lock = asyncio.Lock()
        self.snapshot = {}

    def status(self):
        return dict(self.snapshot)

    def close(self):
        self.db.close()

    def identity(self, day, name):
        return 'daily:' + hashlib.sha256(f'{self.group}:{day}:{name}'.encode()).hexdigest()

    async def run_due(self, now):
        if now.tzinfo is None:
            raise ValueError('Daily notification clock requires a timezone')
        now = now.astimezone(self.zone)
        day = now.date()
        async with self.lock:
            with self.db:
                self.db.execute("UPDATE jobs SET state='expired' WHERE day<? AND state IN ('pending','queued')", (day.isoformat(),))
                for name in ('summary', 'evening'):
                    self.db.execute('INSERT OR IGNORE INTO jobs (id,day,name,recipient) VALUES (?,?,?,?)',
                                    (self.identity(day, name), day.isoformat(), name, self.group))
            for name, hour in (('summary', 17), ('evening', 19)):
                identity = self.identity(day, name)
                state = self.db.execute('SELECT state FROM jobs WHERE id=?', (identity,)).fetchone()[0]
                if state in ('sent', 'skipped') or now < datetime.combine(day, time(hour), self.zone):
                    continue
                if not eligible(name, day):
                    with self.db:
                        self.db.execute("UPDATE jobs SET state='skipped' WHERE id=?", (identity,))
                    continue
                try:
                    if state == 'pending':
                        recorder = RecordingGateway()
                        bot = self.transport_factory(recorder, {self.group})
                        await self.callbacks[name](SimpleNamespace(bot=bot, require_complete_school_data=True))
                        if not recorder.parts:
                            raise RuntimeError('Notification builder produced no message')
                        with self.db:
                            for position, (kind, payload) in enumerate(recorder.parts):
                                if payload.get('chatId') != self.group:
                                    raise PermissionError('Notification attempted another recipient')
                                self.db.execute('INSERT INTO parts (job_id,position,kind,payload) VALUES (?,?,?,?)',
                                                (identity, position, kind, json.dumps(payload, ensure_ascii=False)))
                            self.db.execute("UPDATE jobs SET state='queued' WHERE id=?", (identity,))
                    # Freeze all parts before delivery. Retrying after a restart cannot
                    # rebuild a different summary or resend an acknowledged attachment.
                    parts = self.db.execute('SELECT position,kind,payload FROM parts WHERE job_id=? AND sent=0 ORDER BY position', (identity,)).fetchall()
                    for position, kind, payload in parts:
                        await self.gateway.send(kind, json.loads(payload), idempotency_key=f'{identity}:{position}')
                        with self.db:
                            self.db.execute('UPDATE parts SET sent=1 WHERE job_id=? AND position=?', (identity, position))
                    with self.db:
                        self.db.execute("UPDATE jobs SET state='sent',delivered_at=? WHERE id=?", (now.isoformat(), identity))
                    logger.info('WhatsApp %s delivered for %s', name, day.isoformat())
                except Exception as exc:
                    logger.warning('WhatsApp %s delivery pending: %s', name, str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
            self.snapshot = {row[0]: row[1] for row in self.db.execute('SELECT name,state FROM jobs WHERE day=? AND recipient=?', (day.isoformat(), self.group))}
            self.snapshot['date'] = day.isoformat()
