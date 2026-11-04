import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bot import register_notification_jobs


class TelegramNotificationSettingsTests(unittest.TestCase):
    def test_paused_telegram_registers_no_background_jobs(self):
        for value in ('false', '0', 'no', 'off'):
            app = SimpleNamespace(job_queue=Mock())
            with patch.dict(os.environ, {'TELEGRAM_NOTIFICATIONS_ENABLED': value}):
                register_notification_jobs(app)
            self.assertEqual(app.job_queue.mock_calls, [])

    def test_resuming_restores_poll_summary_and_evening_jobs(self):
        import bot
        app = SimpleNamespace(job_queue=Mock())
        with patch.dict(os.environ, {'TELEGRAM_NOTIFICATIONS_ENABLED': 'true'}):
            register_notification_jobs(app)
        app.job_queue.run_repeating.assert_called_once_with(bot.check_notifications, interval=600, first=60)
        self.assertEqual([call.args[0] for call in app.job_queue.run_daily.call_args_list],
                         [bot.send_daily_summary, bot.send_evening_schedule])


if __name__ == '__main__':
    unittest.main()
