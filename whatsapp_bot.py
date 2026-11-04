"""Private OpenWA transport for the existing WEBTOP feature handlers.

Run from WEBTOP in its own process. Telegram continues to use bot.py.
"""
import asyncio
import base64
import hashlib
import hmac
import importlib.util
import io
import json
import logging
import mimetypes
import os
import re
import sqlite3
import threading
import time
from collections import defaultdict, deque
from contextvars import ContextVar
from datetime import datetime
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env.whatsapp')
logger = logging.getLogger('webtop.whatsapp')
FREE_TEXT = ContextVar('yalkuton_free_text', default=False)
INTERACTION = ContextVar('yalkuton_interaction', default=None)

# Windows MIME registrations vary by machine. Office documents must keep their
# actual type even when Office is not installed, or WhatsApp offers a .bin file.
OFFICE_MIME_TYPES = {
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}


def normalize_number(value):
    number = re.sub(r'[\s()+-]', '', value)
    if number.startswith('9720'):
        number = '972' + number[4:]
    if not re.fullmatch(r'[1-9][0-9]{7,14}', number):
        raise ValueError('Use an international phone number including country code')
    return number


def notification_recipients(allowed, group=None):
    """Pin notifications to one configured group; never fall back on send failure."""
    if group is None:
        return frozenset(allowed)  # Compatibility for installations without group routing.
    group = group.strip()
    if not re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', group):
        raise ValueError('WHATSAPP_NOTIFICATION_GROUP must be a WhatsApp group ID')
    return frozenset({group})


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag in ('br', 'p', 'div'):
            self.parts.append('\n')
        if tag == 'a':
            self.links.append(dict(attrs).get('href', ''))

    def handle_endtag(self, tag):
        if tag == 'a' and self.links:
            url = self.links.pop()
            if url.startswith(('https://', 'http://')):
                self.parts.append(' (' + url + ')')

    def handle_data(self, data):
        self.parts.append(data)


def plain(text, parse_mode=None):
    if str(parse_mode).upper() != 'HTML':
        return text or ''
    parser = PlainHTML()
    parser.feed(text or '')
    return ''.join(parser.parts).strip()


class Gateway:
    def __init__(self, url, key, session):
        self.session = session
        self.http = httpx.AsyncClient(
            base_url=url.rstrip('/') + '/api/', headers={'X-API-Key': key},
            timeout=120, trust_env=False,
        )

    async def request(self, method, path, **kwargs):
        response = await self.http.request(method, path, **kwargs)
        if response.is_error:
            # Do not log request/response bodies: they may contain school data.
            raise RuntimeError(f'OpenWA {method} {path.split("?")[0]}: HTTP {response.status_code}')
        return response.json() if response.content else None

    async def send(self, kind, payload, *, idempotency_key=None):
        kwargs = {'json': payload}
        if idempotency_key:
            kwargs['headers'] = {'Idempotency-Key': idempotency_key}
        return await self.request('POST', f'sessions/{self.session}/messages/send-{kind}',
                                  **kwargs)


class Message:
    def __init__(self, bot, chat_id, text=None, message_id='', photo=False):
        self.bot, self.chat_id = bot, chat_id
        self.text, self.message_id, self.photo = text, message_id, photo
        self.chat = SimpleNamespace(id=chat_id)
        self.caption = None

    async def reply_text(self, text, **kwargs):
        return await self.bot.send_message(self.chat_id, text, **kwargs)

    async def edit_text(self, text, **kwargs):
        # WhatsApp navigation sends a fresh answer; a caller never edits user messages.
        if text.startswith('⏳'):
            return self
        return await self.reply_text(text, **kwargs)

    async def edit_caption(self, caption='', **kwargs):
        return await self.edit_text(caption, **kwargs)

    async def delete(self):
        return True


class Transport:
    def __init__(self, gateway, allowed, expected_number=None, group=None):
        self.gateway, self.allowed = gateway, frozenset(allowed)
        self.expected_number = expected_number
        self.group = next(iter(notification_recipients((), group))) if group is not None else None
        self.choices = defaultdict(dict)
        self.user_data = defaultdict(dict)
        self.rates = defaultdict(deque)

    def authorize(self, chat_id):
        if chat_id not in self.allowed and chat_id != self.group:
            raise PermissionError('WhatsApp recipient is not allowed')

    def menu(self, chat_id, markup):
        if markup is None or FREE_TEXT.get():
            return ''
        from handlers.menu import NAV_ACTIONS, MAIN_SCREEN_LABEL
        rows = getattr(markup, 'inline_keyboard', None)
        reply = rows is None
        if reply:
            rows = getattr(markup, 'keyboard', ())
        choices, lines = {}, []
        for row in rows:
            for button in row:
                label = button.text
                action = (('back' if label == MAIN_SCREEN_LABEL else NAV_ACTIONS.get(label))
                          if reply else getattr(button, 'callback_data', None))
                if action:
                    number = str(len(choices) + 1)
                    choices[number] = action
                    lines.append(number + '. ' + label)
                elif getattr(button, 'url', None):
                    lines.append(label + ': ' + button.url)
        if choices:
            self.choices[INTERACTION.get() or chat_id] = choices
            lines.append('שלחו את מספר האפשרות. לתפריט הראשי: 0')
        return '\n\n' + '\n'.join(lines) if lines else ''

    async def send_message(self, chat_id, text, parse_mode=None, reply_markup=None, idempotency_key=None, **kwargs):
        self.authorize(chat_id)
        text = plain(text, parse_mode) + self.menu(chat_id, reply_markup)
        result = {}
        # Keep below the gateway's 4096-character text limit, including astral emoji.
        part = 0
        while text:
            chunk, text = text[:1900], text[1900:]
            payload = {'chatId': chat_id, 'text': chunk}
            if idempotency_key:
                result = await self.gateway.send('text', payload, idempotency_key=f'{idempotency_key}:{part}')
            else:
                result = await self.gateway.send('text', payload)
            part += 1
        return Message(self, chat_id, text='', message_id=str(result.get('id', '')))

    async def _media(self, kind, chat_id, media, filename=None, caption=None,
                     parse_mode=None, reply_markup=None, **kwargs):
        self.authorize(chat_id)
        filename = filename or getattr(media, 'filename', None) or ('image.png' if kind == 'image' else 'file.bin')
        data = getattr(media, 'input_file_content', media)
        if isinstance(data, io.BytesIO):
            data = data.getvalue()
        elif hasattr(data, 'read'):
            data = data.read()
        payload = {'chatId': chat_id, 'filename': filename}
        if isinstance(data, bytes):
            payload.update(base64=base64.b64encode(data).decode(),
                           mimetype=OFFICE_MIME_TYPES.get(Path(filename).suffix.lower())
                           or mimetypes.guess_type(filename)[0] or 'application/octet-stream')
        elif isinstance(data, str) and data.startswith(('http://', 'https://')):
            payload['url'] = data
        else:
            raise ValueError('Unsupported WhatsApp attachment')
        text = plain(caption, parse_mode)
        payload['caption'] = text[:900]
        result = await self.gateway.send(kind, payload)
        menu = self.menu(chat_id, reply_markup)
        if text[900:] or menu:
            await self.send_message(chat_id, text[900:] + menu)
        return Message(self, chat_id, message_id=str(result.get('id', '')), photo=kind == 'image')

    async def send_photo(self, chat_id, photo, **kwargs):
        return await self._media('image', chat_id, photo, **kwargs)

    async def send_document(self, chat_id, document, **kwargs):
        return await self._media('document', chat_id, document, **kwargs)

    async def edit_message_media(self, chat_id, message_id, media, **kwargs):
        return await self.send_photo(chat_id, media.media, caption=media.caption,
                                     parse_mode=media.parse_mode, **kwargs)

    async def delete_message(self, *args, **kwargs):
        return True

    async def receive(self, payload):
        if payload.get('event') != 'message.received' or payload.get('sessionId') != self.gateway.session:
            return
        data = payload.get('data') or {}
        if data.get('fromMe') or data.get('isStatusBroadcast'):
            return
        conversation = data.get('chatId') or data.get('from') or ''
        if conversation.endswith(('@broadcast', '@newsletter')):
            return
        is_group = bool(data.get('isGroup')) or conversation.endswith('@g.us')
        if is_group:
            if not self.group or conversation != self.group:
                return
            sender = data.get('author') or ''
        else:
            sender = data.get('from') or conversation
        if sender.endswith('@s.whatsapp.net'):
            sender = sender.split('@')[0] + '@c.us'
        elif sender.endswith('@lid'):
            # Resolve privacy IDs through the gateway. Never treat their digits as phone numbers.
            resolved = await self.gateway.request('GET', f'sessions/{self.gateway.session}/contacts/{quote(sender, safe="")}/phone')
            number = resolved.get('phone') or resolved.get('phoneNumber') or resolved.get('number')
            if not number:
                return
            sender = normalize_number(str(number).split('@')[0]) + '@c.us'
        if sender not in self.allowed:
            return
        chat_id = conversation if is_group else sender
        state_key = (chat_id, sender) if is_group else chat_id
        if self.expected_number:
            session = await self.gateway.request('GET', f'sessions/{self.gateway.session}')
            if session.get('status') != 'ready' or session.get('phone') != self.expected_number:
                return
        now = time.monotonic()
        rate = self.rates[state_key]
        while rate and now - rate[0] > 60:
            rate.popleft()
        if len(rate) >= 15:
            return
        rate.append(now)
        token = INTERACTION.set(state_key)
        try:
            await self.handle_text(data, chat_id, sender, state_key)
        finally:
            INTERACTION.reset(token)

    async def handle_text(self, data, chat_id, sender, state_key):
        body = (data.get('body') or data.get('text') or '').strip()
        if self.expected_number:
            body = re.sub(r'(?<!\w)@' + re.escape(self.expected_number) + r'(?!\d)', ' ', body).strip()
        if not body:
            return
        action = self.choices[state_key].get(body)
        from handlers.menu import NAV_ACTIONS
        action = action or NAV_ACTIONS.get(body)
        context = SimpleNamespace(bot=self, user_data=self.user_data[state_key], args=[],
                                  bot_data={}, application=SimpleNamespace(bot=self))
        incoming = Message(self, chat_id, body, str(data.get('id', '')))
        update = SimpleNamespace(message=incoming, callback_query=None,
                                 effective_message=incoming, effective_chat=incoming.chat,
                                 effective_user=SimpleNamespace(id=sender, username=None))
        if action == 'back' or body == '🏠 ראשי':
            from yalkuton import HELP
            await self.send_message(chat_id, HELP)
            return
        if not action:
            from yalkuton import HELP, parse_request, send_day_schedule, send_homework, send_praise, send_news, send_connection_status
            request = parse_request(body, previous=context.user_data.get('yalkuton_kind'))
            if request.kind in ('help', 'unknown', 'clarify'):
                text = (HELP if request.kind == 'help' else request.error if request.kind == 'clarify'
                        else 'לא הבנתי את הבקשה. אפשר לבקש מערכת, שיעורי בית, סיכום, תמונת מערכת שעות או חופשות. למשל: מתי חנוכה? לעזרה כתבו: ילקוטון')
                await self.send_message(chat_id, text)
                return
            if request.kind != 'connection':
                context.user_data['yalkuton_kind'] = request.kind
            token = FREE_TEXT.set(True)
            try:
                if request.kind == 'connection':
                    await send_connection_status(self, chat_id)
                elif request.kind == 'news':
                    await send_news(self, chat_id, request.day)
                elif request.kind == 'schedule':
                    await send_day_schedule(self, chat_id, request.day)
                elif request.kind == 'homework':
                    if request.topic:
                        await send_homework(self, chat_id, request.day, topic=request.topic)
                    else:
                        await send_homework(self, chat_id, request.day)
                elif request.kind == 'praise':
                    await send_praise(self, chat_id, request.day)
                elif request.kind == 'calendar':
                    from school_reminders import calendar_text, load_calendar
                    from yalkuton import israel_today
                    await self.send_message(chat_id, calendar_text(load_calendar(), israel_today(), request.day, body))
                elif request.kind == 'vacations':
                    from vacation_queries import vacation_text
                    from yalkuton import israel_today
                    await self.send_message(chat_id, vacation_text(request.vacation or 'list', request.day, israel_today()),
                                            parse_mode='HTML')
                else:
                    action = (f'schedule:{request.week}' if request.kind == 'timetable'
                              else f'summary:{request.day.isoformat()}')
                    await self.run_handler(action, update, context)
            except Exception:
                logger.exception('Yalkuton request failed')
                await self.send_message(chat_id, 'לא הצלחתי לטעון את המידע כרגע. נסו שוב בעוד רגע.')
            finally:
                FREE_TEXT.reset(token)
            return
        await self.run_handler(action, update, context)

    async def run_handler(self, action, update, context):
        chat_id = update.effective_chat.id
        if action.startswith('sign:'):
            await self.send_message(chat_id, '✍️ החתימה הדיגיטלית זמינה כרגע בבוט בטלגרם או באתר Webtop. לתפריט הראשי: 0')
            return
        from handlers.nav import _handlers, _QueryShim
        from handlers.start import main_screen_handler
        from handlers.notifications import notifications_handler
        from handlers.all_info import all_info_handler
        from handlers.homework_attachments import homework_file_handler
        handlers = {**_handlers(), 'message': _handlers()['messages'], 'back': main_screen_handler,
                    'notifications': notifications_handler, 'all': all_info_handler,
                    'hwfile': homework_file_handler}
        handler = handlers.get(action.split(':')[0])
        if handler:
            update.message = None
            update.callback_query = _QueryShim(Message(self, chat_id, text=''), action)
            # Authorization belongs to this transport; Telegram's decorator uses Telegram IDs.
            await getattr(handler, '__wrapped__', handler)(update, context)


def valid_signature(body, signature, secret):
    expected = 'sha256=' + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or '')


class WebhookHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/link':
            body = LINK_HTML.encode()
            content_type = 'text/html; charset=utf-8'
        elif self.path == '/link-state':
            async def state():
                gateway = self.server.gateway
                session = await gateway.request('GET', f'sessions/{gateway.session}')
                result = {key: session.get(key) for key in ('status', 'phone')}
                if session.get('status') == 'qr_ready':
                    qr = await gateway.request('GET', f'sessions/{gateway.session}/qr')
                    result['qrCode'] = qr.get('qrCode')
                return result
            try:
                result = asyncio.run_coroutine_threadsafe(state(), self.server.loop).result(timeout=10)
                body = json.dumps(result).encode()
            except Exception:
                body = b'{"status":"Waiting for OpenWA"}'
            content_type = 'application/json'
        elif self.path == '/health':
            body = json.dumps({'ok': True, 'notificationRecipients': sorted(self.server.notification_recipients),
                               'commandGroup': self.server.command_group,
                               'schoolReminders': self.server.school_reminders.status(),
                               'dailyJobs': self.server.daily_jobs.status()}).encode()
            content_type = 'application/json'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if self.path != '/webhook' or not 0 < length <= 1024 * 1024:
                self.send_error(400)
                return
            body = self.rfile.read(length)
            if not valid_signature(body, self.headers.get('X-OpenWA-Signature'), self.server.secret):
                self.send_error(403)
                return
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError('Object required')
            future = asyncio.run_coroutine_threadsafe(self.server.enqueue(payload), self.server.loop)
            future.result(timeout=5)
            self.send_response(202)
            self.end_headers()
        except Exception:
            self.send_error(503)


async def serve():
    from webtop_service import webtop
    from school_reminders import SchoolReminders, load_calendar
    from grade_alerts import GradeAlerts
    allowed = {normalize_number(n) + '@c.us' for n in os.environ.get('WHATSAPP_ALLOWED_NUMBERS', '').split(',') if n.strip()}
    if not allowed:
        raise ValueError('WHATSAPP_ALLOWED_NUMBERS must list the authorized family numbers')
    key = Path(os.environ['OPENWA_API_KEY_FILE']).read_text().strip()
    gateway = Gateway(os.getenv('OPENWA_URL', 'http://127.0.0.1:2785'), key, os.environ['OPENWA_SESSION_ID'])
    bot = Transport(gateway, allowed, os.environ.get('WHATSAPP_BOT_NUMBER'),
                    group=os.environ.get('WHATSAPP_NOTIFICATION_GROUP'))
    recipients = notification_recipients(allowed, os.environ.get('WHATSAPP_NOTIFICATION_GROUP'))
    # A separate transport cannot leak an alert to either private chat, even if
    # a notification builder accidentally supplies an old recipient.
    notification_bot = Transport(gateway, recipients, os.environ.get('WHATSAPP_BOT_NUMBER'))
    school_reminders = SchoolReminders(load_calendar(), ROOT / 'logs' / 'whatsapp-school-reminders.sqlite',
                                       os.environ.get('WHATSAPP_NOTIFICATION_GROUP'))
    grade_alerts = GradeAlerts(ROOT / 'logs' / 'whatsapp-grade-alerts.sqlite', gateway,
                              os.environ.get('WHATSAPP_NOTIFICATION_GROUP'), webtop)
    queue = asyncio.Queue(maxsize=100)
    database = sqlite3.connect(ROOT / 'logs' / 'whatsapp-events.sqlite')
    database.execute('CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, created REAL)')

    async def enqueue(payload):
        await asyncio.wait_for(queue.put(payload), timeout=2)

    server = ThreadingHTTPServer(('127.0.0.1', int(os.getenv('WHATSAPP_PORT', '8766'))), WebhookHandler)
    server.loop, server.enqueue = asyncio.get_running_loop(), enqueue
    server.gateway = gateway
    server.notification_recipients = recipients
    server.command_group = bot.group
    server.school_reminders = school_reminders
    server.secret = os.environ['WHATSAPP_WEBHOOK_SECRET']
    logger.info('WhatsApp adapter listening on 127.0.0.1:%s; %s allowed contacts', server.server_port, len(allowed))

    async def worker():
        while True:
            payload = await queue.get()
            identity = payload.get('idempotencyKey') or payload.get('deliveryId') or (payload.get('data') or {}).get('id')
            try:
                if not isinstance(identity, str) or not identity:
                    continue
                with database:
                    cursor = database.execute('INSERT OR IGNORE INTO seen VALUES (?, ?)', (identity, time.time()))
                    database.execute('DELETE FROM seen WHERE created < ?', (time.time() - 7 * 86400,))
                if cursor.rowcount:
                    await bot.receive(payload)
            except Exception:
                logger.exception('WhatsApp command failed')
            finally:
                queue.task_done()

    # Load a private notifier module so its recipients/state cannot affect Telegram.
    spec = importlib.util.spec_from_file_location('whatsapp_notifier', ROOT / 'notifier.py')
    notifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(notifier)
    notifier.ALLOWED_CHAT_IDS = sorted(recipients)
    notifier._STATE_FILE = str(ROOT / 'logs' / 'whatsapp-notification-state.json')
    context = SimpleNamespace(bot=notification_bot)
    from daily_jobs import DailyJobs
    from session_alerts import SessionAlerts, STATE_FILE, record_auth_state
    from webtop import WebtopLoginError
    from login_backoff import LoginRetryPending
    daily_jobs = DailyJobs(ROOT / 'logs' / 'whatsapp-daily-jobs.sqlite', gateway, Transport,
                           os.environ.get('WHATSAPP_NOTIFICATION_GROUP'),
                           {'summary': notifier.send_daily_summary, 'evening': notifier.send_evening_schedule})
    server.daily_jobs = daily_jobs
    session_alerts = SessionAlerts(STATE_FILE, gateway, os.environ.get('WHATSAPP_NOTIFICATION_GROUP'))
    from reconnect_webtop import Handler as ReconnectHandler
    reconnect_server = ThreadingHTTPServer(('127.0.0.1', 8767), ReconnectHandler)
    threading.Thread(target=reconnect_server.serve_forever, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()

    async def notifications():
        # This task keeps conversational replies separate from Telegram-style keyboards.
        FREE_TEXT.set(True)
        last_poll = 0
        while True:
            try:
                session = await gateway.request('GET', f'sessions/{gateway.session}')
                expected = os.environ.get('WHATSAPP_BOT_NUMBER')
                actual = re.sub(r'\D', '', str(session.get('phone') or ''))
                if session.get('status') == 'ready' and actual == expected:
                    if time.monotonic() - last_poll >= 300:
                        await notifier.check_notifications(context)
                        await grade_alerts.run_due()
                        last_poll = time.monotonic()
            except Exception as exc:
                logger.warning('WhatsApp notification check: %s', type(exc).__name__)
            await asyncio.sleep(20)

    try:
        async def authentication_notifications():
            last_probe = -300.0
            while True:
                try:
                    session = await gateway.request('GET', f'sessions/{gateway.session}')
                    if session.get('status') == 'ready' and session.get('phone') == os.environ.get('WHATSAPP_BOT_NUMBER'):
                        if time.monotonic() - last_probe >= 300:
                            try:
                                await webtop.get_raw_dashboard()
                                record_auth_state('ready')
                            except LoginRetryPending:
                                pass  # Waiting is not a fresh authentication failure.
                            except WebtopLoginError:
                                record_auth_state('blocked')
                                await webtop.reset()
                            except Exception as exc:
                                # Network failures do not imply cookie expiry.
                                logger.warning('School sign-in probe deferred: %s', type(exc).__name__)
                            last_probe = time.monotonic()
                        await session_alerts.run_due()
                except Exception as exc:
                    logger.warning('School sign-in health check: %s', type(exc).__name__)
                await asyncio.sleep(30)

        async def daily_notifications():
            FREE_TEXT.set(True)
            while True:
                try:
                    session = await gateway.request('GET', f'sessions/{gateway.session}')
                    if session.get('status') == 'ready' and session.get('phone') == os.environ.get('WHATSAPP_BOT_NUMBER'):
                        await daily_jobs.run_due(datetime.now(ZoneInfo('Asia/Jerusalem')))
                except Exception as exc:
                    logger.warning('Daily notification check: %s', str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
                await asyncio.sleep(20)

        async def school_notifications():
            FREE_TEXT.set(True)
            while True:
                try:
                    session = await gateway.request('GET', f'sessions/{gateway.session}')
                    if session.get('status') == 'ready' and session.get('phone') == os.environ.get('WHATSAPP_BOT_NUMBER'):
                        await school_reminders.send_due(notification_bot, datetime.now(ZoneInfo('Asia/Jerusalem')))
                except Exception as exc:
                    logger.warning('School reminder check: %s', type(exc).__name__)
                await asyncio.sleep(60)

        await asyncio.gather(worker(), notifications(), school_notifications(), daily_notifications(),
                             authentication_notifications())
    finally:
        server.shutdown()
        database.close()
        school_reminders.close()
        grade_alerts.close()
        daily_jobs.close()
        session_alerts.close()
        reconnect_server.shutdown()
        reconnect_server.server_close()
        await gateway.http.aclose()
        await webtop.close()


LINK_HTML = '''<!doctype html><html lang="en"><meta charset="utf-8"><title>Connect Yalkuton to WhatsApp</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{font:17px system-ui;background:#f2f7f4;color:#16372b;margin:0;padding:32px}main{max-width:660px;margin:auto;background:white;padding:32px;border-radius:20px;box-shadow:0 12px 40px #16372b15}h1{font-size:28px;margin:0 0 16px}img{display:block;width:320px;max-width:100%;margin:24px auto}p{line-height:1.55}#status{padding:12px;background:#e8f5ee;border-radius:10px}a{color:#116c46}</style>
<main><h1>Connect Yalkuton to WhatsApp</h1><p>On the phone registered to the new bot number, open <b>WhatsApp → Settings → Linked devices → Link a device</b>, then scan this code.</p>
<p id="status">Waiting for the gateway…</p><img id="qr" alt="WhatsApp linking QR code" hidden>
<p>After linking, send <b>ילקוטון</b> from either authorized family number for examples, or ask a school question in Hebrew.</p><p><a href="http://localhost:2785" target="_blank" rel="noreferrer">OpenWA dashboard</a></p></main>
<script>async function refresh(){try{const r=await fetch('/link-state',{cache:'no-store'});const d=await r.json();document.getElementById('status').textContent=d.status==='ready'?'Connected: +'+d.phone:'Status: '+d.status;const img=document.getElementById('qr');img.hidden=!d.qrCode;if(d.qrCode)img.src=d.qrCode;}catch(e){document.getElementById('status').textContent='Gateway is starting…';}setTimeout(refresh,3000)}refresh();</script></html>'''


if __name__ == '__main__':
    os.chdir(ROOT)
    (ROOT / 'logs').mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s',
                        handlers=[logging.FileHandler(ROOT / 'logs' / 'whatsapp.log', encoding='utf-8')])
    logging.getLogger('httpx').setLevel(logging.WARNING)
    asyncio.run(serve())
