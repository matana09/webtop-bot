import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from session_alerts import SessionAlerts, record_auth_state


class SessionAlertTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / 'auth.sqlite'
        self.gateway = SimpleNamespace(send=AsyncMock())
        self.alerts = SessionAlerts(self.path, self.gateway, '123@g.us')

    def tearDown(self):
        self.alerts.close()
        self.folder.cleanup()

    async def test_no_startup_message_for_healthy_session(self):
        record_auth_state('ready', self.path)
        await self.alerts.run_due()
        self.gateway.send.assert_not_awaited()
        self.assertEqual(self.alerts.status(), 'ready')

    async def test_one_warning_per_outage_and_recovery_only_to_group(self):
        for _ in range(3):
            record_auth_state('blocked', self.path)
            await self.alerts.run_due()
        self.gateway.send.assert_awaited_once()
        first = self.gateway.send.call_args
        self.assertEqual(first.args[1]['chatId'], '123@g.us')
        self.assertIn('חידוש', first.args[1]['text'])
        record_auth_state('ready', self.path)
        await self.alerts.run_due()
        self.assertEqual(self.gateway.send.await_count, 2)
        self.assertIn('✅', self.gateway.send.call_args.args[1]['text'])
        self.assertNotEqual(first.kwargs['idempotency_key'], self.gateway.send.call_args.kwargs['idempotency_key'])

    async def test_send_failure_retries_same_key_after_restart(self):
        record_auth_state('blocked', self.path)
        self.gateway.send.side_effect = RuntimeError('gateway unavailable')
        with self.assertRaises(RuntimeError):
            await self.alerts.run_due()
        first_key = self.gateway.send.call_args.kwargs['idempotency_key']
        self.alerts.close()
        self.alerts = SessionAlerts(self.path, self.gateway, '123@g.us')
        self.gateway.send.side_effect = None
        await self.alerts.run_due()
        self.assertEqual(self.gateway.send.call_args.kwargs['idempotency_key'], first_key)
        await self.alerts.run_due()
        self.assertEqual(self.gateway.send.await_count, 2)

    async def test_recovery_before_warning_delivery_does_not_send_obsolete_warning(self):
        record_auth_state('blocked', self.path)
        record_auth_state('ready', self.path)
        await self.alerts.run_due()
        self.gateway.send.assert_not_awaited()

    def test_private_chat_cannot_be_used_for_alerts(self):
        with self.assertRaises(ValueError):
            SessionAlerts(self.path, self.gateway, '123@c.us')
