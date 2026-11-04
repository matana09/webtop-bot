import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from webtop import WebtopLoginError
from webtop_service import PatchedWebtopClient, WebtopService
from login_backoff import LoginBackoff, LoginRetryPending


class LoginResponseTests(unittest.IsolatedAsyncioTestCase):
    async def client(self, payload):
        client = PatchedWebtopClient(username='test-user', password='test-secret', auto_login=False)
        await client._http.aclose()
        client._http = httpx.AsyncClient(base_url='https://school.test', transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=payload)))
        return client

    async def test_empty_rejection_raises_useful_login_error_not_attribute_error(self):
        for payload in ({'status': False, 'data': None}, None, [], {'status': True, 'data': []}):
            with self.subTest(payload=payload):
                client = await self.client(payload)
                try:
                    with self.assertRaises(WebtopLoginError) as error:
                        await client.login()
                    self.assertNotIn('test-secret', str(error.exception))
                    self.assertIsNone(client._session)
                    self.assertNotIn('webToken', client._http.cookies)
                finally:
                    await client.close()

    async def test_interactive_verification_and_password_reset_tokens_are_not_accepted(self):
        for payload in ({'status': True, 'message': 'get2FA', 'data': {'token': 'partial'}},
                        {'status': True, 'data': {'token': 'partial', 'mustChangePassword': True}},
                        {'status': True, 'data': {'token': 'partial', 'isReseted': True}}):
            client = await self.client(payload)
            try:
                with self.assertRaises(WebtopLoginError):
                    await client.login()
                self.assertNotIn('webToken', client._http.cookies)
            finally:
                await client.close()

    async def test_successful_login_keeps_existing_session_behavior(self):
        client = await self.client({'status': True, 'data': {'token': 'session-token', 'firstName': 'Test'}})
        try:
            session = await client.login()
            self.assertEqual(session.token, 'session-token')
            self.assertEqual(client._http.cookies.get('webToken'), 'session-token')
        finally:
            await client.close()


class LoginCooldownTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.backoff = LoginBackoff(Path(self.folder.name) / 'retries.sqlite')
        self.cookie_patch = patch('webtop_service.read_session', return_value=None)
        self.cookie_patch.start()
        self.addCleanup(self.cookie_patch.stop)

    async def test_rejected_login_is_delayed_then_recovers_without_caching_a_partial_client(self):
        service = WebtopService(login_backoff=self.backoff)
        rejected = SimpleNamespace(login=AsyncMock(side_effect=WebtopLoginError('rejected')), close=AsyncMock())
        good = SimpleNamespace(login=AsyncMock(), close=AsyncMock(),
                               get_students=AsyncMock(return_value={'data': {'childrens': [{'id': 'student'}]}}))
        service._build_client = AsyncMock(side_effect=[rejected, good])
        with patch('webtop_service.time.time', return_value=100):
            with self.assertRaises(WebtopLoginError):
                await service._do_login()
            self.assertIsNone(service._client)
            rejected.close.assert_awaited_once()
            with self.assertRaises(WebtopLoginError):
                await service._do_login()
            service._build_client.assert_awaited_once()
        with patch('webtop_service.time.time', return_value=3701):
            await service._do_login()
        self.assertIs(service._client, good)
        self.assertEqual(service._student_data['id'], 'student')
        self.assertEqual(service._login_retry_at, 0)

    async def test_other_bot_waits_for_the_shared_backoff_without_building_a_client(self):
        service = WebtopService(login_backoff=self.backoff)
        self.backoff.claim(100)
        self.backoff.failed(100)
        other = WebtopService(login_backoff=LoginBackoff(self.backoff.path))
        other._build_client = AsyncMock()
        with patch('webtop_service.time.time', return_value=200):
            with self.assertRaises(LoginRetryPending):
                await other._do_login()
        other._build_client.assert_not_awaited()
