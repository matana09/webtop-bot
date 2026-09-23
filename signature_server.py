"""Loopback-only HTTP server for the locally hosted signature canvas."""
import asyncio
import json
import logging
import mimetypes
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from config import SIGNATURE_HOST, SIGNATURE_PORT
from handlers.signatures import receive_canvas_signature

logger = logging.getLogger(__name__)
_MAX_BODY = 512 * 1024
_RATE_MAX = 30
_RATE_WINDOW = 60.0
_ASSET_ROOT = Path(__file__).resolve().parent / "signature-mini-app" / "dist"
_post_times: deque[float] = deque()
_post_lock = threading.Lock()


def _post_rate_limited() -> bool:
    now = time.monotonic()
    with _post_lock:
        while _post_times and now - _post_times[0] > _RATE_WINDOW:
            _post_times.popleft()
        if len(_post_times) >= _RATE_MAX:
            return True
        _post_times.append(now)
        return False


class _SignatureHandler(BaseHTTPRequestHandler):
    server_version = "WebtopSignature"
    sys_version = ""

    def log_message(self, format, *args):
        logger.debug("Signature HTTP: " + format, *args)

    def _headers(self, status: int, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' https://telegram.org; "
            "style-src 'self'; connect-src 'self'; img-src 'self' data:; "
            "frame-ancestors https://web.telegram.org https://*.telegram.org",
        )

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            self._json(200, {"ok": True})
            return
        asset = {"/": "index.html", "/index.html": "index.html"}.get(path, path.lstrip("/"))
        if asset not in {"index.html", "styles.css", "app.js"}:
            self._json(404, {"ok": False})
            return
        file_path = _ASSET_ROOT / asset
        try:
            body = file_path.read_bytes()
        except OSError:
            self._json(404, {"ok": False})
            return
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type == "application/javascript":
            content_type += "; charset=utf-8"
        self._headers(200, content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if urlsplit(self.path).path != "/api/signature":
            self._json(404, {"ok": False})
            return
        if _post_rate_limited():
            self._json(429, {"ok": False, "error": "יותר מדי בקשות"})
            return
        if not self.headers.get("Content-Type", "").lower().startswith("application/json"):
            self._json(415, {"ok": False, "error": "סוג בקשה לא נתמך"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if not 1 <= length <= _MAX_BODY:
            self._json(413, {"ok": False, "error": "הבקשה גדולה מדי"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
            future = asyncio.run_coroutine_threadsafe(
                receive_canvas_signature(
                    self.server.application,
                    str(payload.get("token") or ""),
                    payload.get("strokes"),
                    str(payload.get("initData") or ""),
                ),
                self.server.event_loop,
            )
            future.result(timeout=25)
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        except Exception:
            logger.exception("Signature canvas submission failed")
            self._json(500, {"ok": False, "error": "שליחת החתימה נכשלה"})
            return
        self._json(200, {"ok": True})


class SignatureServer:
    def __init__(self, application, event_loop):
        self._server = ThreadingHTTPServer((SIGNATURE_HOST, SIGNATURE_PORT), _SignatureHandler)
        self._server.daemon_threads = True
        self._server.application = application
        self._server.event_loop = event_loop
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="signature-http",
            daemon=True,
        )

    def start(self) -> None:
        self._thread.start()
        logger.info("Signature canvas listening on http://%s:%s", SIGNATURE_HOST, SIGNATURE_PORT)

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def start_signature_server(application, event_loop) -> SignatureServer:
    server = SignatureServer(application, event_loop)
    server.start()
    return server
