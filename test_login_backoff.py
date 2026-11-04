import tempfile
import unittest
from pathlib import Path

from login_backoff import LoginBackoff


class LoginBackoffTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'retry.sqlite'

    def test_progression_persists_across_instances_and_caps_at_six_hours(self):
        now = 1000
        for expected in (3600, 7200, 14400, 21600, 21600):
            bot = LoginBackoff(self.path)
            self.assertEqual(bot.claim(now), (True, 0))
            retry_at = bot.failed(now)
            self.assertEqual(retry_at, now + expected)
            restarted = LoginBackoff(self.path)
            self.assertEqual(restarted.claim(retry_at - 1), (False, retry_at))
            now = retry_at

    def test_only_one_bot_can_attempt_password_login_at_a_time(self):
        first, second = LoginBackoff(self.path), LoginBackoff(self.path)
        self.assertEqual(first.claim(100), (True, 0))
        self.assertEqual(second.claim(100), (False, 280))
        first.failed(101)
        self.assertEqual(second.claim(102), (False, 3701))

    def test_success_clears_wait_and_restarts_progression_at_one_hour(self):
        first = LoginBackoff(self.path)
        first.claim(100)
        first.failed(100)
        first.succeeded()
        other = LoginBackoff(self.path)
        self.assertEqual(other.claim(101), (True, 0))
        self.assertEqual(other.failed(101), 3701)

    def test_network_failure_releases_attempt_without_increasing_delay(self):
        first, second = LoginBackoff(self.path), LoginBackoff(self.path)
        first.claim(100)
        first.release()
        self.assertEqual(second.claim(101), (True, 0))
        self.assertEqual(second.failed(101), 3701)

    def test_abandoned_attempt_expires_and_cannot_overwrite_a_new_success(self):
        first, second = LoginBackoff(self.path), LoginBackoff(self.path)
        first.claim(100)
        self.assertEqual(second.claim(280), (True, 0))
        second.succeeded()
        self.assertEqual(first.failed(281), 0)
        self.assertEqual(second.claim(282), (True, 0))
