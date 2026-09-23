from datetime import date

from telegram import Update
from telegram.ext import ContextTypes

from handlers.auth import restricted
from handlers.menu import BACK_MENU
import vacation_calendar


@restricted
async def vacations_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    text = vacation_calendar.format_list(date.today())

    if not query:
        await update.effective_message.reply_text(
            text, parse_mode="HTML", reply_markup=BACK_MENU
        )
        return

    await query.answer()
    if query.message.photo:
        await query.message.delete()
        await context.bot.send_message(
            chat_id=query.message.chat_id, text=text,
            parse_mode="HTML", reply_markup=BACK_MENU,
        )
    else:
        await query.edit_message_text(text, parse_mode="HTML", reply_markup=BACK_MENU)
