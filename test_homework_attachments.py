import unittest
import io
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

from formatters import format_homework_day
from handlers.homework import homework_handler
from handlers.homework_attachments import (
    homework_file_handler,
    homework_files_for_day,
    send_homework_attachments,
)
from notifier import _build_daily_summary_payload


def _jpeg_bytes():
    output = io.BytesIO()
    Image.new("RGB", (600, 400), "#c8794a").save(output, format="JPEG")
    return output.getvalue()


def _homework_data():
    first = {"fileName": "first.jpeg", "fileUrl": "https://example/first"}
    second = {"fileName": "worksheet.pdf", "fileUrl": "https://example/second"}
    return {
        "status": True,
        "data": [
            {
                "date": "2026-09-17T00:00:00",
                "dayIndex": 5,
                "hoursData": [
                    {
                        "scheduale": [
                            {
                                "subject_name": "כישורי חיים",
                                "descClass": "תרבות ישראל ומורשת",
                                "files": [first, second, first],
                            }
                        ]
                    }
                ],
            },
            {
                "date": "2026-09-18T00:00:00",
                "dayIndex": 6,
                "hoursData": [
                    {
                        "scheduale": [
                            {
                                "subject_name": "עברית",
                                "files": [
                                    {
                                        "fileName": "other.docx",
                                        "fileUrl": "https://example/other",
                                    }
                                ],
                            }
                        ]
                    }
                ],
            },
        ],
    }


class HomeworkAttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_download_prevents_freezing_an_incomplete_daily_summary(self):
        bot = SimpleNamespace(send_photo=AsyncMock(), send_document=AsyncMock(), send_message=AsyncMock())
        with patch('handlers.homework_attachments.webtop.download_message_file', AsyncMock(side_effect=OSError('offline'))):
            with self.assertRaisesRegex(RuntimeError, 'summary will retry'):
                await send_homework_attachments(bot, 123, _homework_data(), 0, 5,
                                                text='Daily summary', require_complete=True)
        bot.send_photo.assert_not_awaited()
        bot.send_document.assert_not_awaited()
        bot.send_message.assert_not_awaited()

    def test_homework_text_has_lesson_without_filename_placeholders(self):
        text = format_homework_day(_homework_data(), 5)

        self.assertIn("1. <b>כישורי חיים</b>", text)
        self.assertIn("נושא שיעור:</b> תרבות ישראל ומורשת", text)
        self.assertNotIn("first.jpeg", text)
        self.assertNotIn("מצורף למעלה", text)
        self.assertNotIn("<a href=", text)

    def test_files_for_day_returns_only_the_selected_day(self):
        files = homework_files_for_day(_homework_data(), day_index=5)

        self.assertEqual(
            [item["fileName"] for item in files],
            ["first.jpeg", "worksheet.pdf"],
        )

    async def test_day_is_one_photo_with_heading_images_and_lesson_caption(self):
        bot = SimpleNamespace(
            send_photo=AsyncMock(),
            send_document=AsyncMock(),
            send_message=AsyncMock(),
        )
        text = format_homework_day(_homework_data(), 5)
        with patch(
            "handlers.homework_attachments.webtop.download_message_file",
            new=AsyncMock(
                side_effect=[
                    (_jpeg_bytes(), "first.jpeg"),
                    (b"pdf bytes", "worksheet.pdf"),
                ]
            ),
        ):
            await send_homework_attachments(bot, 123, _homework_data(), 0, 5, text=text)

        bot.send_photo.assert_awaited_once()
        photo_call = bot.send_photo.await_args.kwargs
        self.assertEqual(photo_call["chat_id"], 123)
        self.assertIn("1. <b>כישורי חיים</b>", photo_call["caption"])
        self.assertNotIn("first.jpeg", photo_call["caption"])
        self.assertEqual(photo_call["parse_mode"], "HTML")
        card = photo_call["photo"].input_file_content
        image = Image.open(io.BytesIO(card))
        self.assertEqual(image.width, 1080)
        self.assertGreater(image.height, 400)
        button = photo_call["reply_markup"].inline_keyboard[0][0]
        self.assertEqual(button.callback_data, "hwfile:0:5:0")
        bot.send_document.assert_awaited_once()
        bot.send_message.assert_not_awaited()

    async def test_multiple_images_and_long_text_stay_in_one_photo_message(self):
        data = _homework_data()
        data["data"][0]["hoursData"][0]["scheduale"][0]["files"].append(
            {"fileName": "second.png", "fileUrl": "https://example/third"}
        )
        bot = SimpleNamespace(
            send_photo=AsyncMock(), send_document=AsyncMock(), send_message=AsyncMock()
        )
        text = "📋 <b>סיכום יום חמישי 17/09/2026</b>\n" + (
            "1. <b>תרבות ישראל ומורשת</b>\n   נושא שיעור: תרבות ישראל ומורשת\n"
            * 18
        )
        with patch(
            "handlers.homework_attachments.webtop.download_message_file",
            new=AsyncMock(side_effect=[
                (_jpeg_bytes(), "first.jpeg"),
                (b"pdf bytes", "worksheet.pdf"),
                (_jpeg_bytes(), "second.png"),
            ]),
        ):
            await send_homework_attachments(bot, 123, data, 0, 5, text=text)
        bot.send_photo.assert_awaited_once()
        sent = bot.send_photo.await_args.kwargs
        self.assertNotIn("caption", sent)
        self.assertEqual(
            [row[0].callback_data for row in sent["reply_markup"].inline_keyboard],
            ["hwfile:0:5:0", "hwfile:0:5:2"],
        )
        image = Image.open(io.BytesIO(sent["photo"].input_file_content))
        self.assertGreater(image.height, 800)
        bot.send_message.assert_not_awaited()

    async def test_homework_screen_passes_text_into_unified_sender(self):
        query = SimpleNamespace(
            data="homework:0:5",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=SimpleNamespace(chat_id=123, message_id=456),
        )
        update = SimpleNamespace(callback_query=query)
        bot = SimpleNamespace(
            delete_message=AsyncMock(),
            send_message=AsyncMock(),
        )
        context = SimpleNamespace(bot=bot)

        with patch(
            "handlers.homework.webtop.get_homework",
            new=AsyncMock(return_value=_homework_data()),
        ), patch(
            "handlers.homework.send_homework_attachments",
            new=AsyncMock(),
        ) as send_files:
            await homework_handler.__wrapped__(update, context)

        send_files.assert_awaited_once()
        self.assertIn("1. <b>כישורי חיים</b>", send_files.await_args.kwargs["text"])
        self.assertEqual(send_files.await_args.kwargs["reply_markup"].inline_keyboard[-1][0].callback_data, "back")
        bot.delete_message.assert_awaited_once_with(chat_id=123, message_id=456)
        bot.send_message.assert_not_awaited()

    async def test_next_day_from_photo_removes_old_card_and_loading_message(self):
        query = SimpleNamespace(
            data="homework:0:5",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(side_effect=RuntimeError("photo message")),
            message=SimpleNamespace(chat_id=123, message_id=456),
        )
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=789)),
            delete_message=AsyncMock(),
        )
        with patch(
            "handlers.homework.webtop.get_homework",
            new=AsyncMock(return_value=_homework_data()),
        ), patch(
            "handlers.homework.send_homework_attachments",
            new=AsyncMock(),
        ):
            await homework_handler.__wrapped__(
                SimpleNamespace(callback_query=query), SimpleNamespace(bot=bot)
            )
        self.assertEqual(
            [call.kwargs["message_id"] for call in bot.delete_message.await_args_list],
            [456, 789],
        )

    async def test_summary_keeps_numbered_lesson_and_omits_filename(self):
        from datetime import date

        with patch("notifier._summary_homework", new=AsyncMock(return_value=_homework_data())), patch(
            "notifier.webtop.get_discipline_events",
            new=AsyncMock(return_value={"status": True, "data": {"diciplineEvents": []}}),
        ):
            text, _ = await _build_daily_summary_payload(date(2026, 9, 17))
        self.assertIn("1. <b>כישורי חיים</b>", text)
        self.assertIn("נושא שיעור: תרבות ישראל ומורשת", text)
        self.assertNotIn("first.jpeg", text)

    async def test_download_button_sends_the_original_file_as_a_document(self):
        query = SimpleNamespace(
            data="hwfile:0:5:0",
            answer=AsyncMock(),
            message=SimpleNamespace(chat_id=123),
        )
        update = SimpleNamespace(callback_query=query)
        bot = SimpleNamespace(send_document=AsyncMock(), send_message=AsyncMock())
        context = SimpleNamespace(bot=bot)
        with patch(
            "handlers.homework_attachments.webtop.get_homework",
            new=AsyncMock(return_value=_homework_data()),
        ), patch(
            "handlers.homework_attachments.webtop.download_message_file",
            new=AsyncMock(return_value=(b"original bytes", "first.jpeg")),
        ):
            await homework_file_handler.__wrapped__(update, context)

        bot.send_document.assert_awaited_once()
        self.assertEqual(
            bot.send_document.await_args.kwargs["document"].filename,
            "first.jpeg",
        )


if __name__ == "__main__":
    unittest.main()
