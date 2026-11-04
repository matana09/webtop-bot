import re
import socket
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import AsyncMock, patch

import httpx
import reconnect_webtop as reconnect
import browser_pairing


class ReconnectFormTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), reconnect.Handler)
        self.port = self.server.server_address[1]
        self.origin = f'http://127.0.0.1:{self.port}'
        self.port_patch = patch.object(reconnect, 'PORT', self.port)
        self.origin_patch = patch.object(reconnect, 'ORIGIN', self.origin)
        self.port_patch.start()
        self.origin_patch.start()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = httpx.Client(base_url=self.origin, trust_env=False)

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.origin_patch.stop()
        self.port_patch.stop()

    def test_form_preserves_origin_and_connects_without_echoing_secret(self):
        form = self.client.get('/')
        self.assertEqual(form.headers['referrer-policy'], 'same-origin')
        nonce = re.search(r'name="nonce" value="([^"]+)"', form.text).group(1)
        with patch.object(reconnect, 'validate', AsyncMock(return_value='Test student')) as validate, \
                patch.object(reconnect, 'save_session') as save:
            response = self.client.post('/connect', headers={'Origin': self.origin},
                                        data={'nonce': nonce, 'token': 'secret-test-token'})
        self.assertEqual(response.status_code, 200)
        self.assertIn('Connected successfully', response.text)
        self.assertNotIn('secret-test-token', response.text)
        validate.assert_awaited_once_with('secret-test-token')
        save.assert_called_once_with('secret-test-token')

    def test_browser_idle_preconnection_does_not_block_the_form(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=3):
            response = self.client.get('/', timeout=3)
        self.assertEqual(response.status_code, 200)

    def test_foreign_origin_null_origin_and_wrong_host_still_rejected(self):
        for headers in ({'Origin': 'https://example.com'}, {'Origin': 'null'}, {},
                        {'Origin': self.origin, 'Host': 'example.com'}):
            with self.subTest(headers=headers), patch.object(reconnect, 'validate', AsyncMock()) as validate:
                response = self.client.post('/connect', headers=headers,
                                            data={'nonce': reconnect.NONCE, 'token': 'fake'})
                self.assertEqual(response.status_code, 403)
                validate.assert_not_awaited()

    def test_stale_form_has_useful_message_and_does_not_validate_session(self):
        with patch.object(reconnect, 'validate', AsyncMock()) as validate:
            response = self.client.post('/connect', headers={'Origin': self.origin},
                                        data={'nonce': 'stale', 'token': 'secret-test-token'})
        self.assertEqual(response.status_code, 403)
        self.assertIn('Reload this page', response.text)
        self.assertNotIn('secret-test-token', response.text)
        validate.assert_not_awaited()

    def test_extension_requires_its_origin_and_local_pairing_secret(self):
        headers = {'Origin': browser_pairing.EXTENSION_ORIGIN, 'Authorization': 'Bearer local-pairing-secret'}
        with patch.object(browser_pairing, 'read_pairing', return_value='local-pairing-secret'), \
                patch.object(reconnect, 'validate', AsyncMock(return_value='Test child')) as validate, \
                patch.object(reconnect, 'save_session') as save:
            response = self.client.post('/extension-connect', headers=headers, json={'token': 'test-cookie'})
            self.assertEqual(response.status_code, 200)
            validate.assert_awaited_once_with('test-cookie')
            save.assert_called_once_with('test-cookie')
            self.assertNotIn('test-cookie', response.text)
            for changed in ({'Origin': 'https://example.com'}, {'Authorization': 'Bearer wrong'}, {'Origin': 'chrome-extension://other'}):
                response = self.client.post('/extension-connect', headers={**headers, **changed}, json={'token': 'test-cookie'})
                self.assertEqual(response.status_code, 403)
            self.assertEqual(validate.await_count, 1)

    def test_pairing_code_requires_current_local_form_and_is_not_on_initial_page(self):
        with patch.object(reconnect, 'pairing_code', return_value='local-pairing-secret') as pairing:
            self.assertNotIn('local-pairing-secret', self.client.get('/').text)
            rejected = self.client.post('/pair', headers={'Origin': 'https://example.com'}, data={'nonce': reconnect.NONCE})
            self.assertEqual(rejected.status_code, 403)
            pairing.assert_not_called()
            accepted = self.client.post('/pair', headers={'Origin': self.origin}, data={'nonce': reconnect.NONCE})
            self.assertEqual(accepted.status_code, 200)
            self.assertIn('local-pairing-secret', accepted.text)
