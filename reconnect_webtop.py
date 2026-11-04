"""Loopback-only, user-assisted session repair. Never logs submitted secrets."""
import asyncio
import html
import json
import logging
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from browser_session import save_session
from browser_pairing import EXTENSION_ORIGIN, authorized, pairing_code
from webtop_service import WebtopService
from webtop.models import WebtopSession

PORT = 8767
ORIGIN = f'http://127.0.0.1:{PORT}'
NONCE = secrets.token_urlsafe(32)
CONNECT_LOCK = threading.Lock()


def extract_token(value):
    value = value.strip()
    if 'webToken=' in value:
        value = value.split('webToken=', 1)[1].split(';', 1)[0].strip()
    if not value or len(value) > 16000 or any(c.isspace() for c in value):
        raise ValueError('Paste only the webToken cookie value or its Cookie header.')
    return value


async def validate(token):
    service = WebtopService()
    client = await service._build_client()
    try:
        client._http.cookies.set('webToken', token, domain=client._http.base_url.host)
        client._session = WebtopSession(token=token)
        service._client = client
        await service._load_student_data()
        return service.student_name
    finally:
        await client.close()


def page(message='', pair_code=''):
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<title>Reconnect WEBTOP bots</title>
<style>body{{font:18px system-ui;max-width:760px;margin:45px auto;padding:20px;color:#172436;background:#f5f7fb}}main{{background:white;padding:30px;border-radius:16px}}li{{margin:14px 0}}input{{width:95%;padding:12px}}button{{margin-top:20px;padding:12px 25px;background:#164e87;color:white;border:0;border-radius:7px}}</style>
<main><h1>Reconnect your school bots</h1>
<p>Your website sign-in works. This transfers its existing session to the Telegram and WhatsApp school bots on this PC.</p>
<ol><li>In your signed-in WEBTOP tab, press <b>F12</b> to open Developer Tools.</li>
<li>Open <b>Application</b> (it may be under the &raquo; menu), then <b>Storage &rarr; Cookies</b>.</li>
<li>Select the WEBTOP / smartschool site. Find <b>webToken</b> and copy its <b>Value</b>.</li>
<li>Paste it below. If the cookie is not listed, use <b>Network</b>, refresh WEBTOP, select a school-data request and copy <b>Request Headers &rarr; Cookie</b>.</li></ol>
<p>The value stays on this PC and is encrypted for your Windows account. Do not paste it into chat. This does not extend the session's expiry.</p>
<form method="post" action="/connect" autocomplete="off">
<input type="hidden" name="nonce" value="{NONCE}">
<label for="token">WEBTOP session value</label><br><input type="password" name="token" id="token" required autocomplete="off" maxlength="20000">
<br><button>Validate and reconnect</button></form><p role="status">{html.escape(message)}</p>
<hr><h2>Automatic cookie transfer with Chrome</h2>
<p>Install the local WEBTOP Session Helper in Chrome once. It transfers only WEBTOP's webToken to this PC after normal website sign-in. CAPTCHA still needs you.</p>
<p>In <b>chrome://extensions</b>, enable <b>Developer mode</b>, choose <b>Load unpacked</b>, and select the <b>chrome-session-helper</b> folder in this project.</p>
<form method="post" action="/pair"><input type="hidden" name="nonce" value="{NONCE}"><button>Show local pairing code</button></form>
<p>Copy the code into the extension popup and click <b>Pair and sync</b>. Keep the code on this PC.</p>
<p><code style="overflow-wrap:anywhere">{html.escape(pair_code)}</code></p></main></html>'''


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        pass

    def reply(self, status, message='', pair_code=''):
        body = page(message, pair_code).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        # Chromium sends Origin: null for form POSTs under no-referrer.
        # Keep the origin on our same-origin form so its CSRF check can pass.
        self.send_header('Referrer-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def extension_reply(self, status, message):
        body = json.dumps({'message': message}).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if self.headers.get('Origin') == EXTENSION_ORIGIN:
            self.send_header('Access-Control-Allow-Origin', EXTENSION_ORIGIN)
            self.send_header('Vary', 'Origin')
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if (self.path != '/extension-connect' or self.headers.get('Host') != f'127.0.0.1:{PORT}'
                or self.headers.get('Origin') != EXTENSION_ORIGIN):
            self.send_error(403)
            return
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', EXTENSION_ORIGIN)
        self.send_header('Access-Control-Allow-Methods', 'POST')
        self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
        self.end_headers()

    def do_GET(self):
        if self.headers.get('Host') != f'127.0.0.1:{PORT}' or self.path != '/':
            self.send_error(404)
            return
        self.reply(200)

    def do_POST(self):
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 25000:
                raise ValueError('Invalid form size.')
            # Consume a bounded body before replying, so Windows does not reset
            # the connection while the browser is still sending its form.
            submitted = self.rfile.read(size)
            if self.path == '/extension-connect':
                if (self.headers.get('Host') != f'127.0.0.1:{PORT}' or not
                        authorized(self.headers.get('Origin'), self.headers.get('Authorization'))):
                    self.extension_reply(403, 'Pair this extension with the local page first.')
                    return
                token = extract_token(json.loads(submitted)['token'])
                with CONNECT_LOCK:
                    asyncio.run(validate(token))
                    save_session(token)
                self.extension_reply(200, 'Session validated and transferred to both school bots.')
                return
            if (self.path not in ('/connect', '/pair') or self.headers.get('Host') != f'127.0.0.1:{PORT}'
                    or self.headers.get('Origin') != ORIGIN):
                self.send_error(403)
                return
            fields = parse_qs(submitted.decode('utf-8'))
            if not secrets.compare_digest(fields.get('nonce', [''])[0], NONCE):
                self.reply(403, 'This form has expired. Reload this page and paste the session value again.')
                return
            if self.path == '/pair':
                with CONNECT_LOCK:
                    code = pairing_code()
                self.reply(200, 'Paste this pairing code only into your local WEBTOP Session Helper extension.', code)
                return
            token = extract_token(fields.get('token', [''])[0])
            with CONNECT_LOCK:
                name = asyncio.run(validate(token))
                save_session(token)
        except Exception:
            if self.path == '/extension-connect':
                self.extension_reply(400, 'WEBTOP did not accept this browser session. Sign in to WEBTOP normally and try sync again.')
                return
            self.reply(400, 'The session could not be validated. Check that you copied the webToken value from your current signed-in WEBTOP tab.')
            return
        self.reply(200, f'Connected successfully for {name}. Both bots can now use this session. You can close this page.')


if __name__ == '__main__':
    logging.disable(logging.CRITICAL)
    ThreadingHTTPServer(('127.0.0.1', PORT), Handler).serve_forever()
