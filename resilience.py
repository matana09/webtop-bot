"""Bounded retries at request boundaries, never by replaying a whole handler."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import wraps

import httpx
from telegram.error import BadRequest, NetworkError, RetryAfter
from telegram.ext import ExtBot

logger = logging.getLogger(__name__)
ATTEMPTS = 3
MAX_RETRY_AFTER = 30.0


class SessionExpired(RuntimeError):
    """A Webtop response contains a login page instead of requested data."""


def exception_chain(exc):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def not_submitted(exc):
    return any(isinstance(item, (httpx.ConnectError, httpx.ConnectTimeout,
                                httpx.PoolTimeout)) for item in exception_chain(exc))


def webtop_failure(exc):
    for item in exception_chain(exc):
        if isinstance(item, httpx.HTTPStatusError):
            code = item.response.status_code
            if code in (401, 403):
                return "auth", None
            if code == 429:
                value = item.response.headers.get("retry-after", "1")
                try:
                    delay = max(0.0, float(value))
                except ValueError:
                    try:
                        delay = max(0.0, (parsedate_to_datetime(value)
                                          - datetime.now(timezone.utc)).total_seconds())
                    except (TypeError, ValueError, OverflowError):
                        delay = 1.0
                return "rate", delay
            if code in (408, 500, 502, 503, 504):
                return "temporary", None
        if isinstance(item, SessionExpired) or (
            isinstance(item, RuntimeError) and str(item).lower() == "expired session"
        ):
            return "auth", None
        if isinstance(item, (httpx.TimeoutException, httpx.NetworkError,
                             httpx.RemoteProtocolError, httpx.ProxyError)):
            return "temporary", None
    return None, None


def service_retry(*, read_only=True):
    """Recreate the service operation and its client/payload on each attempt."""
    def decorate(func):
        @wraps(func)
        async def wrapped(self, *args, **kwargs):
            refreshed = False
            for attempt in range(ATTEMPTS):
                try:
                    return await func(self, *args, **kwargs)
                except Exception as exc:
                    kind, delay = webtop_failure(exc)
                    if kind is None or attempt == ATTEMPTS - 1:
                        raise
                    if not read_only and kind == "temporary" and not not_submitted(exc):
                        raise
                    if kind == "auth":
                        if not read_only and not any(
                            isinstance(item, httpx.HTTPStatusError)
                            and item.response.status_code in (401, 403)
                            for item in exception_chain(exc)
                        ):
                            raise
                        if refreshed:
                            raise
                        await self.reset()
                        refreshed = True
                    delay = delay if delay is not None else float(2 ** attempt)
                    if delay > MAX_RETRY_AFTER:
                        raise
                    logger.warning("Retrying Webtop %s (%s), attempt %s/%s in %.1fs",
                                   func.__name__, kind, attempt + 2, ATTEMPTS, delay)
                    await asyncio.sleep(delay)
        return wrapped
    return decorate


class ResilientBot(ExtBot):
    """Apply one retry policy to every button, command and background job."""

    async def _do_post(self, endpoint, data, **kwargs):
        # getUpdates already has PTB's long-running polling retry loop.
        if endpoint == "getUpdates":
            return await super()._do_post(endpoint, data, **kwargs)
        safe_to_repeat = endpoint.startswith(("get", "edit", "delete", "answer"))
        for attempt in range(ATTEMPTS):
            try:
                return await super()._do_post(endpoint, data, **kwargs)
            except BadRequest as exc:
                text = str(exc).lower()
                if endpoint.startswith("edit") and "message is not modified" in text:
                    return True
                if endpoint.startswith("delete") and "message to delete not found" in text:
                    return True
                if endpoint == "answerCallbackQuery" and (
                    "query is too old" in text or "query id is invalid" in text
                ):
                    # A stale acknowledgement must not stop the actual button action.
                    return True
                raise
            except RetryAfter as exc:
                delay = exc.retry_after
                delay = delay.total_seconds() if isinstance(delay, timedelta) else float(delay)
                delay = max(0.0, delay) + 0.1
                if attempt == ATTEMPTS - 1 or delay > MAX_RETRY_AFTER:
                    raise
            except NetworkError as exc:
                if attempt == ATTEMPTS - 1 or not (safe_to_repeat or not_submitted(exc)):
                    raise
                delay = float(2 ** attempt)
            logger.warning("Retrying Telegram %s, attempt %s/%s in %.1fs",
                           endpoint, attempt + 2, ATTEMPTS, delay)
            await asyncio.sleep(delay)
