"""Persistent WhatsApp alerts for published grades and written assessments."""
import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import time
from datetime import datetime, timedelta
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from formatters import format_grades

logger = logging.getLogger(__name__)


def grade_identity(grade):
    for field in ('evaluationID', 'evaluationId', 'evaluationEventID', 'evaluationEventId', 'id'):
        if grade.get(field) not in (None, ''):
            return str(grade[field])
    return json.dumps([grade.get(key) for key in ('subject', 'date', 'title', 'type')], ensure_ascii=False)


def grade_fingerprint(grade):
    fields = ('subject', 'date', 'title', 'type', 'grade', 'gradeTranslation',
              'assessment', 'remark', 'components', 'componentComment', 'componentAssement')
    raw = json.dumps({key: grade.get(key) for key in fields}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def published(grade):
    return not grade.get('isDeleted') and (grade.get('grade') is not None or
            any(grade.get(key) for key in ('gradeTranslation', 'assessment')))


def recent_grade_ids(preview, student_id, now):
    if (not isinstance(preview, dict) or not preview.get('status') or
            not isinstance(preview.get('data'), dict)):
        raise RuntimeError('Grade notification preview unavailable')
    result = set()
    if not student_id:
        raise RuntimeError('Grade notification student unavailable')
    for notice in preview['data'].get('personalNotifications') or []:
        if notice.get('moduleName') != 'grades' or notice.get('studentID') != student_id:
            continue
        try:
            posted = datetime.fromisoformat(notice.get('date') or '')
            if posted.tzinfo is None:
                posted = posted.replace(tzinfo=ZoneInfo('Asia/Jerusalem'))
        except ValueError:
            continue
        if now - timedelta(days=7) <= posted <= now:
            result.update(parse_qs(notice.get('extra_data') or '').get('evaluationEventID', []))
    return result


class GradeAlerts:
    def __init__(self, path, gateway, group, service):
        if not re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', group or ''):
            raise ValueError('Grade alerts require the configured WhatsApp group')
        self.gateway, self.group, self.service = gateway, group, service
        self.lock = asyncio.Lock()
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS grades (identity TEXT PRIMARY KEY, fingerprint TEXT);
            CREATE TABLE IF NOT EXISTS deliveries (
                identity TEXT PRIMARY KEY, body TEXT, status TEXT DEFAULT 'pending',
                first_attempt REAL, delivered_at REAL);
        ''')

    async def run_due(self):
        async with self.lock:
            try:
                data = await self.service.get_grades()
                if not isinstance(data, dict) or not data.get('status') or not isinstance(data.get('data'), list):
                    raise RuntimeError('Grade feed unavailable')
                initialized = self.db.execute("SELECT value FROM meta WHERE key='initialized'").fetchone()
                recent = set()
                if not initialized:
                    preview = await self.service.get_notifications()
                    recent = recent_grade_ids(preview, self.service.encrypted_student_id,
                                              datetime.now(ZoneInfo('Asia/Jerusalem')))
                with self.db:
                    for grade in data['data']:
                        if not isinstance(grade, dict) or not published(grade):
                            continue
                        identity, fingerprint = grade_identity(grade), grade_fingerprint(grade)
                        previous = self.db.execute('SELECT fingerprint FROM grades WHERE identity=?', (identity,)).fetchone()
                        if previous and previous[0] == fingerprint:
                            continue
                        if initialized or identity in recent:
                            raw = f'{self.group}:{identity}:{fingerprint}'
                            key = 'school-grade:' + hashlib.sha256(raw.encode()).hexdigest()
                            text = format_grades({'status': True, 'data': [grade]})
                            text = text.replace('📊 <b>ציונים</b>', '📊 <b>ציון או משוב חדש מבית הספר</b>', 1)
                            self.db.execute('INSERT OR IGNORE INTO deliveries (identity,body) VALUES (?,?)', (key, text))
                        self.db.execute('INSERT OR REPLACE INTO grades VALUES (?,?)', (identity, fingerprint))
                    self.db.execute("INSERT OR REPLACE INTO meta VALUES ('initialized','true')")
            except Exception as exc:
                logger.warning('Grade notification poll deferred: %s', type(exc).__name__)
            await self._deliver_pending()

    async def _deliver_pending(self):
        rows = self.db.execute("SELECT identity,body,first_attempt FROM deliveries WHERE status='pending'").fetchall()
        for identity, body, first_attempt in rows:
            now = time.time()
            if first_attempt is not None and now - first_attempt >= 23 * 3600:
                with self.db:
                    self.db.execute("UPDATE deliveries SET status='needs_review' WHERE identity=?", (identity,))
                logger.error('Grade alert requires delivery review')
                continue
            with self.db:
                self.db.execute('UPDATE deliveries SET first_attempt=COALESCE(first_attempt,?) WHERE identity=?', (now, identity))
            try:
                from whatsapp_bot import plain
                await self.gateway.send('text', {'chatId': self.group, 'text': plain(body, 'HTML')},
                                        idempotency_key=identity)
            except Exception as exc:
                logger.warning('Grade alert delivery deferred: %s', type(exc).__name__)
                continue
            with self.db:
                self.db.execute("UPDATE deliveries SET status='sent',delivered_at=? WHERE identity=?", (time.time(), identity))
            logger.info('School grade alert accepted by WhatsApp gateway')

    def close(self):
        self.db.close()
