import asyncio
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from telegram import InputFile
from telegram.request import HTTPXRequest
from telegram.error import BadRequest, NetworkError, RetryAfter, TimedOut
from telegram.ext import Application, ExtBot

from resilience import ResilientBot, SessionExpired
from webtop_service import PatchedWebtopClient, WebtopService


def response(code=200, **kwargs):
    return httpx.Response(code, request=httpx.Request("POST", "https://example.test/api"), **kwargs)


def status_error(code, **kwargs):
    try:
        response(code, **kwargs).raise_for_status()
    except httpx.HTTPStatusError as exc:
        return exc


def caused(exc, cause):
    exc.__cause__ = cause
    return exc


class RetryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sleep_patch = patch("resilience.asyncio.sleep", new_callable=AsyncMock)
        self.sleep = self.sleep_patch.start()
        self.addCleanup(self.sleep_patch.stop)

    async def test_all_feature_reads_recover_from_timeout(self):
        for name, client_method, args in (
            ("get_schedule", "request", ()),
            ("get_homework", "request", ()),
            ("get_notifications", "get_preview_unread_notifications", ()),
            ("get_messages", "get_messages_inbox", ()),
            ("get_message_details", "request", ("message-1",)),
            ("get_discipline_events", "request", ()),
            ("get_grades", "request", ()),
            ("get_raw_dashboard", "get_students", ()),
        ):
            with self.subTest(feature=name):
                service = WebtopService()
                payload = {"status": True, "data": {"messageData": {}}}
                success = response(json=payload) if client_method == "request" else payload
                request = AsyncMock(side_effect=[httpx.ReadTimeout("temporary"), success])
                service._ensure_client = AsyncMock(return_value=SimpleNamespace(**{client_method: request}))
                self.assertEqual(await getattr(service, name)(*args), payload)
                self.assertEqual(request.await_count, 2)

    async def test_read_stops_after_three_attempts(self):
        service = WebtopService()
        request = AsyncMock(side_effect=httpx.ReadTimeout("offline"))
        service._ensure_client = AsyncMock(return_value=SimpleNamespace(request=request))
        with self.assertRaises(httpx.ReadTimeout):
            await service.get_homework()
        self.assertEqual(request.await_count, 3)
        self.assertEqual([call.args[0] for call in self.sleep.await_args_list], [1.0, 2.0])

    async def test_session_refresh_rebuilds_request_with_new_student(self):
        service = WebtopService()
        expired = SimpleNamespace(request=AsyncMock(side_effect=status_error(401)), close=AsyncMock())
        fresh = SimpleNamespace(
            login=AsyncMock(), close=AsyncMock(),
            get_students=AsyncMock(return_value={"data": {"childrens": [{"id": "new-student"}]}}),
            request=AsyncMock(return_value=response(json={"status": True})),
        )
        service._client = expired
        service._login_time = time.monotonic()
        service._student_data = {"id": "old-student"}
        service._build_client = AsyncMock(return_value=fresh)
        self.assertEqual(await service.get_homework(), {"status": True})
        expired.close.assert_awaited_once()
        fresh.login.assert_awaited_once()
        self.assertEqual(fresh.request.await_args.kwargs["json"]["studentID"], "new-student")

    async def test_failed_dashboard_does_not_cache_partial_session(self):
        service = WebtopService()
        failed = SimpleNamespace(login=AsyncMock(), close=AsyncMock(),
                                 get_students=AsyncMock(side_effect=httpx.ConnectTimeout("offline")))
        service._build_client = AsyncMock(return_value=failed)
        with self.assertRaises(httpx.ConnectTimeout):
            await service._do_login()
        self.assertIsNone(service._client)
        self.assertEqual(service._login_time, 0)
        failed.close.assert_awaited_once()

    async def test_webtop_server_error_and_rate_limit_retry(self):
        for failure in (status_error(503), status_error(429, headers={"retry-after": "4"})):
            with self.subTest(failure=type(failure).__name__):
                service = WebtopService()
                request = AsyncMock(side_effect=[failure, response(json={"status": True})])
                service._ensure_client = AsyncMock(return_value=SimpleNamespace(request=request))
                await service.get_grades()
                self.assertEqual(request.await_count, 2)
        self.assertEqual(self.sleep.await_args.args[0], 4.0)

    async def test_permanent_webtop_errors_do_not_retry(self):
        for error in (status_error(400), status_error(404), ValueError("invalid data")):
            service = WebtopService()
            request = AsyncMock(side_effect=error)
            service._ensure_client = AsyncMock(return_value=SimpleNamespace(request=request))
            with self.assertRaises(type(error)):
                await service.get_homework()
            request.assert_awaited_once()

    async def test_attachment_retries_transport_but_not_missing_file(self):
        for failure, expected in ((httpx.ReadTimeout("offline"), 2), (FileNotFoundError("missing"), 1)):
            service = WebtopService()
            download = AsyncMock(side_effect=[failure, (b"file", "file.pdf")])
            service._download_message_file_once = download
            if expected == 2:
                self.assertEqual(await service.download_message_file({}), (b"file", "file.pdf"))
            else:
                with self.assertRaises(FileNotFoundError):
                    await service.download_message_file({})
            self.assertEqual(download.await_count, expected)

    async def test_signature_only_retries_confirmed_unsent_requests(self):
        for failure, attempts in ((httpx.ConnectTimeout("offline"), 2),
                                  (httpx.ReadTimeout("unknown result"), 1),
                                  (status_error(503), 1), (SessionExpired("login page"), 1)):
            service = WebtopService()
            request = AsyncMock(side_effect=[failure, response(json={"data": True})])
            client = SimpleNamespace(request=request, _session=SimpleNamespace(user_id="signer"))
            service._ensure_client = AsyncMock(return_value=client)
            if attempts == 2:
                await service.save_message_signature("message", "student", "signature", signer_id="signer-token")
            else:
                with self.assertRaises(type(failure)):
                    await service.save_message_signature("message", "student", "signature", signer_id="signer-token")
            self.assertEqual(request.await_count, attempts)

    async def test_cancellation_is_never_retried(self):
        service = WebtopService()
        request = AsyncMock(side_effect=asyncio.CancelledError())
        service._ensure_client = AsyncMock(return_value=SimpleNamespace(request=request))
        with self.assertRaises(asyncio.CancelledError):
            await service.get_homework()
        request.assert_awaited_once()

    async def test_telegram_safe_operations_retry_and_stop(self):
        bot = ResilientBot(token="123:test")
        for endpoint in ("editMessageText", "editMessageMedia", "deleteMessage", "answerCallbackQuery", "getMe"):
            with self.subTest(endpoint=endpoint), patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=[TimedOut(), True])) as post:
                self.assertTrue(await bot._do_post(endpoint, {}))
                self.assertEqual(post.await_count, 2)
        with patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=NetworkError("offline"))) as post:
            with self.assertRaises(NetworkError):
                await bot._do_post("editMessageText", {})
            self.assertEqual(post.await_count, 3)

    async def test_telegram_sends_do_not_duplicate_unknown_results(self):
        bot = ResilientBot(token="123:test")
        for endpoint in ("sendMessage", "sendPhoto", "sendDocument"):
            for failure in (TimedOut(), caused(TimedOut(), httpx.ReadTimeout("unknown")),
                            caused(NetworkError("write"), httpx.WriteError("unknown"))):
                with self.subTest(endpoint=endpoint), patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=failure)) as post:
                    with self.assertRaises(NetworkError):
                        await bot._do_post(endpoint, {})
                    post.assert_awaited_once()

    async def test_telegram_sends_retry_connect_failures_and_flood_limits(self):
        bot = ResilientBot(token="123:test")
        for failure in (caused(TimedOut(), httpx.ConnectTimeout("unsent")),
                        caused(NetworkError("unsent"), httpx.ConnectError("unsent")),
                        RetryAfter(2), RetryAfter(timedelta(seconds=3))):
            with patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=[failure, True])) as post:
                self.assertTrue(await bot._do_post("sendPhoto", {}))
                self.assertEqual(post.await_count, 2)

    async def test_telegram_permanent_errors_and_long_wait_are_not_retried(self):
        bot = ResilientBot(token="123:test")
        for failure in (BadRequest("invalid markup"), RetryAfter(120)):
            with patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=failure)) as post:
                with self.assertRaises(type(failure)):
                    await bot._do_post("sendMessage", {})
                post.assert_awaited_once()

    async def test_stale_callback_and_completed_edits_do_not_block_buttons(self):
        bot = ResilientBot(token="123:test")
        for endpoint, error in (("answerCallbackQuery", "Query is too old and query ID is invalid"),
                                ("editMessageText", "Message is not modified"),
                                ("deleteMessage", "Message to delete not found")):
            with patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=BadRequest(error))) as post:
                self.assertTrue(await bot._do_post(endpoint, {}))
                post.assert_awaited_once()

    async def test_polling_keeps_existing_retry_loop(self):
        bot = ResilientBot(token="123:test")
        with patch.object(ExtBot, "_do_post", new=AsyncMock(side_effect=TimedOut())) as post:
            with self.assertRaises(TimedOut):
                await bot._do_post("getUpdates", {})
            post.assert_awaited_once()

    async def test_retry_bot_is_compatible_with_application_builder(self):
        bot = ResilientBot(token="123:test")
        self.assertIs(Application.builder().bot(bot).build().bot, bot)

    async def test_real_telegram_upload_retry_preserves_photo_bytes(self):
        attempts = []
        async def transport(request):
            if request.url.path.endswith("/getMe"):
                return httpx.Response(200, json={"ok": True, "result": {
                    "id": 123, "is_bot": True, "first_name": "Test", "username": "testbot"}})
            body = await request.aread()
            attempts.append(body)
            if len(attempts) == 1:
                return httpx.Response(429, json={"ok": False, "error_code": 429,
                    "description": "Too Many Requests", "parameters": {"retry_after": 1}})
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": 1, "date": 0, "chat": {"id": 123, "type": "private"},
                "photo": [{"file_id": "photo", "file_unique_id": "unique", "width": 1, "height": 1}]}})
        request = HTTPXRequest(httpx_kwargs={"transport": httpx.MockTransport(transport)})
        async with ResilientBot(token="123:test", request=request) as bot:
            message = await bot.send_photo(123, InputFile(b"actual-photo-bytes", filename="test.jpg"))
        self.assertEqual(message.message_id, 1)
        self.assertEqual(len(attempts), 2)
        self.assertTrue(all(b"actual-photo-bytes" in body for body in attempts))

    async def test_tunnel_timeout_keeps_supervisor_alive(self):
        from cloudflare_tunnel import QuickTunnel
        tunnel = QuickTunnel("http://127.0.0.1:8765", Mock())
        tunnel._thread = Mock()
        tunnel._ready = Mock()
        tunnel._ready.wait.return_value = False
        with patch("cloudflare_tunnel._EXE", SimpleNamespace(is_file=lambda: True)), patch(
            "cloudflare_tunnel._terminate_stale_process"
        ):
            self.assertEqual(tunnel.start(timeout=1), "")
        tunnel._thread.start.assert_called_once()
        self.assertFalse(tunnel._stop.is_set())

    async def test_tunnel_startup_is_nonblocking(self):
        from cloudflare_tunnel import start_quick_tunnel
        with patch("cloudflare_tunnel.QuickTunnel") as factory:
            self.assertIs(start_quick_tunnel("http://127.0.0.1:8765", Mock()), factory.return_value)
            factory.return_value.start.assert_called_once_with(timeout=0)

    async def test_exhausted_callback_error_still_sends_recovery_navigation(self):
        import bot as bot_module
        from telegram import CallbackQuery, Chat, Message, Update, User
        user = User(123, "Test", False)
        message = Message(1, __import__("datetime").datetime.now(), Chat(123, "private"))
        query = CallbackQuery("query", user, "instance", message=message, data="homework:0:1")
        query.set_bot(SimpleNamespace(answer_callback_query=AsyncMock(side_effect=TimedOut())))
        context = SimpleNamespace(error=RuntimeError("exhausted"), bot=SimpleNamespace(send_message=AsyncMock()))
        with patch.object(bot_module, "is_authorized", return_value=True):
            await bot_module.error_handler(Update(1, callback_query=query), context)
        context.bot.send_message.assert_awaited_once()
        markup = context.bot.send_message.await_args.kwargs["reply_markup"]
        self.assertEqual(markup.inline_keyboard[0][0].callback_data, "homework:0:1")
        self.assertEqual(markup.inline_keyboard[1][0].callback_data, "back")

    async def test_typed_http_errors_survive_client_transport(self):
        client = PatchedWebtopClient(username="test", password="test", auto_login=True)
        await client._http.aclose()
        client._http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(
            lambda request: httpx.Response(503, request=request)))
        client.ensure_logged_in = AsyncMock()
        try:
            with self.assertRaises(httpx.HTTPStatusError):
                await client.request("POST", "/api")
        finally:
            await client.close()


if __name__ == "__main__":
    unittest.main()
