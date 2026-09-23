import html
from datetime import date, timedelta
from telegram import Update
from telegram.ext import ContextTypes
from handlers.auth import restricted
from handlers.menu import reply_menu
from webtop_service import webtop
import schedule_overrides as _sched_overrides
import vacation_calendar as _vacations
import schedule_times as _sched_times
import supplies as _supplies

ISRAELI_DAYS = {
    1: "ראשון", 2: "שני", 3: "שלישי",
    4: "רביעי", 5: "חמישי", 6: "שישי",
}
_SKIP = {"הפסקה", ""}

def _today_day_index() -> int:
    iso = date.today().isoweekday()  # Mon=1…Sun=7
    return iso % 7 + 1              # Sun→1, Mon→2…Fri→6


async def _lessons_for_day(day_idx: int) -> dict[int, tuple[str, str, str]]:
    """hour_num → (subject, teacher, topic) for one school day.

    API data first; the printed timetable in schedule_overrides then wins for
    any day it covers. Webtop blocks the schedule view between school years, so
    the manual sheet has to stand on its own when the API returns nothing.
    """
    hour_lessons: dict[int, tuple[str, str, str]] = {}
    try:
        data = await webtop.get_schedule(week_index=0)
        if isinstance(data, dict) and data.get("status"):
            for day in data.get("data") or []:
                if day.get("dayIndex") != day_idx:
                    continue
                for slot in day.get("hoursData") or []:
                    hour_num = slot.get("hour")
                    if not isinstance(hour_num, int):
                        continue
                    for lesson in slot.get("scheduale") or []:
                        subject = (lesson.get("subject") or "").strip()
                        if subject in _SKIP:
                            continue
                        first = lesson.get("teacherPrivateName") or ""
                        last  = lesson.get("teacherLastName") or ""
                        hour_lessons[hour_num] = (subject, f"{first} {last}".strip(), "")
                        break
    except Exception:
        pass  # the manual sheet below still stands

    manual = _sched_overrides.for_day(day_idx)
    if manual is not None:
        hour_lessons = manual
    return hour_lessons


def _with_short_day_note(day: date, text: str) -> str:
    """Append the early-finish notice on days that end before the last bell."""
    short = _vacations.short_day_on(day)
    if not short or not text:
        return text
    note = (f"{short.emoji} <b>{html.escape(short.name)}</b> — "
            f"הלימודים יסתיימו בשעה {short.ends_at}")
    if short.afterschool_closed:
        note += f"\n🏠 הצהרון סגור"
    return f"{text}\n\n{note}"


def _minutes(clock: str) -> int:
    hours, _, mins = clock.partition(":")
    return int(hours) * 60 + int(mins)


def _supplies_note(hour_lessons: dict[int, tuple[str, str, str]], when: str) -> str:
    """What to pack for the lessons actually shown, or '' when nothing is needed."""
    packed = _supplies.for_lessons(lesson for _, lesson in sorted(hour_lessons.items()))
    if not packed:
        return ""
    lines = [f"🎒 <b>מה להכניס לתיק {when}:</b>"]
    for subject, items in packed:
        lines.append(f"<b>{html.escape(subject)}</b>")
        lines += [f"• {html.escape(item)}" for item in items]
    return "\n".join(lines)


def _format_day(day_idx: int, hour_lessons: dict[int, tuple[str, str, str]],
                title: str, end_label: str, ends_at: str = "", when: str = "",
                include_supplies: bool = True) -> str:
    """Render one day: a line per lesson, breaks between, end-of-day footer.

    ends_at cuts the day short (יום הזיכרון) — lessons starting at or after it
    are dropped, and it becomes the end of the day.
    """
    hour_times = _sched_times.hour_times_for_day(day_idx)

    if ends_at:
        cutoff = _minutes(ends_at)
        hour_lessons = {
            hour: lesson for hour, lesson in hour_lessons.items()
            if _minutes(hour_times.get(hour, ("0:00", ""))[0]) < cutoff
        }

    if not hour_lessons:
        return ""

    lines = [f"{title}\n"]
    hour_times = _sched_times.hour_times_for_day(day_idx)
    last_hour  = max(hour_lessons)

    for hour_num in sorted(hour_lessons):
        subject, _, topic = hour_lessons[hour_num]
        start, end = hour_times.get(hour_num, ("", ""))
        time_str = f"{start} – {end}" if start else ""
        subject_str = html.escape(subject)
        if topic:
            subject_str += f" ({html.escape(topic)})"
        lines.append(
            f"<b>{time_str}</b> שיעור {hour_num} — {subject_str}"
        )
        if hour_num == last_hour:
            continue
        for b_start, b_end, b_label in _sched_times.breaks_after_for_day(day_idx, hour_num):
            lines.append(f"<b>{b_start} – {b_end}</b> {b_label}")

    _, day_end = hour_times.get(last_hour, ("", ""))
    day_end = ends_at or day_end
    if day_end:
        lines.append(f"\n🔔 <b>{end_label}: {day_end}</b>")

    packing = _supplies_note(hour_lessons, when) if include_supplies else ""
    if packing:
        lines.append(f"\n{packing}")

    return "\n".join(lines)


def _vacation_text(day: date, when: str) -> str:
    """Notice replacing the lesson list on a day off, or '' on a school day."""
    vac = _vacations.on_date(day)
    if not vac:
        return ""
    # Always name the return date: "tomorrow" would be ambiguous here, since
    # this same notice is rendered both for today and for tomorrow.
    lines = [
        f"{vac.emoji} <b>{when} חופשת {html.escape(vac.name)}</b>",
        f"<i>{_vacations.fmt_days_off(vac.days_off)}</i>",
    ]
    if vac.camp:
        lines.append("")
        if vac.camp.runs_on(day):
            lines.append(f"🏕️ <b>{when} יש קייטנה בצהרון</b>")
            if day < vac.camp.end:
                lines.append(f"הקייטנה נמשכת עד {html.escape(_vacations.fmt_day(vac.camp.end))}")
        else:
            lines.append(f"🏠 <b>{when} אין קייטנה בצהרון</b>")
            lines.append(_vacations.fmt_camp(vac))
    lines.append(f"\n🎒 חוזרים ללימודים ב{html.escape(_vacations.fmt_day(vac.resume))}")
    return "\n".join(lines)


async def _today_schedule_text(include_supplies: bool = True) -> str:
    today_idx = _today_day_index()
    if today_idx == 7:
        return ""
    today = date.today()
    vacation = _vacation_text(today, "היום")
    if vacation:
        return vacation
    title = (f"🗓️ <b>היום {html.escape(today.strftime('%d/%m/%Y'))} — "
             f"יום {html.escape(ISRAELI_DAYS.get(today_idx, ''))}</b>")
    short = _vacations.short_day_on(today)
    text  = _format_day(today_idx, await _lessons_for_day(today_idx), title,
                        "סיום היום", short.ends_at if short else "", "להיום",
                        include_supplies)
    return _with_short_day_note(today, text)


async def _tomorrow_schedule_text(include_supplies: bool = True) -> str:
    """Formatted schedule for tomorrow (used in the 19:00 evening message)."""
    tomorrow     = date.today() + timedelta(days=1)
    tomorrow_idx = tomorrow.isoweekday() % 7 + 1   # Sun=1…Fri=6, Sat=7

    if tomorrow_idx == 7:
        return "✡️ <b>מחר שבת — יום מנוחה 😊</b>"

    vacation = _vacation_text(tomorrow, "מחר")
    if vacation:
        return vacation

    title = (f"🗓️ <b>מחר {html.escape(tomorrow.strftime('%d/%m/%Y'))} — "
             f"יום {html.escape(ISRAELI_DAYS.get(tomorrow_idx, ''))}</b>")
    short = _vacations.short_day_on(tomorrow)
    text  = _format_day(tomorrow_idx, await _lessons_for_day(tomorrow_idx), title,
                        "סיום מחר", short.ends_at if short else "", "למחר", include_supplies)
    return _with_short_day_note(tomorrow, text)


async def _packing_for_date(day: date):
    day_idx = day.isoweekday() % 7 + 1
    if day_idx == 7 or _vacations.on_date(day):
        return []
    lessons = await _lessons_for_day(day_idx)
    if not lessons:
        raise ValueError("אין מערכת שעות זמינה להכנת רשימת ציוד")
    short = _vacations.short_day_on(day)
    if short:
        times = _sched_times.hour_times_for_day(day_idx)
        lessons = {hour: lesson for hour, lesson in lessons.items()
                   if _minutes(times.get(hour, ("0:00", ""))[0]) < _minutes(short.ends_at)}
    return _supplies.for_lessons(lesson for _, lesson in sorted(lessons.items()))


def _packing_message(title: str, groups, empty: str) -> str:
    lines = [title]
    for subject, items in groups:
        lines.append(f"\n<b>{html.escape(subject)}</b>")
        lines.extend(f"• {html.escape(item)}" for item in items)
    if not groups:
        lines.append(f"\n{empty}")
    return "\n".join(lines)


async def _evening_bag_messages(today: date) -> list[str]:
    tomorrow = today + timedelta(days=1)
    if tomorrow.isoweekday() == 6 or _vacations.on_date(tomorrow):
        return []
    previous = today
    # Compare against the last school day, including weekends and holidays.
    for _ in range(370):
        if previous.isoweekday() != 6 and not _vacations.on_date(previous):
            break
        previous -= timedelta(days=1)
    else:
        raise ValueError("לא נמצא יום לימודים קודם")
    needed = await _packing_for_date(tomorrow)
    removed = _supplies.to_remove(await _packing_for_date(previous), needed)
    remove_text = _packing_message(
        "📤 <b>מה להוציא מהתיק לקראת מחר:</b>\n"
        "לפי יום הלימודים האחרון והמערכת למחר — אם הפריטים עדיין בתיק:",
        removed, "אין ציוד מיום הלימודים האחרון שצריך להוציא.",
    )
    pack_text = _packing_message(
        "🎒 <b>מה להכניס לתיק למחר:</b>\n"
        "ודאו שכל הפריטים הבאים בתיק. מה שכבר בתיק ונדרש מחר — להשאיר.",
        needed, "אין ציוד ייעודי ברשימה למקצועות של מחר.",
    )
    return [remove_text, pack_text]


@restricted
async def tomorrow_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show tomorrow's timetable, followed by unpack and pack instructions."""
    query = update.callback_query
    if query:
        await query.answer()

    schedule_text = await _tomorrow_schedule_text(include_supplies=False)
    if not schedule_text:
        schedule_text = "🗓️ לא נמצאה מערכת שעות למחר."

    if query:
        await query.edit_message_text(schedule_text, parse_mode="HTML")
    else:
        await update.message.reply_text(schedule_text, parse_mode="HTML")

    try:
        bag_messages = await _evening_bag_messages(date.today())
    except Exception:
        bag_messages = ["🎒 לא ניתן לטעון את רשימת הציוד למחר."]

    if not bag_messages:
        bag_messages = ["🎒 אין לימודים מחר, לכן אין ציוד להוציא או להכניס לתיק."]

    chat_id = update.effective_chat.id
    for index, message in enumerate(bag_messages):
        kwargs = {"reply_markup": reply_menu()} if index == len(bag_messages) - 1 else {}
        await context.bot.send_message(
            chat_id=chat_id,
            text=message,
            parse_mode="HTML",
            **kwargs,
        )


def build_start_screen(schedule_text: str = "", prefix: str = "") -> str:
    """Canonical start-screen text: greeting + optional schedule.

    The single source of this wording — bot.py (/0) and notifier.py (19:00)
    build the same screen through here rather than repeating the string.
    """
    name = webtop.student_name or "התלמיד"
    text = f"{prefix}\n\n" if prefix else ""
    text += f"👋 שלום! בוט בית הספר של <b>{html.escape(name)}</b>\n"
    if schedule_text:
        text += f"\n{schedule_text}\n"
    return text


async def _show_start_screen(update: Update, context: ContextTypes.DEFAULT_TYPE,
                             include_supplies: bool = True):
    # Saturday check (isoweekday=6 → Israeli day 7) — show tomorrow's (Sunday) schedule instead
    if date.today().isoweekday() == 6:
        today_text = await _tomorrow_schedule_text(include_supplies=include_supplies)
    else:
        today_text = await _today_schedule_text(include_supplies=include_supplies)

    text = build_start_screen(today_text)

    if update.message:
        # The keyboard rides on this message. Now that the main screen has no
        # inline grid there is no reply_markup to compete with, so every
        # /start re-asserts the keyboard instead of relying on it having been
        # sent once. The callback path below cannot: edit_message_text takes
        # inline markup only.
        await update.message.reply_text(
            text, parse_mode="HTML", reply_markup=reply_menu()
        )
    elif update.callback_query:
        query = update.callback_query
        await query.answer()
        if query.message.photo:
            await query.message.delete()
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=text,
                parse_mode="HTML",
            )
        elif query.message.text is not None:
            # No reply_markup: editing without one clears the inline grid a
            # sub-screen left behind. Navigation lives in the fixed keyboard.
            await query.edit_message_text(text, parse_mode="HTML")
        else:
            # Telegram cannot edit a document/caption into a text message.
            # Attachment navigation therefore opens a fresh main screen.
            await context.bot.send_message(
                chat_id=query.message.chat_id,
                text=text,
                parse_mode="HTML",
            )


@restricted
async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _show_start_screen(update, context)


@restricted
async def main_screen_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the main screen without the on-demand packing list."""
    await _show_start_screen(update, context, include_supplies=False)
