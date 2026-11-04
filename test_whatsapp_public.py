"""Transport authorization checks using fictional telephone numbers and messages."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from whatsapp_bot import Transport, notification_recipients, valid_signature
import hashlib
import hmac


class PublicTransportTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sender = '12025550101@c.us'
        self.group = '123456789@g.us'
        self.gateway = SimpleNamespace(session='example-session', send=AsyncMock(return_value={'id': 'example'}),
                                       request=AsyncMock(return_value={'status': 'ready', 'phone': '12025550199'}))
        self.bot = Transport(self.gateway, {self.sender}, '12025550199', group=self.group)
        self.bot.handle_text = AsyncMock()

    def event(self, sender, group=None):
        data = {'from': sender, 'body': 'Example request', 'id': 'example-message'}
        if group:
            data.update(chatId=group, author=sender, isGroup=True)
        return {'event': 'message.received', 'sessionId': 'example-session', 'data': data}

    async def test_unauthorized_sender_cannot_read_school_data(self):
        await self.bot.receive(self.event('12025550102@c.us'))
        self.bot.handle_text.assert_not_awaited()

    async def test_group_requires_both_allowed_group_and_sender(self):
        await self.bot.receive(self.event(self.sender, '987654321@g.us'))
        await self.bot.receive(self.event('12025550102@c.us', self.group))
        self.bot.handle_text.assert_not_awaited()
        await self.bot.receive(self.event(self.sender, self.group))
        self.bot.handle_text.assert_awaited_once()

    async def test_outbound_data_cannot_be_sent_to_an_unconfigured_recipient(self):
        with self.assertRaises(PermissionError):
            await self.bot.send_message('12025550102@c.us', 'Example private content')
        self.gateway.send.assert_not_awaited()

    async def test_wrong_linked_account_is_rejected(self):
        self.gateway.request.return_value = {'status': 'ready', 'phone': '12025550198'}
        await self.bot.receive(self.event(self.sender))
        self.bot.handle_text.assert_not_awaited()

    def test_notification_group_does_not_fall_back_to_private_recipients(self):
        self.assertEqual(notification_recipients({self.sender}, self.group), frozenset({self.group}))

    def test_webhook_body_requires_valid_hmac(self):
        body = b'{"example":true}'
        signature = 'sha256=' + hmac.new(b'example-secret', body, hashlib.sha256).hexdigest()
        self.assertTrue(valid_signature(body, signature, 'example-secret'))
        self.assertFalse(valid_signature(body + b' ', signature, 'example-secret'))
