import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from handlers.menu import (
    MAIN_SCREEN_LABEL,
    NAV_ACTIONS,
    SUMMARY_LABEL,
    TOMORROW_LABEL,
    build_reply_menu,
)
import handlers.summary as summary
import notifier
from handlers.menu import SUMMARY_NAV


class SummaryMenuTests(unittest.IsolatedAsyncioTestCase):
    def test_summary_and_tomorrow_row_with_main_below(self):
        self.assertEqual(NAV_ACTIONS[TOMORROW_LABEL], "tomorrow")
        self.assertEqual(NAV_ACTIONS[SUMMARY_LABEL], "summary")
        keyboard = build_reply_menu(False).keyboard
        self.assertEqual(
            [button.text for button in keyboard[-2]],
            [TOMORROW_LABEL, SUMMARY_LABEL],
        )
        self.assertEqual(
            [button.text for button in keyboard[-1]],
            [MAIN_SCREEN_LABEL],
        )

    async def test_summary_does_not_replay_unclassified_service_failures(self):
        homework = AsyncMock(
            side_effect=[RuntimeError("temporary"), {"status": True, "data": []}]
        )
        with patch.object(notifier.webtop, "get_homework", homework), patch.object(
            notifier.webtop, "reset", AsyncMock()
        ) as reset:
            with self.assertRaisesRegex(RuntimeError, "temporary"):
                await notifier._summary_homework()
        self.assertEqual(homework.await_count, 1)
        reset.assert_not_awaited()

    async def test_summary_button_uses_daily_summary_builder(self):
        message = SimpleNamespace(message_id=456)
        query = SimpleNamespace(
            answer=AsyncMock(),
            edit_message_text=AsyncMock(),
            message=message,
            data="summary",
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_chat=SimpleNamespace(id=123),
        )
        bot = SimpleNamespace(
            delete_message=AsyncMock(),
            send_message=AsyncMock(),
        )

        with patch.object(
            summary,
            "_build_daily_summary_payload",
            AsyncMock(return_value=("daily summary", {"status": True, "data": []})),
        ), patch.object(
            summary,
            "send_homework_attachments",
            AsyncMock(),
        ) as send_content:
            await summary.summary_handler.__wrapped__(
                update, SimpleNamespace(bot=bot)
            )
        query.answer.assert_awaited_once()
        query.edit_message_text.assert_awaited_once_with("⏳ מכין סיכום יום...")
        bot.delete_message.assert_awaited_once_with(chat_id=123, message_id=456)
        send_content.assert_awaited_once()
        self.assertEqual(send_content.await_args.kwargs["text"], "daily summary")
        self.assertEqual(send_content.await_args.kwargs["reply_markup"], SUMMARY_NAV(date.today()))
        bot.send_message.assert_not_awaited()

    async def test_daily_summary_omits_attachment_filename(self):
        summary_date = date(2026, 9, 17)
        homework = {
            "status": True,
            "data": [{
                "date": "2026-09-17T00:00:00",
                "dayIndex": 5,
                "hoursData": [{"scheduale": [{
                    "subject_name": "כישורי חיים",
                    "descClass": "נושא",
                    "homeWork": "",
                    "files": [{
                        "fileName": "first.jpeg",
                        "fileUrl": "https://example/first",
                    }],
                }]}],
            }],
        }
        with patch.object(
            notifier, "_summary_homework", AsyncMock(return_value=homework)
        ), patch.object(
            notifier.webtop,
            "get_discipline_events",
            AsyncMock(return_value={"status": True, "data": {}}),
        ):
            text, _ = await notifier._build_daily_summary_payload(summary_date)

        self.assertIn("1. <b>כישורי חיים</b>", text)
        self.assertIn("נושא שיעור: נושא", text)
        self.assertNotIn("first.jpeg", text)
        self.assertNotIn("<a href=", text)

    async def test_summary_navigation_from_photo_removes_old_card(self):
        query = SimpleNamespace(
            answer=AsyncMock(),
            edit_message_text=AsyncMock(side_effect=RuntimeError("photo message")),
            message=SimpleNamespace(message_id=456),
            data="summary:2026-09-17",
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_chat=SimpleNamespace(id=123),
        )
        bot = SimpleNamespace(
            send_message=AsyncMock(return_value=SimpleNamespace(message_id=789)),
            delete_message=AsyncMock(),
        )
        with patch.object(
            summary, "_build_daily_summary_payload",
            AsyncMock(return_value=("daily summary", {"status": True, "data": []})),
        ), patch.object(summary, "send_homework_attachments", AsyncMock()):
            await summary.summary_handler.__wrapped__(update, SimpleNamespace(bot=bot))
        self.assertEqual(
            [call.kwargs["message_id"] for call in bot.delete_message.await_args_list],
            [789, 456],
        )

    def test_summary_navigation_skips_saturday(self):
        friday_buttons = SUMMARY_NAV(date(2026, 9, 18)).inline_keyboard[0]
        self.assertEqual(friday_buttons[0].callback_data, "summary:2026-09-20")
        self.assertEqual(friday_buttons[1].callback_data, "summary:2026-09-17")

        sunday_buttons = SUMMARY_NAV(date(2026, 9, 20)).inline_keyboard[0]
        self.assertEqual(sunday_buttons[0].callback_data, "summary:2026-09-21")
        self.assertEqual(sunday_buttons[1].callback_data, "summary:2026-09-18")


if __name__ == "__main__":
    unittest.main()
