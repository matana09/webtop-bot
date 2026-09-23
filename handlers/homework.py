import html
from datetime import date as _date
from telegram import Update
from telegram.ext import ContextTypes
from handlers.auth import restricted
from handlers.menu import HOMEWORK_NAV
from webtop_service import webtop
from formatters import format_homework_day
from handlers.homework_attachments import send_homework_attachments


def _today_day_index() -> int:
    """Return Israeli day index: Sun=1, Mon=2 ... Fri=6."""
    iso = _date.today().isoweekday()  # Mon=1 ... Sun=7
    day = iso % 7 + 1                # Sun→1, Mon→2 ... Fri→6
    return max(1, min(6, day))


@restricted
async def homework_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    parts = query.data.split(":")
    try:
        week_index = int(parts[1])
    except (IndexError, ValueError):
        week_index = 0

    try:
        day_index = int(parts[2])
        if day_index == 0:  # 0 = today
            day_index = _today_day_index()
    except (IndexError, ValueError):
        day_index = _today_day_index()

    day_index = max(1, min(6, day_index))

    loading = query.message
    try:
        await query.edit_message_text("⏳ טוען שיעורי בית...")
    except Exception:
        # A previous day with images is a photo message, not editable as text.
        loading = await context.bot.send_message(
            chat_id=query.message.chat_id, text="⏳ טוען שיעורי בית..."
        )

    try:
        data = await webtop.get_homework(week_index=week_index)
        text = format_homework_day(data, day_index)
    except Exception as exc:
        text = f"שגיאה בטעינת שיעורי בית:\n<code>{html.escape(str(exc))}</code>"
        data = {}

    if len(text) > 4000:
        text = text[:4000] + "\n<i>...קוצר</i>"

    # Replace the loading/previous-day message with the unified day card.
    try:
        await context.bot.delete_message(
            chat_id=query.message.chat_id,
            message_id=query.message.message_id,
        )
    except Exception:
        pass
    if loading.message_id != query.message.message_id:
        try:
            await context.bot.delete_message(
                chat_id=query.message.chat_id,
                message_id=loading.message_id,
            )
        except Exception:
            pass

    await send_homework_attachments(
        context.bot,
        query.message.chat_id,
        data,
        week_index,
        day_index,
        text=text,
        reply_markup=HOMEWORK_NAV(week_index, day_index),
    )
