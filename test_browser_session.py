import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import browser_session
from reconnect_webtop import extract_token
from webtop_service import WebtopService
from login_backoff import LoginBackoff


class SessionStorageTests(unittest.TestCase):
    def test_encrypted_roundtrip_and_newer_session_survives_discard(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(browser_session, 'SESSION_FILE', Path(folder) / 'session'):
            browser_session.save_session('sample-session')
            self.assertNotIn(b'sample-session', browser_session.SESSION_FILE.read_bytes())
            self.assertEqual(browser_session.read_session(), 'sample-session')
            browser_session.discard_session('older-session')
            self.assertEqual(browser_session.read_session(), 'sample-session')
            browser_session.discard_session('sample-session')
            self.assertIsNone(browser_session.read_session())

    def test_cookie_header_extracts_only_session_cookie(self):
        self.assertEqual(extract_token('other=abc; webToken=chosen; another=xyz'), 'chosen')
        self.assertEqual(extract_token(' chosen '), 'chosen')
        for invalid in ('', 'two values', 'a' * 16001):
            with self.assertRaises(ValueError):
                extract_token(invalid)


class ImportedSessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_import_recovers_during_password_cooldown_without_logging_in(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        backoff = LoginBackoff(Path(folder.name) / 'retry.sqlite')
        backoff.claim(100)
        backoff.failed(100)
        service = WebtopService(login_backoff=backoff)
        service._login_retry_at = float('inf')
        client = SimpleNamespace(_http=httpx.AsyncClient(base_url='https://school.test'),
                                 login=AsyncMock(), close=AsyncMock(),
                                 get_students=AsyncMock(return_value={'data': {'childrens': [{'id': 'child'}]}}))
        try:
            service._build_client = AsyncMock(return_value=client)
            with patch('webtop_service.read_session', return_value='imported'), \
                    patch('webtop_service.time.time', return_value=200):
                await service._do_login()
            client.login.assert_not_awaited()
            self.assertEqual(client._http.cookies.get('webToken'), 'imported')
            self.assertEqual(service._student_data['id'], 'child')
            self.assertEqual(service._login_retry_at, 0)
            self.assertEqual(LoginBackoff(backoff.path).claim(201), (True, 0))
        finally:
            await client._http.aclose()

    async def test_rejected_import_is_discarded_and_client_is_closed(self):
        service = WebtopService()
        client = SimpleNamespace(_http=httpx.AsyncClient(base_url='https://school.test'),
                                 close=AsyncMock(), get_students=AsyncMock(return_value={'data': None}))
        service._build_client = AsyncMock(return_value=client)
        try:
            with patch('webtop_service.read_session', return_value='expired'), patch('webtop_service.discard_session') as discard:
                with self.assertRaises(RuntimeError):
                    await service._do_login()
            discard.assert_called_once_with('expired')
            client.close.assert_awaited_once()
            self.assertIsNone(service._client)
        finally:
            await client._http.aclose()
