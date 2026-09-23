import hashlib
import hmac
import io
import json
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from PIL import Image

from handlers.menu import MESSAGE_DETAIL_NAV
from handlers.messages import message_signature_state
from handlers.signatures import (
    _completion_markup,
    _strokes_to_png,
    _verify_telegram_init_data,
    signature_is_available,
)
from cloudflare_tunnel import _URL_PATTERN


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


if __name__ == "__main__":
    unittest.main()
