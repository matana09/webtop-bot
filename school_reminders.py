"""A dated school calendar with persistent, group-only WhatsApp reminders."""
import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
logger = logging.getLogger('webtop.school_reminders')
WEEKDAYS = ('שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת', 'ראשון')


def load_calendar(path=None):
    calendar_path = Path(path) if path is not None else ROOT / 'school_calendar.json'
    if path is None and not calendar_path.exists():
        calendar_path = ROOT / 'school_calendar.example.json'
    data = json.loads(calendar_path.read_text(encoding='utf-8'))
    ZoneInfo(data['timezone'])
    if not 0 <= data['reminder_hour'] <= 23 or data['days_before'] != [7, 1]:
        raise ValueError('Invalid school reminder timing')
    seen = set()
    for event in data['events']:
        date.fromisoformat(event['date'])
        if event['id'] in seen or event['kind'] not in ('exam', 'task') or not event['title']:
            raise ValueError('Invalid school calendar event')
        seen.add(event['id'])
    return data


def format_event(event):
    day = date.fromisoformat(event['date'])
    icon = '📝' if event['kind'] == 'exam' else '🌟'
    return f'{icon} {day:%d/%m/%Y} — יום {WEEKDAYS[day.weekday()]} — {event["title"]}'


def calendar_text(data, today, target=None, query=''):
    events = [event for event in data['events']
              if event['date'] == target.isoformat()] if target else [
                  event for event in data['events'] if event['date'] >= today.isoformat()]
    exam = bool(re.search(r'מבחן|מבחנ|בחינ|exam', query.lower()))
    task = bool(re.search(r'הצלחה|משימות|task', query.lower()))
    if exam != task:
        events = [event for event in events if event['kind'] == ('exam' if exam else 'task')]
    events.sort(key=lambda event: event['date'])
    if re.search(r'הבא|הקרוב|next', query.lower()) and events:
        first_date = events[0]['date']
        events = [event for event in events if event['date'] == first_date]
    lines = [f'📚 לוח מבחנים ומשימות הצלחה — כיתה {data["class_name"]}']
    lines.extend(format_event(event) for event in events)
    if not events:
        lines.append('לא רשומים מועדים לתאריך זה.' if target else 'לא רשומים מועדים נוספים.')
    lines.extend('\n💡 ' + note for note in data.get('notes', []))
    lines.append(f'\n⏰ תזכורות בקבוצה: שבוע ויום לפני כל מועד, ב־{data["reminder_hour"]:02d}:00 לפי שעון ישראל.')
    return '\n\n'.join(lines)


class SchoolReminders:
    def __init__(self, data, database_path, group):
        if not re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', group or ''):
            raise ValueError('School reminders require the configured WhatsApp group')
        self.data, self.group = data, group
        self.zone = ZoneInfo(data['timezone'])
        self.db = sqlite3.connect(database_path)
        self.db.execute('''CREATE TABLE IF NOT EXISTS reminders (
            identity TEXT PRIMARY KEY, event_id TEXT, event_date TEXT, days_before INTEGER,
            scheduled_at TEXT, recipient TEXT, body TEXT, status TEXT DEFAULT 'pending',
            first_attempt TEXT, delivered_at TEXT)''')
        self.plan = []
        self.lock = asyncio.Lock()
        with self.db:
            for event in data['events']:
                day = date.fromisoformat(event['date'])
                for offset in data['days_before']:
                    scheduled = datetime.combine(day - timedelta(days=offset),
                                                 time(data['reminder_hour']), self.zone)
                    raw = f'{group}:{event["id"]}:{day.isoformat()}:{offset}'
                    identity = 'school-reminder:' + hashlib.sha256(raw.encode()).hexdigest()
                    self.db.execute('''INSERT OR IGNORE INTO reminders
                        (identity,event_id,event_date,days_before,scheduled_at,recipient)
                        VALUES (?,?,?,?,?,?)''', (identity, event['id'], day.isoformat(), offset,
                                                 scheduled.isoformat(), group))
                    self.plan.append((identity, event, offset, scheduled))
            self.active_ids = [identity for identity, _, _, _ in self.plan]
            placeholders = ','.join('?' for _ in self.active_ids)
            # Retain delivery history, but retire pending reminders for replaced dates.
            outside_plan = f' AND identity NOT IN ({placeholders})' if self.active_ids else ''
            self.db.execute("UPDATE reminders SET status='cancelled' WHERE recipient=? AND status='pending'" +
                            outside_plan, (self.group, *self.active_ids))
            if self.active_ids:
                # Restoring a previously removed date is safe only if no send was attempted.
                self.db.execute("""UPDATE reminders SET status=CASE
                    WHEN first_attempt IS NULL THEN 'pending' ELSE 'needs_review' END
                    WHERE recipient=? AND status='cancelled' AND identity IN (""" + placeholders + ')',
                    (self.group, *self.active_ids))
        self._refresh_states()

    def _refresh_states(self):
        placeholders = ','.join('?' for _ in self.active_ids)
        self.states = dict(self.db.execute('''SELECT status,COUNT(*) FROM reminders
            WHERE recipient=? AND identity IN (''' + placeholders + ') GROUP BY status',
            (self.group, *self.active_ids))) if self.active_ids else {}

    def status(self):
        return {'events': len(self.data['events']), 'reminders': len(self.plan),
                'timezone': self.data['timezone'], 'hour': self.data['reminder_hour'],
                'daysBefore': self.data['days_before'], 'states': dict(self.states)}

    def close(self):
        self.db.close()

    async def send_due(self, bot, now):
        if now.tzinfo is None:
            raise ValueError('Reminder clock must include a timezone')
        now = now.astimezone(self.zone)
        sent = 0
        async with self.lock:
            for identity, event, offset, scheduled in self.plan:
                status, body, first_attempt = self.db.execute(
                    'SELECT status,body,first_attempt FROM reminders WHERE identity=?', (identity,)).fetchone()
                if status != 'pending' or now < scheduled:
                    continue
                event_day = date.fromisoformat(event['date'])
                # Never send an obsolete reminder on/after the event day.
                if now.date() >= event_day:
                    with self.db:
                        self.db.execute("UPDATE reminders SET status='expired' WHERE identity=?", (identity,))
                    continue
                # After a long outage, the day-before reminder replaces an unsent weekly one.
                day_before = datetime.combine(event_day - timedelta(days=1), time(self.data['reminder_hour']), self.zone)
                if offset == 7 and now >= day_before:
                    with self.db:
                        self.db.execute("UPDATE reminders SET status='superseded' WHERE identity=?", (identity,))
                    continue
                # OpenWA retains replay keys for 24 hours. Do not risk replaying an
                # ambiguous send once that protection has expired.
                if first_attempt and now - datetime.fromisoformat(first_attempt) >= timedelta(hours=23):
                    with self.db:
                        self.db.execute("UPDATE reminders SET status='needs_review' WHERE identity=?", (identity,))
                    logger.error('School reminder requires delivery review: %s', event['id'])
                    continue
                if body is None:
                    prefix = 'מחר ' if (event_day - now.date()).days == 1 else ''
                    body = '⏰ תזכורת ילקוטון\n\n' + prefix + format_event(event)
                    if now.date() > scheduled.date():
                        body += '\nהתזכורת נשלחת כעת לאחר שמועדה המקורי עבר.'
                    with self.db:
                        self.db.execute('UPDATE reminders SET body=?,first_attempt=? WHERE identity=?',
                                        (body, now.isoformat(), identity))
                try:
                    await bot.send_message(self.group, body, idempotency_key=identity)
                except Exception as exc:
                    logger.warning('School reminder send failed (%s): %s', event['id'], type(exc).__name__)
                    continue
                with self.db:
                    self.db.execute("UPDATE reminders SET status='sent',delivered_at=? WHERE identity=?",
                                    (now.isoformat(), identity))
                sent += 1
            self._refresh_states()
        return sent
