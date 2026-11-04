# WEBTOP Session Helper

This optional Chrome extension reads only WEBTOP's `webToken` cookie and posts
it to `http://127.0.0.1:8767/extension-connect` on the same computer. Redirects
are rejected. The extension stores a local pairing code and a cookie hash,
never the cookie itself. The Python receiver validates the cookie with WEBTOP
and saves it using Windows account encryption.

1. Run `python reconnect_webtop.py` on Windows, or start the WhatsApp adapter,
   which also starts this receiver. Run only one receiver at a time.
2. Open `http://127.0.0.1:8767/` and select **Show local pairing code**.
3. Open `chrome://extensions`, enable **Developer mode**, and select
   **Load unpacked**. Choose this `chrome-session-helper` directory.
4. Open the extension popup, enter the local pairing code, and select
   **Pair and sync**.

The helper transfers new cookies after you sign in normally on WEBTOP. It
does not sign in, solve CAPTCHA, or extend the session's lifetime. Keep the
pairing code local. Remove the extension to stop automatic transfers.

Chrome permissions cover the official WEBTOP API host and loopback access.
Chrome cannot restrict a host permission to one cookie name or loopback port;
the implementation selects one cookie and one fixed receiver endpoint.

Run `node background.test.cjs` to verify cookie scope, destination, pairing,
expiry, deduplication, and extension identity using fake data only.
