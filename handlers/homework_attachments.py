"""Send Webtop homework attachments through Telegram instead of fragile URLs."""

import html
import io
import logging
from datetime import date as _date, timedelta
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import ContextTypes

from formatters import homework_files, homework_subject_name, split_telegram_html
from handlers.auth import restricted
from homework_card import plain_text, render_card
from webtop_service import webtop

logger = logging.getLogger(__name__)

_PHOTO_SUFFIXES = {".jpg", ".jpeg", ".png"}


def homework_week_index(target_date: _date) -> int:
    """Return Webtop's week offset for a calendar date."""
    today = _date.today()
    current_week_start = today - timedelta(days=today.isoweekday() % 7)
    target_week_start = target_date - timedelta(days=target_date.isoweekday() % 7)
    return (target_week_start - current_week_start).days // 7


def homework_files_for_day(
    data: dict, day_index: int | None = None, date_str: str | None = None
) -> list[dict]:
    """Return unique attachments for one homework day, in display order."""
    files = []
    seen = set()
    if not isinstance(data, dict) or not data.get("status"):
        return files

    for day in data.get("data") or []:
        if date_str is not None and (day.get("date") or "")[:10] != date_str:
            continue
        if date_str is None and day.get("dayIndex") != day_index:
            continue
        try:
            subject_day = _date.fromisoformat((day.get("date") or "")[:10]).isoweekday() % 7 + 1
        except ValueError:
            subject_day = day.get("dayIndex") or day_index or 0
        for slot in day.get("hoursData") or []:
            for lesson in slot.get("scheduale") or []:
                subject = homework_subject_name(lesson, subject_day)
                for file_info in homework_files(lesson):
                    key = (
                        str(file_info.get("fileUrl")),
                        str(file_info.get("fileName") or ""),
                    )
                    if key in seen:
                        continue
                    seen.add(key)
                    files.append({**file_info, "_subject": subject})
    return files


def _download_markup(week_index: int, day_index: int, file_index: int):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "⬇️ הורדה לטלפון",
            callback_data=f"hwfile:{week_index}:{day_index}:{file_index}",
        )
    ]])


async def send_homework_attachments(
    bot,
    chat_id: int,
    data: dict,
    week_index: int,
    day_index: int,
    date_str: str | None = None,
    text: str = "",
    reply_markup: InlineKeyboardMarkup | None = None,
    require_complete: bool = False,
) -> None:
    """Send the heading, image previews and lesson text as one photo message."""
    files = homework_files_for_day(data, day_index=day_index, date_str=date_str)
    failures = []
    photos = []
    documents = []
    for file_index, file_info in enumerate(files):
        source_name = str(file_info.get("fileName") or "קובץ מצורף")
        subject = str(file_info.get("_subject") or "")
        try:
            content, filename = await webtop.download_message_file(file_info)
            if Path(filename).suffix.lower() in _PHOTO_SUFFIXES:
                photos.append((file_index, content, filename))
            else:
                documents.append((content, filename, subject))
        except Exception as exc:
            failures.append(source_name)
            logger.warning("Could not send homework attachment %s: %s", source_name, exc)

    if failures and require_complete:
        raise RuntimeError('School attachments are incomplete; summary will retry')

    heading, _, body = text.partition("\n")
    body = body.strip()
    if photos:
        try:
            caption = body if len(plain_text(body)) <= 1000 else ""
            card = render_card(heading, [content for _, content, _ in photos],
                               body="" if caption else body)
            buttons = [
                [InlineKeyboardButton(
                    f"⬇️ הורדת תמונה {index + 1}",
                    callback_data=f"hwfile:{week_index}:{day_index}:{file_index}",
                )]
                for index, (file_index, _, _) in enumerate(photos)
            ]
            if reply_markup:
                buttons.extend(reply_markup.inline_keyboard)
            kwargs = {
                "chat_id": chat_id,
                "photo": InputFile(io.BytesIO(card), filename="homework.jpg"),
                "reply_markup": InlineKeyboardMarkup(buttons),
            }
            if caption:
                kwargs.update(caption=caption, parse_mode="HTML")
            await bot.send_photo(**kwargs)
        except Exception as exc:
            logger.warning("Could not build homework image card: %s", exc)
            for file_index, content, filename in photos:
                try:
                    await bot.send_photo(
                        chat_id=chat_id,
                        photo=InputFile(io.BytesIO(content), filename=filename),
                        reply_markup=_download_markup(week_index, day_index, file_index),
                    )
                except Exception as photo_exc:
                    failures.append(filename)
                    logger.warning("Could not send homework image %s: %s", filename, photo_exc)
            chunks = split_telegram_html(text)
            for index, chunk in enumerate(chunks):
                await bot.send_message(
                    chat_id=chat_id, text=chunk, parse_mode="HTML",
                    reply_markup=reply_markup if index == len(chunks) - 1 else None,
                )
    else:
        chunks = split_telegram_html(text)
        for index, chunk in enumerate(chunks):
            await bot.send_message(
                chat_id=chat_id, text=chunk, parse_mode="HTML",
                reply_markup=reply_markup if index == len(chunks) - 1 else None,
            )

    for content, filename, subject in documents:
        caption = f"📎 {html.escape(filename)}"
        if subject:
            caption += f"\n{html.escape(subject)}"
        await bot.send_document(
            chat_id=chat_id,
            document=InputFile(io.BytesIO(content), filename=filename),
            caption=caption,
            parse_mode="HTML",
        )

    if failures:
        names = "\n".join(f"• {html.escape(name)}" for name in failures)
        await bot.send_message(
            chat_id=chat_id,
            text=(
                "⚠️ לא ניתן להוריד כרגע את הקבצים הבאים מ-Webtop:\n"
                f"{names}"
            ),
            parse_mode="HTML",
        )


@restricted
async def homework_file_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send the original image as a document when Download is pressed."""
    query = update.callback_query
    await query.answer("מכין הורדה…")
    try:
        _, week_value, day_value, index_value = query.data.split(":", 3)
        week_index = int(week_value)
        day_index = int(day_value)
        file_index = int(index_value)
        data = await webtop.get_homework(week_index=week_index)
        files = homework_files_for_day(data, day_index=day_index)
        file_info = files[file_index]
        content, filename = await webtop.download_message_file(file_info)
        await context.bot.send_document(
            chat_id=query.message.chat_id,
            document=InputFile(io.BytesIO(content), filename=filename),
            caption="⬇️ הקובץ המקורי להורדה לטלפון",
        )
    except (IndexError, TypeError, ValueError) as exc:
        logger.warning("Invalid homework download request %r: %s", query.data, exc)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="⚠️ לא ניתן להכין את הקובץ להורדה. נסו לפתוח שוב את שיעורי הבית.",
        )
    except Exception as exc:
        logger.warning("Homework download failed: %s", exc)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="⚠️ ההורדה נכשלה כרגע. נסו שוב בעוד רגע.",
        )
