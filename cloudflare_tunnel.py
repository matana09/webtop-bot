"""Manage a free Cloudflare Quick Tunnel for the local signature canvas."""
import ctypes
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parent
_EXE = _ROOT / "tools" / "cloudflared.exe"
_PID_FILE = _ROOT / "cloudflared.pid"
_LOG_FILE = _ROOT / "logs" / "cloudflared.log"
_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _terminate_stale_process() -> None:
    """Stop only a recorded process whose image is this project's executable."""
    try:
        pid = int(_PID_FILE.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return

    if os.name != "nt":
        _PID_FILE.unlink(missing_ok=True)
        return

    process_query = 0x1000
    process_terminate = 0x0001
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(process_query | process_terminate, False, pid)
    if not handle:
        _PID_FILE.unlink(missing_ok=True)
        return
    try:
        size = ctypes.c_ulong(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            try:
                actual = Path(buffer.value).resolve()
                expected = _EXE.resolve()
            except OSError:
                return
            if actual == expected:
                logger.info("Stopping stale Cloudflare tunnel process %s", pid)
                kernel32.TerminateProcess(handle, 0)
    finally:
        kernel32.CloseHandle(handle)
        _PID_FILE.unlink(missing_ok=True)


class QuickTunnel:
    """Keep a Quick Tunnel alive and publish its current random HTTPS URL."""

    def __init__(self, origin_url: str, on_url: Callable[[str], None]):
        self.origin_url = origin_url
        self.on_url = on_url
        self.public_url = ""
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._supervise,
            name="cloudflare-quick-tunnel",
            daemon=True,
        )

    def start(self, timeout: float = 55) -> str:
        if not _EXE.is_file():
            raise RuntimeError(f"cloudflared is missing: {_EXE}")
        _terminate_stale_process()
        self._thread.start()
        if timeout > 0 and not self._ready.wait(timeout):
            logger.warning("Cloudflare is still connecting; supervisor will keep retrying")
        return self.public_url

    def _spawn(self) -> subprocess.Popen:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            [
                str(_EXE),
                "tunnel",
                "--no-autoupdate",
                "--url",
                self.origin_url,
                "--loglevel",
                "info",
            ],
            cwd=_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=flags,
        )
        with self._lock:
            self._process = process
        _PID_FILE.write_text(str(process.pid), encoding="ascii")
        return process

    def _supervise(self) -> None:
        _LOG_FILE.parent.mkdir(exist_ok=True)
        while not self._stop.is_set():
            try:
                process = self._spawn()
            except Exception:
                logger.exception("Could not start Cloudflare Quick Tunnel")
                if self._stop.wait(5):
                    break
                continue

            with _LOG_FILE.open("a", encoding="utf-8") as log_file:
                for line in process.stdout or ():
                    log_file.write(line)
                    log_file.flush()
                    match = _URL_PATTERN.search(line)
                    if match and match.group(0) != self.public_url:
                        self.public_url = match.group(0)
                        self.on_url(self.public_url)
                        self._ready.set()
                        logger.info("Cloudflare Quick Tunnel ready")
                    if self._stop.is_set():
                        break

            with self._lock:
                self._process = None
            if self._stop.is_set():
                break
            self.public_url = ""
            self.on_url("")
            logger.warning("Cloudflare Quick Tunnel stopped; restarting in 5 seconds")
            if self._stop.wait(5):
                break

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            process = self._process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if self._thread.is_alive():
            self._thread.join(timeout=7)
        if process and _PID_FILE.exists():
            try:
                recorded_pid = int(_PID_FILE.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                recorded_pid = None
            if recorded_pid == process.pid:
                _PID_FILE.unlink(missing_ok=True)


def start_quick_tunnel(origin_url: str, on_url: Callable[[str], None]) -> QuickTunnel:
    tunnel = QuickTunnel(origin_url, on_url)
    tunnel.start(timeout=0)
    return tunnel
