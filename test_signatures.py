import hashlib
import hmac
import io
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode
from unittest.mock import AsyncMock, patch

import httpx

from PIL import Image

from handlers.menu import MESSAGE_DETAIL_NAV
from handlers.messages import message_signature_state
from handlers.signatures import (
    _completion_markup,
    _strokes_to_png,
    _verify_telegram_init_data,
    signature_is_available,
    signature_callback_handler,
)
from cloudflare_tunnel import _URL_PATTERN
from webtop_service import WebtopService


class SignatureFlowTests(unittest.TestCase):
    def test_sign_button_is_added_for_an_eligible_message(self):
        markup = MESSAGE_DETAIL_NAV(0, 3, can_sign=True)
        button = markup.inline_keyboard[0][0]
        self.assertEqual(button.text, "✍️ חתימת מאשר")
        self.assertEqual(button.callback_data, "sign:open:0:3")

    def test_signature_eligibility_requires_unsigned_parent_action(self):
        signature = {
            "allowSign": True,
            "alreadySigned": False,
            "signDateOver": False,
            "signatureForChildren": [{"id": "student"}],
        }
        self.assertTrue(signature_is_available(signature))
        signature["alreadySigned"] = True
        self.assertFalse(signature_is_available(signature))

    def test_completion_has_messages_and_main_navigation(self):
        markup = _completion_markup(-1)
        self.assertEqual(
            markup.inline_keyboard[0][0].callback_data, "messages:-1"
        )
        self.assertEqual(markup.inline_keyboard[1][0].callback_data, "back")

    def test_canvas_disables_telegram_vertical_swipe_to_close(self):
        app_js = Path("signature-mini-app/dist/app.js").read_text(encoding="utf-8")
        self.assertIn("disableVerticalSwipes", app_js)

    def test_message_signature_state_distinguishes_required_and_signed(self):
        required = {
            "allowSign": True,
            "alreadySigned": False,
            "signDateOver": False,
            "signatureForChildren": [{"id": "student"}],
        }
        self.assertEqual(message_signature_state(required), "required")
        required["alreadySigned"] = True
        self.assertEqual(message_signature_state(required), "signed")

    def test_canvas_strokes_render_to_webtop_png(self):
        strokes = [[{"x": i / 19, "y": .5 + ((i % 3) - 1) * .15} for i in range(20)]]
        png = _strokes_to_png(strokes)
        image = Image.open(io.BytesIO(png))
        self.assertEqual(image.size, (550, 300))
        self.assertEqual(image.format, "PNG")

    def test_short_canvas_signature_is_rejected(self):
        with self.assertRaises(ValueError):
            _strokes_to_png([[{"x": .1, "y": .1}, {"x": .2, "y": .2}]])

    def test_telegram_init_data_is_authenticated(self):
        now = int(time.time())
        fields = {"auth_date": str(now), "query_id": "q1", "user": json.dumps({"id": 42})}
        data_check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
        with patch("handlers.signatures.TELEGRAM_TOKEN", "test-token"):
            secret = hmac.new(b"WebAppData", b"test-token", hashlib.sha256).digest()
            fields["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
            self.assertEqual(_verify_telegram_init_data(urlencode(fields))["id"], 42)

    def test_quick_tunnel_url_is_detected(self):
        line = "INF +https://quiet-tree-123.trycloudflare.com ready"
        self.assertEqual(
            _URL_PATTERN.search(line).group(0),
            "https://quiet-tree-123.trycloudflare.com",
        )


class SignatureSubmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_session_uses_permission_signer_token_in_save_request(self):
        for session_user_id in (None, 'login-account-not-signer-token'):
            with self.subTest(session_user_id=session_user_id):
                service = WebtopService()
                request = AsyncMock(return_value=httpx.Response(200, json={'status': True, 'data': True}))
                client = SimpleNamespace(request=request, _session=SimpleNamespace(user_id=session_user_id))
                service._ensure_client = AsyncMock(return_value=client)

                result = await service.save_message_signature(
                    'message', 'child', 'data:image/png;base64,sample',
                    option_id=2, signer_id='encrypted-parent-token')

                self.assertTrue(result['data'])
                request.assert_awaited_once_with('POST', '/server/api/messageBox/SaveMessageSignature', json={
                    'messageId': 'message', 'studentID': 'child', 'signerId': 'encrypted-parent-token',
                    'signature': 'data:image/png;base64,sample', 'optionID': '2', 'notes': '',
                })

    async def test_missing_permission_signer_cannot_fall_back_to_login_user_id(self):
        for signer in (None, '', ' ', 123):
            with self.subTest(signer=signer):
                service = WebtopService()
                client = SimpleNamespace(request=AsyncMock(), _session=SimpleNamespace(user_id='login-id'))
                service._ensure_client = AsyncMock(return_value=client)
                with self.assertRaisesRegex(ValueError, 'signer token is unavailable'):
                    await service.save_message_signature('message', 'child', 'signature', signer_id=signer)
                client.request.assert_not_awaited()

    async def test_confirmation_passes_fresh_permission_signer_to_service(self):
        pending = {'created': time.monotonic(), 'chat_id': 123, 'user_id': 42,
                   'message_id': 'message', 'student_id': 'child', 'data_url': 'signature', 'month_offset': 0}
        query = SimpleNamespace(data='sign:confirm:nonce', answer=AsyncMock(),
                                message=SimpleNamespace(delete=AsyncMock()), edit_message_caption=AsyncMock())
        update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=123),
                                 effective_user=SimpleNamespace(id=42))
        context = SimpleNamespace(bot=SimpleNamespace(send_message=AsyncMock()))
        signature = {'signerIdToken': 'current-parent-token', 'signatureOptions': [{'value': 7}]}
        with patch('handlers.signatures._pending', {'nonce': pending}), \
                patch('handlers.signatures._signature_context', AsyncMock(return_value=({}, signature, {'id': 'child'}))), \
                patch('handlers.signatures.webtop.save_message_signature', AsyncMock(return_value={'data': True})) as save:
            await signature_callback_handler.__wrapped__(update, context)
        save.assert_awaited_once_with(message_id='message', student_id='child', signature='signature',
                                     option_id=7, signer_id='current-parent-token')
        query.edit_message_caption.assert_not_awaited()
        query.message.delete.assert_awaited_once()
        context.bot.send_message.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
