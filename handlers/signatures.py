"""Secure local-canvas flow for signing eligible Webtop messages."""
import base64
import hashlib
import hmac
import io
import json
import logging
import secrets
import time
from urllib.parse import parse_qsl

from PIL import Image, ImageDraw
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update, WebAppInfo
from telegram.ext import ContextTypes

from config import SIGNATURE_PUBLIC_URL, TELEGRAM_TOKEN
from formatters import messages_for_month
from handlers.auth import restricted
from webtop_service import webtop

logger = logging.getLogger(__name__)

_TOKEN_TTL = 10 * 60
_MAX_ITEMS = 20
_MAX_STROKES = 80
_MAX_POINTS = 5000
_launches: dict[str, dict] = {}
_pending: dict[str, dict] = {}
_public_url = SIGNATURE_PUBLIC_URL


def set_signature_public_url(url: str) -> None:
    """Update the active tunnel URL; Quick Tunnels can change after restart."""
    global _public_url
    _public_url = url.rstrip("/")


def signature_is_available(signature) -> bool:
    """Whether Webtop currently allows this parent to sign the message."""
    return bool(
        isinstance(signature, dict)
        and signature.get("allowSign")
        and not signature.get("alreadySigned")
        and not signature.get("signDateOver")
        and signature.get("signatureForChildren")
    )


def _prune_state() -> None:
    cutoff = time.monotonic() - _TOKEN_TTL
    for state in (_launches, _pending):
        for nonce in [key for key, item in state.items() if item["created"] < cutoff]:
            state.pop(nonce, None)
        while len(state) >= _MAX_ITEMS:
            oldest = min(state, key=lambda key: state[key]["created"])
            state.pop(oldest, None)


async def _signature_context(message_id: str) -> tuple[dict, dict, dict]:
    detail = await webtop.get_message_details(message_id)
    data = (detail.get("data") or {}) if isinstance(detail, dict) else {}
    message = data.get("messageData") or {}
    signature = data.get("signature") or {}
    if not signature_is_available(signature):
        raise ValueError("כבר אי אפשר לחתום על הודעה זו")
    child = signature["signatureForChildren"][0]
    return message, signature, child


def _verify_telegram_init_data(init_data: str) -> dict:
    """Validate Telegram Mini App initData and return its user object."""
    if not init_data:
        raise ValueError("לא התקבל אימות מ-Telegram")
    fields = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = fields.pop("hash", "")
    if not received_hash:
        raise ValueError("אימות Telegram חסר")

    secret = hmac.new(b"WebAppData", TELEGRAM_TOKEN.encode(), hashlib.sha256).digest()
    candidates = [fields]
    if "signature" in fields:
        # Older clients created the bot-token hash before the newer Ed25519
        # signature field was appended. Accept both Telegram formats.
        candidates.append({key: value for key, value in fields.items() if key != "signature"})
    valid = False
    for candidate in candidates:
        data_check = "\n".join(
            f"{key}={candidate[key]}" for key in sorted(candidate)
        )
        expected = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
        valid = valid or hmac.compare_digest(expected, received_hash)
    if not valid:
        raise ValueError("אימות Telegram נכשל")

    try:
        auth_date = int(fields.get("auth_date", "0"))
        user = json.loads(fields.get("user", "{}"))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("נתוני Telegram אינם תקינים") from exc
    now = int(time.time())
    if auth_date < now - _TOKEN_TTL or auth_date > now + 60:
        raise ValueError("תוקף האימות פג. יש לפתוח את החתימה מחדש")
    if not isinstance(user, dict) or not user.get("id"):
        raise ValueError("משתמש Telegram חסר")
    return user


def _strokes_to_png(strokes) -> bytes:
    """Validate normalized canvas strokes and render a Webtop-sized PNG."""
    if not isinstance(strokes, list) or not 1 <= len(strokes) <= _MAX_STROKES:
        raise ValueError("לא נמצאה חתימה")

    cleaned: list[list[tuple[float, float]]] = []
    point_count = 0
    for stroke in strokes:
        if not isinstance(stroke, list):
            raise ValueError("נתוני החתימה אינם תקינים")
        points: list[tuple[float, float]] = []
        for point in stroke:
            if not isinstance(point, dict):
                raise ValueError("נתוני החתימה אינם תקינים")
            try:
                x, y = float(point["x"]), float(point["y"])
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("נתוני החתימה אינם תקינים") from exc
            if not (0 <= x <= 1 and 0 <= y <= 1):
                raise ValueError("נקודת חתימה מחוץ למשטח")
            points.append((x, y))
            point_count += 1
            if point_count > _MAX_POINTS:
                raise ValueError("החתימה מורכבת מדי")
        if points:
            cleaned.append(points)

    if point_count < 10:
        raise ValueError("החתימה קצרה מדי")

    scale = 2
    width, height = 550, 300
    image = Image.new("RGB", (width * scale, height * scale), "white")
    draw = ImageDraw.Draw(image)
    for stroke in cleaned:
        pixels = [(round(x * (width - 1) * scale), round(y * (height - 1) * scale)) for x, y in stroke]
        if len(pixels) == 1:
            x, y = pixels[0]
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#14213d")
        else:
            draw.line(pixels, fill="#14213d", width=6 * scale, joint="curve")
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _png_data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _confirmation_markup(nonce: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ אישור ושליחה", callback_data=f"sign:confirm:{nonce}"),
        InlineKeyboardButton("❌ ביטול", callback_data=f"sign:cancel:{nonce}"),
    ]])


def _completion_markup(month_offset: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "↩️ חזרה להודעות", callback_data=f"messages:{month_offset}"
        )],
        [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
    ])


async def receive_canvas_signature(application, token: str, strokes, init_data: str) -> None:
    """Accept one authenticated canvas submission and send its Telegram preview."""
    _prune_state()
    launch = _launches.get(token)
    if not launch:
        raise ValueError("קישור החתימה פג. יש לפתוח אותו מחדש ב-Telegram")
    user = _verify_telegram_init_data(init_data)
    if int(user["id"]) != launch["user_id"]:
        raise ValueError("הקישור שייך למשתמש Telegram אחר")

    png = _strokes_to_png(strokes)
    _launches.pop(token, None)
    nonce = secrets.token_urlsafe(12)
    _pending[nonce] = {
        **launch,
        "created": time.monotonic(),
        "data_url": _png_data_url(png),
    }
    await application.bot.send_photo(
        chat_id=launch["chat_id"],
        photo=InputFile(io.BytesIO(png), filename="signature-preview.png"),
        caption=(
            "✍️ <b>תצוגה מקדימה של החתימה</b>\n\n"
            "לחיצה על אישור תחתום על ההיתר ב-Webtop."
        ),
        parse_mode="HTML",
        reply_markup=_confirmation_markup(nonce),
    )


async def _delete_message_safely(message) -> None:
    try:
        await message.delete()
    except Exception:
        logger.warning("Could not delete a temporary signature message")


@restricted
async def signature_callback_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    parts = (query.data or "").split(":", 3)
    action = parts[1] if len(parts) > 1 else ""

    if action == "open" and len(parts) == 4:
        if not _public_url.startswith("https://"):
            await query.answer("שירות החתימה מתחבר. נסו שוב בעוד רגע.", show_alert=True)
            return
        try:
            month_offset = int(parts[2])
            message_index = int(parts[3])
            inbox = await webtop.get_messages()
            messages = messages_for_month(inbox, month_offset)[:15]
            if not (0 <= message_index < len(messages)):
                raise ValueError("ההודעה אינה זמינה עוד")
            message_id = str(messages[message_index].get("messageId") or "")
            if not message_id:
                raise ValueError("מזהה ההודעה חסר")
            _, _, child = await _signature_context(message_id)
        except (TypeError, ValueError) as exc:
            await query.answer(str(exc), show_alert=True)
            return

        _prune_state()
        token = secrets.token_urlsafe(24)
        _launches[token] = {
            "created": time.monotonic(),
            "chat_id": update.effective_chat.id,
            "user_id": update.effective_user.id,
            "message_id": message_id,
            "student_id": str(child.get("id") or ""),
            "month_offset": month_offset,
            "message_index": message_index,
        }
        url = f"{_public_url}/#token={token}"
        await query.answer()
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text=(
                "✍️ <b>חתימת מאשר</b>\n\n"
                "פתחו את משטח החתימה. לאחר הציור תישלח לכאן תצוגה מקדימה לאישור סופי."
            ),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✍️ פתיחת משטח החתימה", web_app=WebAppInfo(url=url))
            ]]),
        )
        return

    if action not in {"confirm", "cancel"} or len(parts) < 3:
        await query.answer("פעולה לא תקינה", show_alert=True)
        return

    nonce = parts[2]
    _prune_state()
    pending = _pending.get(nonce)
    if not pending or pending["chat_id"] != update.effective_chat.id:
        await query.answer("בקשת החתימה פגה. יש להתחיל מחדש.", show_alert=True)
        return
    if pending["user_id"] != update.effective_user.id:
        await query.answer("החתימה שייכת למשתמש אחר.", show_alert=True)
        return

    if action == "cancel":
        _pending.pop(nonce, None)
        await query.answer("החתימה בוטלה")
        await _delete_message_safely(query.message)
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="❌ החתימה בוטלה ולא נשלחה ל-Webtop.",
        )
        return

    await query.answer("שולח חתימה ל-Webtop...")
    try:
        _, signature, child = await _signature_context(pending["message_id"])
        if str(child.get("id")) != pending["student_id"]:
            raise ValueError("התלמיד הזכאי לחתימה השתנה; יש להתחיל מחדש")
        options = signature.get("signatureOptions") or []
        option_id = options[0].get("value") if options else None
        result = await webtop.save_message_signature(
            message_id=pending["message_id"],
            student_id=pending["student_id"],
            signature=pending["data_url"],
            option_id=option_id,
            signer_id=signature.get("signerIdToken"),
        )
        if not isinstance(result, dict) or not result.get("data"):
            raise Exception("Webtop did not confirm the signature")
    except Exception as exc:
        logger.error("Could not save Webtop signature: %s", exc)
        await query.edit_message_caption(
            caption=("⚠️ לא התקבל אישור לשמירת החתימה ב-Webtop.\n"
                     "בדקו ב-Webtop אם החתימה נשמרה לפני ניסיון נוסף."),
            reply_markup=_confirmation_markup(nonce),
        )
        return

    _pending.pop(nonce, None)
    await _delete_message_safely(query.message)
    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="✅ החתימה נשלחה ונשמרה ב-Webtop.",
        reply_markup=_completion_markup(int(pending.get("month_offset", 0))),
    )
