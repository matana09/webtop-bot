import unittest

from formatters import message_date_label
from handlers.menu import MESSAGES_LIST_NAV


class MessageDateTests(unittest.TestCase):
    def test_message_date_label_formats_supported_api_dates(self):
        self.assertEqual(
            message_date_label({"sendingDate": "2026-09-16T08:45:00"}),
            "16/9/26",
        )
        self.assertEqual(
            message_date_label({"msgTime": "07/09/2026"}),
            "7/9/26",
        )

    def test_message_button_shows_date_next_to_subject(self):
        markup = MESSAGES_LIST_NAV(
            [{"subject": "טיול שנתי", "sendingDate": "2026-09-16T08:45:00"}],
            0,
        )

        self.assertEqual(markup.inline_keyboard[0][0].text, "📩 טיול שנתי · 16/9/26")

    def test_message_button_omits_missing_date(self):
        markup = MESSAGES_LIST_NAV([{"subject": "עדכון"}], 0)

        self.assertEqual(markup.inline_keyboard[0][0].text, "📩 עדכון")

    def test_long_message_button_uses_one_button_with_two_lines(self):
        markup = MESSAGES_LIST_NAV(
            [{
                "subject": "שעות התקשרות צוות חינוכי שנה״ל תשפ״ז",
                "sendingDate": "2026-09-17T18:57:00",
                "filesWereAttached": 1,
            }],
            0,
        )

        button = markup.inline_keyboard[0][0]
        self.assertEqual(
            button.text,
            "📎 שעות התקשרות צוות חינוכי\nשנה״ל תשפ״ז 17/9/26",
        )
        self.assertEqual(button.callback_data, "message:0:0")
        self.assertEqual(len(markup.inline_keyboard), 3)

    def test_message_icons_show_signature_and_attachment_states(self):
        markup = MESSAGES_LIST_NAV(
            [
                {"subject": "נדרש אישור", "_signature_state": "required"},
                {"subject": "האישור נשמר", "_signature_state": "signed"},
                {"subject": "קובץ מצורף", "filesWereAttached": 1},
                {
                    "subject": "אישור עם קובץ",
                    "_signature_state": "signed",
                    "filesWereAttached": True,
                },
            ],
            0,
        )

        labels = [row[0].text for row in markup.inline_keyboard[:4]]
        self.assertEqual(labels[0], "✍️ נדרש אישור")
        self.assertEqual(labels[1], "✅ האישור נשמר")
        self.assertEqual(labels[2], "📎 קובץ מצורף")
        self.assertEqual(labels[3], "✅ 📎 אישור עם קובץ")


if __name__ == "__main__":
    unittest.main()
