import unittest
import json
import io
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from PIL import Image

import notifier
from webtop_service import WebtopService
from handlers.messages import _edit_or_send, _show_one_message
from handlers.start import _show_start_screen
from message_attachment import attachment_payload


class MessageAttachmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.summary = {"messageId": "message-1", "subject": "אישור צילום כללי"}
        self.file_info = {
            "fileName": "photo-approval.docx",
            "fileUrl": "https://webtopserver.smartschool.co.il/server/api/stream/GetFile?token=x",
        }
        self.query = SimpleNamespace(
            message=SimpleNamespace(chat_id=123, message_id=10, text="loading"),
            edit_message_text=AsyncMock(),
        )
        self.context = SimpleNamespace(
            bot=SimpleNamespace(
                send_message=AsyncMock(),
                send_document=AsyncMock(),
                send_photo=AsyncMock(),
                delete_message=AsyncMock(),
            )
        )

    async def test_document_navigation_sends_new_text_instead_of_editing_document(self):
        self.query.message.text = None

        await _edit_or_send(self.query, self.context, "message list")

        self.query.edit_message_text.assert_not_awaited()
        self.context.bot.send_message.assert_awaited_once_with(
            chat_id=123,
            text="message list",
        )

    async def test_main_button_on_document_sends_a_new_main_screen(self):
        self.query.message.text = None
        self.query.message.photo = None
        self.query.answer = AsyncMock()
        update = SimpleNamespace(message=None, callback_query=self.query)
        with patch(
            "handlers.start._today_schedule_text",
            new=AsyncMock(return_value="today"),
        ):
            await _show_start_screen(update, self.context)

        self.query.edit_message_text.assert_not_awaited()
        self.context.bot.send_message.assert_awaited_once()
        self.assertEqual(
            self.context.bot.send_message.await_args.kwargs["chat_id"], 123
        )

    async def test_opening_message_sends_its_attachment_with_original_name(self):
        detail = {
            "data": {
                "messageData": {"filesList": [self.file_info]},
                "signature": None,
            }
        }
        with (
            patch("handlers.messages.messages_for_month", return_value=[self.summary]),
            patch("handlers.messages.format_message_detail", return_value="message body"),
            patch("handlers.messages.webtop.get_messages", new=AsyncMock(return_value={})),
            patch(
                "handlers.messages.webtop.get_message_details",
                new=AsyncMock(return_value=detail),
            ),
            patch(
                "handlers.messages.webtop.download_message_file",
                new=AsyncMock(return_value=(b"document bytes", "photo-approval.docx")),
            ),
        ):
            await _show_one_message(self.query, self.context, 0, 0)

        self.context.bot.send_document.assert_awaited_once()
        call = self.context.bot.send_document.await_args
        self.assertEqual(call.kwargs["chat_id"], 123)
        self.assertEqual(call.kwargs["document"].filename, "photo-approval.docx")
        self.assertIsNotNone(call.kwargs["reply_markup"])
        self.assertEqual(call.kwargs["caption"], "message body")
        self.context.bot.send_message.assert_not_awaited()
        self.context.bot.delete_message.assert_awaited_once_with(chat_id=123, message_id=10)

    async def test_unavailable_webtop_attachment_shows_warning_not_fake_file(self):
        detail = {
            "data": {
                "messageData": {"filesList": [self.file_info]},
                "signature": None,
            }
        }
        with (
            patch("handlers.messages.messages_for_month", return_value=[self.summary]),
            patch("handlers.messages.format_message_detail", return_value="message body"),
            patch("handlers.messages.webtop.get_messages", new=AsyncMock(return_value={})),
            patch(
                "handlers.messages.webtop.get_message_details",
                new=AsyncMock(return_value=detail),
            ),
            patch(
                "handlers.messages.webtop.download_message_file",
                new=AsyncMock(side_effect=FileNotFoundError("unavailable")),
            ),
        ):
            await _show_one_message(self.query, self.context, 0, 0)

        self.context.bot.send_document.assert_not_awaited()
        self.context.bot.send_message.assert_awaited_once()
        warning = self.context.bot.send_message.await_args.kwargs
        self.assertIn("photo-approval.docx", warning["text"])
        self.assertIn("לא ניתן להוריד כרגע", warning["text"])
        self.assertNotIn("אינו קיים", warning["text"])
        self.assertIsNotNone(warning["reply_markup"])

    async def test_new_message_notification_forwards_its_attachment(self):
        today = date.today().isoformat()
        summary = {
            "messageId": "message-2",
            "subject": "new message",
            "sendingDate": f"{today}T12:00:00",
        }
        detail = {
            "data": {
                "messageData": {
                    "filesList": [self.file_info],
                    "messageContent": "message body",
                }
            }
        }
        bot = SimpleNamespace(send_message=AsyncMock(), send_document=AsyncMock())
        context = SimpleNamespace(bot=bot)
        initial_state = {
            "initialized": True,
            "discipline": [],
            "homework": [],
            "messages": [],
        }

        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123]),
            patch.object(notifier, "_load", return_value=initial_state),
            patch.object(notifier, "_save"),
            patch.object(notifier.asyncio, "sleep", new=AsyncMock()),
            patch.object(
                notifier.webtop,
                "get_discipline_events",
                new=AsyncMock(return_value={"status": True, "data": {}}),
            ),
            patch.object(
                notifier.webtop,
                "get_homework",
                new=AsyncMock(return_value={"status": True, "data": []}),
            ),
            patch.object(
                notifier.webtop,
                "get_messages",
                new=AsyncMock(return_value={"data": [summary]}),
            ),
            patch.object(
                notifier.webtop,
                "get_message_details",
                new=AsyncMock(return_value=detail),
            ),
            patch.object(
                notifier.webtop,
                "download_message_file",
                new=AsyncMock(return_value=(b"document bytes", "photo-approval.docx")),
            ),
        ):
            await notifier.check_notifications(context)

        bot.send_document.assert_awaited_once()
        document_call = bot.send_document.await_args.kwargs
        self.assertEqual(document_call["chat_id"], 123)
        self.assertEqual(document_call["document"].filename, "photo-approval.docx")
        self.assertIn("message body", document_call["caption"])
        bot.send_message.assert_not_awaited()

    async def test_new_message_is_left_pending_when_attachment_check_fails(self):
        today = date.today().isoformat()
        summary = {
            "messageId": "message-pending",
            "subject": "pending message",
            "sendingDate": f"{today}T12:00:00",
        }
        state = {
            "initialized": True,
            "discipline": [],
            "homework": [],
            "messages": [],
        }
        bot = SimpleNamespace(send_message=AsyncMock(), send_document=AsyncMock())
        context = SimpleNamespace(bot=bot)

        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123]),
            patch.object(notifier, "_load", return_value=state),
            patch.object(notifier, "_save") as save,
            patch.object(notifier.asyncio, "sleep", new=AsyncMock()),
            patch.object(
                notifier.webtop,
                "get_discipline_events",
                new=AsyncMock(return_value={"status": True, "data": {}}),
            ),
            patch.object(
                notifier.webtop,
                "get_homework",
                new=AsyncMock(return_value={"status": True, "data": []}),
            ),
            patch.object(
                notifier.webtop,
                "get_messages",
                new=AsyncMock(return_value={"data": [summary]}),
            ),
            patch.object(
                notifier.webtop,
                "get_message_details",
                new=AsyncMock(side_effect=RuntimeError("temporary")),
            ),
        ):
            await notifier.check_notifications(context)

        saved_state = save.call_args.args[0]
        self.assertEqual(saved_state["messages"], [])
        bot.send_message.assert_not_awaited()

    async def test_attachment_download_retries_after_refreshing_session(self):
        service = WebtopService()
        service._download_message_file_once = AsyncMock(
            side_effect=[RuntimeError("expired session"), (b"valid", "file.pdf")]
        )
        service.reset = AsyncMock()

        result = await service.download_message_file(self.file_info)

        self.assertEqual(result, (b"valid", "file.pdf"))
        service.reset.assert_awaited_once()
        self.assertEqual(service._download_message_file_once.await_count, 2)

    async def test_inbox_details_produce_a_downloadable_file_token(self):
        def respond(request):
            if request.method == "POST":
                body = json.loads(request.content)
                token = "inbox" if body.get("IsInbox") is True else "wrong-storage"
                return httpx.Response(200, json={
                    "status": True,
                    "data": {"messageData": {"filesList": [{
                        "fileName": "parents-summary.docx",
                        "fileUrl": f"https://webtopserver.smartschool.co.il/server/api/stream/GetFile?token={token}",
                    }]}},
                })
            content = b"PK actual document" if request.url.params["token"] == "inbox" else b"1"
            return httpx.Response(200, content=content)

        async with httpx.AsyncClient(
            base_url="https://webtopserver.smartschool.co.il",
            transport=httpx.MockTransport(respond),
        ) as http:
            service = WebtopService()
            service._ensure_client = AsyncMock(return_value=SimpleNamespace(
                _http=http, request=http.request
            ))
            detail = await service.get_message_details("message-1")
            file_info = detail["data"]["messageData"]["filesList"][0]
            content, filename = await service.download_message_file(file_info)
        self.assertEqual(content, b"PK actual document")
        self.assertEqual(filename, "parents-summary.docx")

    async def test_failed_attachment_retries_after_restart_without_duplicate_text_or_files(self):
        first = {**self.file_info, "id": 1}
        second = {**self.file_info, "id": 2, "fileName": "second.pdf", "fileUrl": "https://example/second"}
        detail = {"data": {"messageData": {"filesList": [first, second]}}}
        state = {"messages": [], "pending_messages": {
            "pending-key": {"summary": self.summary, "chats": {}}
        }}
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)),
            send_document=AsyncMock(),
        )
        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123]),
            patch.object(notifier, "_save"),
            patch.object(notifier.asyncio, "sleep", new=AsyncMock()),
            patch.object(notifier.webtop, "get_message_details", new=AsyncMock(return_value=detail)),
            patch.object(notifier.webtop, "download_message_file", new=AsyncMock(
                side_effect=[(b"first", "first.docx"), RuntimeError("temporary"), (b"second", "second.pdf")]
            )) as download,
        ):
            await notifier._deliver_pending_messages(bot, state)
            self.assertEqual(state["messages"], [])
            self.assertIn("pending-key", state["pending_messages"])
            sent_text_count = bot.send_message.await_count
            # Persist/reload and obtain a fresh download URL, as on a later poll.
            state = json.loads(json.dumps(state))
            second["fileUrl"] = "https://example/refreshed-token"
            await notifier._deliver_pending_messages(bot, state)

        self.assertEqual(bot.send_message.await_count, sent_text_count)
        self.assertEqual(bot.send_document.await_count, 2)
        self.assertEqual(download.await_count, 3)
        self.assertEqual(state["pending_messages"], {})
        self.assertEqual(state["messages"], ["pending-key"])

    async def test_telegram_failure_is_retried_only_for_the_affected_recipient(self):
        state = {"messages": [], "pending_messages": {
            "pending-key": {"summary": self.summary, "chats": {}}
        }}
        detail = {"data": {"messageData": {"filesList": [self.file_info]}}}
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)),
            send_document=AsyncMock(side_effect=[None, RuntimeError("telegram timeout"), None]),
        )
        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123, 456]),
            patch.object(notifier, "_save"),
            patch.object(notifier.asyncio, "sleep", new=AsyncMock()),
            patch.object(notifier.webtop, "get_message_details", new=AsyncMock(return_value=detail)),
            patch.object(notifier.webtop, "download_message_file", new=AsyncMock(return_value=(b"file", "file.docx"))),
        ):
            await notifier._deliver_pending_messages(bot, state)
            await notifier._deliver_pending_messages(bot, state)
        self.assertEqual(
            [call.kwargs["chat_id"] for call in bot.send_document.await_args_list],
            [123, 456, 456],
        )
        self.assertEqual(state["pending_messages"], {})

    async def test_long_caption_retry_resumes_text_without_resending_document(self):
        state = {"messages": [], "pending_messages": {
            "pending-key": {"summary": self.summary, "chats": {}}
        }}
        detail = {"data": {"messageData": {"filesList": [self.file_info]}}}
        text = "<b>Title</b>\n" + "Long message &amp; details " * 250
        bot = SimpleNamespace(
            send_document=AsyncMock(),
            send_message=AsyncMock(side_effect=[RuntimeError("temporary"), None, None]),
        )
        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123]),
            patch.object(notifier, "_save"),
            patch.object(notifier, "_fmt_message", return_value=text),
            patch.object(notifier.webtop, "get_message_details", new=AsyncMock(return_value=detail)),
            patch.object(notifier.webtop, "download_message_file", new=AsyncMock(return_value=(b"file", "file.docx"))),
        ):
            await notifier._deliver_pending_messages(bot, state)
            self.assertIn("pending-key", state["pending_messages"])
            state = json.loads(json.dumps(state))
            await notifier._deliver_pending_messages(bot, state)
        bot.send_document.assert_awaited_once()
        self.assertEqual(state["pending_messages"], {})
        delivered = [bot.send_document.await_args.kwargs["caption"]]
        delivered += [call.kwargs["text"] for call in bot.send_message.await_args_list[1:]]
        self.assertEqual(" ".join(" ".join(delivered).split()), "Title " + ("Long message & details " * 250).strip())

    async def test_existing_pending_delivery_does_not_repeat_its_text(self):
        state = {"messages": [], "pending_messages": {
            "pending-key": {"summary": self.summary, "chats": {
                "123": {"text_parts": 1, "files": []}
            }}
        }}
        detail = {"data": {"messageData": {"filesList": [self.file_info]}}}
        with (
            patch.object(notifier, "ALLOWED_CHAT_IDS", [123]),
            patch.object(notifier, "_save"),
            patch.object(notifier.webtop, "get_message_details", new=AsyncMock(return_value=detail)),
            patch.object(notifier.webtop, "download_message_file", new=AsyncMock(return_value=(b"file", "file.docx"))),
        ):
            await notifier._deliver_pending_messages(self.context.bot, state)
        self.context.bot.send_message.assert_not_awaited()
        self.context.bot.send_document.assert_awaited_once()
        self.assertEqual(state["pending_messages"], {})


class AttachmentLayoutTests(unittest.TestCase):
    def test_document_preserves_original_bytes_and_html_caption(self):
        text = "<b>Parents summary</b>\nMessage &amp; details"
        method, payload, continuation = attachment_payload(b"original", "summary.docx", text)
        self.assertEqual(method, "send_document")
        self.assertEqual(payload["document"].input_file_content, b"original")
        self.assertEqual(payload["caption"], text)
        self.assertEqual(payload["parse_mode"], "HTML")
        self.assertEqual(continuation, [])

    def test_long_document_text_respects_utf16_limits_and_keeps_all_content(self):
        text = "😀" * 3100
        method, payload, continuation = attachment_payload(b"original", "summary.pdf", text)
        parts = [payload["caption"], *continuation]
        self.assertEqual("".join(parts), text)
        self.assertLessEqual(len(parts[0].encode("utf-16-le")) // 2, 1024)
        self.assertTrue(all(len(part.encode("utf-16-le")) // 2 <= 3900 for part in parts[1:]))
        self.assertNotIn("parse_mode", payload)

    def test_photo_renders_heading_above_image_and_keeps_body_in_caption(self):
        content = io.BytesIO()
        Image.new("RGB", (300, 200), "red").save(content, format="PNG")
        method, payload, continuation = attachment_payload(
            content.getvalue(), "photo.png", "<b>Parents summary</b>\nMessage body"
        )
        self.assertEqual(method, "send_photo")
        self.assertEqual(payload["caption"], "Message body")
        self.assertEqual(continuation, [])
        with Image.open(io.BytesIO(payload["photo"].input_file_content)) as card:
            self.assertEqual(card.width, 1080)
            self.assertGreater(card.height, 200)
            self.assertGreater(card.getpixel((540, 200))[0], 240)


if __name__ == "__main__":
    unittest.main()
