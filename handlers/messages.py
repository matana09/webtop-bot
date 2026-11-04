import html
import logging

from telegram import Update
from telegram.ext import ContextTypes

from handlers.auth import restricted
from handlers.menu import MESSAGE_DETAIL_NAV, MESSAGES_LIST_NAV
from handlers.signatures import signature_is_available
from webtop_service import webtop
from message_attachment import attachment_payload
from formatters import (
    _target_month,
    format_message_detail,
    message_files,
    messages_for_month,
    split_telegram_html,
)

logger = logging.getLogger(__name__)


def message_signature_state(signature) -> str | None:
    """Return the list icon state represented by Webtop's signature data."""
    if not isinstance(signature, dict):
        return None
    if signature.get("alreadySigned"):
        return "signed"
    signed_rows = signature.get("signatureDataPupils") or []
    if any(row.get("lastSign") and not row.get("isCanceled") for row in signed_rows):
        return "signed"
    if signature_is_available(signature):
        return "required"
    return None


async def _add_message_statuses(messages: list[dict]) -> list[dict]:
    """Add live signature state to the bounded set shown in Telegram."""
    decorated = []
    for message in messages:
        item = dict(message)
        message_id = str(message.get("messageId") or "")
        if message_id:
            try:
                detail = await webtop.get_message_details(message_id)
                data = (detail.get("data") or {}) if isinstance(detail, dict) else {}
                item["_signature_state"] = message_signature_state(
                    data.get("signature")
                )
            except Exception as exc:
                logger.warning(
                    "Could not load signature status for message %s: %s",
                    message_id,
                    exc,
                )
        decorated.append(item)
    return decorated


async def _edit_or_send(query, context, text: str, **kwargs) -> None:
    """Edit text callbacks, but reply when the button belongs to a document."""
    if query.message and query.message.text is not None:
        await query.edit_message_text(text, **kwargs)
    else:
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=text,
            **kwargs,
        )


async def _show_message_list(query, context, month_offset: int) -> None:
    data = await webtop.get_messages()
    messages = messages_for_month(data, month_offset)[:15]
    messages = await _add_message_statuses(messages)
    year, month = _target_month(month_offset)
    month_names = {
        1: "ינואר", 2: "פברואר", 3: "מרץ", 4: "אפריל", 5: "מאי", 6: "יוני",
        7: "יולי", 8: "אוגוסט", 9: "ספטמבר", 10: "אוקטובר", 11: "נובמבר", 12: "דצמבר",
    }
    header = f"📬 <b>הודעות — {month_names[month]} {year}</b>"
    text = f"{header}\n\nבחר הודעה לפי הנושא:" if messages else f"{header}\n\nאין הודעות בחודש זה"
    await _edit_or_send(
        query,
        context,
        text,
        parse_mode="HTML",
        reply_markup=MESSAGES_LIST_NAV(messages, month_offset),
    )


async def _show_one_message(query, context, month_offset: int, index: int) -> None:
    data = await webtop.get_messages()
    messages = messages_for_month(data, month_offset)[:15]
    if index < 0 or index >= len(messages):
        await _show_message_list(query, context, month_offset)
        return

    summary = messages[index]
    detail = await webtop.get_message_details(summary["messageId"])
    detail_data = (detail.get("data") or {}) if isinstance(detail, dict) else {}
    detail_msg = detail_data.get("messageData")
    message = {**summary, **detail_msg} if isinstance(detail_msg, dict) else summary
    text = format_message_detail(message)
    chunks = split_telegram_html(text)
    files = message_files(message)
    can_sign = signature_is_available(detail_data.get("signature"))
    detail_nav = MESSAGE_DETAIL_NAV(
        month_offset,
        message_index=index,
        can_sign=can_sign,
    )

    if not files:
        await _edit_or_send(
            query, context, chunks[0], parse_mode="HTML",
            reply_markup=detail_nav if len(chunks) == 1 else None,
        )
        for part_index, chunk in enumerate(chunks[1:], start=1):
            await context.bot.send_message(
                chat_id=query.message.chat_id, text=chunk, parse_mode="HTML",
                reply_markup=detail_nav if part_index == len(chunks) - 1 else None,
            )
        return

    downloads = []
    failures = []
    for file_info in files:
        try:
            downloads.append(await webtop.download_message_file(file_info))
        except Exception as exc:
            filename = str(file_info.get("fileName") or "קובץ מצורף")
            failures.append(filename)
            logger.warning("Could not download attachment %s: %s", filename, exc)

    for file_index, (content, filename) in enumerate(downloads):
        method, payload, continuation = attachment_payload(
            content, filename, text if file_index == 0 else text.split("\n", 1)[0]
        )
        await getattr(context.bot, method)(
            chat_id=query.message.chat_id,
            **payload,
            reply_markup=detail_nav,
        )
        for part in continuation:
            await context.bot.send_message(
                chat_id=query.message.chat_id, text=part, reply_markup=detail_nav
            )

    if downloads:
        try:
            await context.bot.delete_message(
                chat_id=query.message.chat_id, message_id=query.message.message_id
            )
        except Exception:
            logger.debug("Could not remove the previous inbox view")
    else:
        # A failed download must not hide the message body.
        await _edit_or_send(query, context, chunks[0], parse_mode="HTML", reply_markup=detail_nav)
        for chunk in chunks[1:]:
            await context.bot.send_message(chat_id=query.message.chat_id, text=chunk, parse_mode="HTML")

    if failures:
        names = "\n".join(f"• {html.escape(name)}" for name in failures)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text=(
                "⚠️ לא ניתן להוריד כרגע את הקבצים הבאים מ-Webtop. "
                "פתחו שוב את ההודעה כדי לנסות מחדש:\n"
                f"{names}"
            ),
            parse_mode="HTML",
            reply_markup=detail_nav,
        )


@restricted
async def messages_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.message and query.message.text is not None:
        await query.edit_message_text("⏳ טוען הודעות...")

    try:
        parts = query.data.split(":")
        if parts[0] == "message":
            month_offset = int(parts[1])
            await _show_one_message(query, context, month_offset, int(parts[2]))
        else:
            month_offset = int(parts[1]) if len(parts) > 1 else 0
            await _show_message_list(query, context, month_offset)
    except Exception as exc:
        await _edit_or_send(
            query,
            context,
            f"שגיאה בטעינת הודעות:\n<code>{html.escape(str(exc))}</code>",
            parse_mode="HTML",
        )
