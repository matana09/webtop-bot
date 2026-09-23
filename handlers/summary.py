"""On-demand access to the same daily summary sent at 17:00."""

from datetime import date as _date

from telegram import Update
from telegram.ext import ContextTypes

from handlers.auth import restricted
from handlers.menu import SUMMARY_NAV
from notifier import _build_daily_summary_payload
from handlers.homework_attachments import homework_week_index, send_homework_attachments


def _summary_date(callback_data: str) -> _date:
    try:
        prefix, value = callback_data.split(":", 1)
        if prefix == "summary":
            return _date.fromisoformat(value)
    except (AttributeError, TypeError, ValueError):
        pass
    return _date.today()


@restricted
async def summary_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query:
        await query.answer()
        summary_date = _summary_date(getattr(query, "data", "summary"))
        loading = query.message
        try:
            await query.edit_message_text("⏳ מכין סיכום יום...")
        except Exception:
            loading = await context.bot.send_message(
                chat_id=update.effective_chat.id, text="⏳ מכין סיכום יום..."
            )
    else:
        summary_date = _date.today()
        loading = await update.message.reply_text("⏳ מכין סיכום יום...")

    text, homework_data = await _build_daily_summary_payload(summary_date)
    navigation = SUMMARY_NAV(summary_date)

    try:
        await context.bot.delete_message(
            chat_id=update.effective_chat.id,
            message_id=loading.message_id,
        )
    except Exception:
        pass
    if query and loading.message_id != query.message.message_id:
        try:
            await context.bot.delete_message(
                chat_id=update.effective_chat.id,
                message_id=query.message.message_id,
            )
        except Exception:
            pass

    await send_homework_attachments(
        context.bot,
        update.effective_chat.id,
        homework_data,
        homework_week_index(summary_date),
        summary_date.isoweekday() % 7 + 1,
        date_str=summary_date.isoformat(),
        text=text,
        reply_markup=navigation,
    )
