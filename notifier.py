"""Background polling — sends Telegram alerts for new homework / discipline events."""
import asyncio
import html
import json
import logging
import os
from datetime import date as _date, timedelta

from telegram.ext import ContextTypes

from config import ALLOWED_CHAT_IDS
from webtop_service import webtop
from formatters import homework_files, homework_subject, message_body, message_files, split_telegram_html
from message_attachment import attachment_payload
import main_screen_state
import vacation_calendar
from discipline_feed import discipline_key, legacy_discipline_key

logger = logging.getLogger(__name__)
_STATE_FILE = "notification_state.json"


# ── state persistence ─────────────────────────────────────────────────────────

def _load() -> dict:
    if os.path.exists(_STATE_FILE):
        try:
            with open(_STATE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"initialized": False, "discipline": [], "homework": [], "messages": []}


def _save(state: dict):
    try:
        temporary = _STATE_FILE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(temporary, _STATE_FILE)
    except Exception as exc:
        logger.error("Failed to save notification state: %s", exc)


# ── key helpers ───────────────────────────────────────────────────────────────

def _disc_key(ev: dict) -> str:
    return discipline_key(ev)


def _hw_key(lesson: dict, date_str: str) -> str:
    return "|".join([
        date_str,
        lesson.get("subject_name") or "",
        (lesson.get("homeWork") or "")[:80],
    ])


def _msg_key(msg: dict) -> str:
    return "|".join([
        msg.get("sendingDate") or msg.get("msgTime") or msg.get("date") or "",
        msg.get("subject") or msg.get("title") or "",
        msg.get("student_F_name") or msg.get("senderName") or "",
    ])


def _before_year_start(raw: str) -> bool:
    """True when a row predates the first day of the school year.

    The feed is asked for a week, not a date range, so the week the year opens
    in still carries the days before it — and a roll-over glitch would serve a
    whole week from last year. Neither is allowed to reach the chat.

    An unparseable date counts as current: a stray alert beats a silent drop.
    TypeError is caught too — a date field that arrives as a number would
    otherwise escape and abort the whole poll, not just the one row.
    """
    try:
        return _date.fromisoformat((raw or "")[:10]) < vacation_calendar.YEAR_FIRST_DAY
    except (ValueError, TypeError):
        return False


# ── formatters ────────────────────────────────────────────────────────────────

def _fmt_discipline(ev: dict) -> str:
    event_type = html.escape(ev.get("eventType") or "")
    subject    = html.escape(ev.get("subjectName") or "")
    teacher    = html.escape(ev.get("teacherName") or "")
    remark     = html.escape((ev.get("remark") or "")[:150])
    raw_date   = (ev.get("eventDate") or "")[:10]
    try:
        from datetime import date as _date
        d = _date.fromisoformat(raw_date)
        date_fmt = d.strftime("%d/%m/%Y")
    except Exception:
        date_fmt = raw_date

    lines = [f"📋 <b>אירוע משמעת חדש!</b> ({date_fmt})"]
    lines.append(f"<b>{event_type}</b>" + (f" — {subject}" if subject else ""))
    if teacher:
        lines.append(f"מורה: {teacher}")
    if remark:
        lines.append(f"<i>{remark}</i>")
    return "\n".join(lines)


def _fmt_message(msg: dict) -> str:
    f_name  = msg.get("student_F_name") or ""
    l_name  = msg.get("student_L_name") or ""
    sender  = html.escape(f"{f_name} {l_name}".strip() or msg.get("senderName") or "לא ידוע")
    subject = html.escape(msg.get("subject") or msg.get("title") or "ללא נושא")
    date_str = html.escape((msg.get("sendingDate") or msg.get("date") or "")[:16])
    lines = [f"📬 <b>הודעה חדשה!</b>"]
    lines.append(f"<b>{subject}</b>")
    lines.append(f"מאת: {sender}")
    if date_str:
        lines.append(f"<i>{date_str}</i>")
    body = message_body(msg)
    if body:
        lines.append(f"\n{body}")
    return "\n".join(lines)


def _attachment_delivery_key(file_info: dict) -> str:
    # Download tokens may change when message details are refreshed.
    return json.dumps([
        str(file_info.get("id") or ""),
        str(file_info.get("fileName") or file_info.get("fileUrl") or ""),
    ], ensure_ascii=False)


async def _deliver_pending_messages(bot, state: dict) -> None:
    """Retry incomplete deliveries without repeating successful text or files."""
    pending = state.setdefault("pending_messages", {})
    for key, entry in list(pending.items()):
        summary = entry["summary"]
        try:
            message_id = summary.get("messageId")
            if not message_id:
                raise RuntimeError("Inbox message ID is missing")
            detail = await webtop.get_message_details(message_id)
            detail_msg = (detail.get("data") or {}).get("messageData")
            if not isinstance(detail_msg, dict):
                raise RuntimeError("Message detail payload is missing")
            message = {**summary, **detail_msg}
            files = message_files(message)
            if message.get("filesWereAttached") and not files:
                raise RuntimeError("Webtop has not returned the attachment metadata yet")
        except Exception as exc:
            logger.warning("Message detail fetch failed; leaving it pending: %s", exc)
            continue

        text = _fmt_message(message)
        chunks = split_telegram_html(text)
        attachment_title = f"📬 <b>{html.escape(message.get('subject') or message.get('title') or 'ללא נושא')}</b>"
        complete = True
        for chat_id in ALLOWED_CHAT_IDS:
            progress = entry.setdefault("chats", {}).setdefault(
                str(chat_id), {"text_parts": 0, "files": []}
            )
            # Preserve deliveries already started by an older bot version.
            if "layout" not in progress:
                progress["layout"] = (
                    "inline" if files and not progress["text_parts"] and not progress["files"]
                    else "text"
                )
                if progress["layout"] == "inline":
                    progress["primary_file"] = _attachment_delivery_key(files[0])
                _save(state)
            try:
                for index in range(progress["text_parts"], len(chunks) if progress["layout"] == "text" else 0):
                    sent = await bot.send_message(
                        chat_id=chat_id, text=chunks[index], parse_mode="HTML"
                    )
                    main_screen_state.add_notification_msg(chat_id, sent.message_id)
                    progress["text_parts"] = index + 1
                    _save(state)
                    await asyncio.sleep(0.4)

                failures = []
                for file_info in files:
                    file_key = _attachment_delivery_key(file_info)
                    if file_key in progress["files"]:
                        continue
                    try:
                        content, filename = await webtop.download_message_file(file_info)
                        primary = progress.get("primary_file") == file_key
                        method, payload, continuation = attachment_payload(
                            content, filename, text if primary else attachment_title
                        )
                        await getattr(bot, method)(chat_id=chat_id, **payload)
                        progress["files"].append(file_key)
                        if primary:
                            progress["text_overflow"] = continuation
                        _save(state)
                    except Exception as exc:
                        complete = False
                        failures.append(str(file_info.get("fileName") or "קובץ מצורף"))
                        logger.warning("Attachment delivery failed; will retry: %s", exc)
                if progress["layout"] == "inline":
                    overflow = progress.get("text_overflow", [])
                    for index in range(progress["text_parts"], len(overflow)):
                        await bot.send_message(chat_id=chat_id, text=overflow[index])
                        progress["text_parts"] = index + 1
                        _save(state)
                if failures and not progress.get("failure_notice_sent"):
                    names = "\n".join(f"• {html.escape(name)}" for name in failures)
                    await bot.send_message(
                        chat_id=chat_id,
                        text=("⚠️ הורדת הקבצים הבאים נכשלה כרגע. "
                              "הבוט ינסה שוב אוטומטית:\n" + names),
                        parse_mode="HTML",
                    )
                    progress["failure_notice_sent"] = True
                    _save(state)
            except Exception as exc:
                complete = False
                logger.warning("Message delivery failed; will retry (%s)", type(exc).__name__)

        if complete:
            state["messages"] = list(set(state["messages"]) | {key})
            del pending[key]
            _save(state)


def _fmt_homework(lesson: dict, date_str: str) -> str:
    try:
        day_index = _date.fromisoformat(date_str[:10]).isoweekday() % 7 + 1
    except (ValueError, TypeError):
        day_index = 0
    subject = homework_subject(lesson, day_index)
    hw      = html.escape((lesson.get("homeWork") or "")[:250])
    lines = [f"📚 <b>שיעורי בית חדשים!</b>"]
    if date_str:
        lines[0] += f" ({date_str})"
    lines.append(f"<b>{subject}</b>")
    lines.append(f"✏️ {hw}")
    return "\n".join(lines)


# ── main polling job ──────────────────────────────────────────────────────────

async def check_notifications(context: ContextTypes.DEFAULT_TYPE):
    state = _load()
    seen_disc = set(state.get("discipline", []))
    seen_hw   = set(state.get("homework", []))
    seen_msgs = set(state.get("messages", []))
    first_run = not state.get("initialized", False)

    # Last year's keys can never match again now that the polls skip them —
    # dropping them here keeps the state file from growing without bound.
    seen_disc = {k for k in seen_disc if not _before_year_start(k)}
    seen_hw   = {k for k in seen_hw   if not _before_year_start(k)}
    seen_msgs = {k for k in seen_msgs if not _before_year_start(k)}
    state["pending_messages"] = {
        key: entry for key, entry in state.get("pending_messages", {}).items()
        if not _before_year_start(key)
    }

    alerts: list[str] = []
    stale: dict[str, int] = {"discipline": 0, "homework": 0, "messages": 0}

    # ── discipline ────────────────────────────────────────────────────────────
    try:
        disc_data = await webtop.get_discipline_events()
        if isinstance(disc_data, dict) and disc_data.get("status"):
            events = (disc_data.get("data") or {}).get("diciplineEvents") or []
            for ev in events:
                if _before_year_start(ev.get("eventDate") or ""):
                    stale["discipline"] += 1
                    continue
                key = _disc_key(ev)
                legacy_key = legacy_discipline_key(ev)
                already_seen = key in seen_disc or legacy_key in seen_disc
                seen_disc.add(key)
                if key != legacy_key:
                    seen_disc.discard(legacy_key)
                if not already_seen and not first_run:
                    alerts.append(_fmt_discipline(ev))
    except Exception as exc:
        logger.warning("Discipline poll failed: %s", exc)

    await asyncio.sleep(2)  # pause between SmartSchool API calls

    # ── homework ──────────────────────────────────────────────────────────────
    try:
        hw_data = await webtop.get_homework(week_index=0)
        if isinstance(hw_data, dict) and hw_data.get("status"):
            for day in hw_data.get("data") or []:
                date_str = (day.get("date") or "")[:10]
                if _before_year_start(date_str):
                    stale["homework"] += 1
                    continue
                for slot in day.get("hoursData") or []:
                    for lesson in slot.get("scheduale") or []:
                        if not lesson.get("homeWork"):
                            continue
                        key = _hw_key(lesson, date_str)
                        if key not in seen_hw:
                            seen_hw.add(key)
                            if not first_run:
                                alerts.append(_fmt_homework(lesson, date_str))
    except Exception as exc:
        logger.warning("Homework poll failed: %s", exc)

    await asyncio.sleep(2)  # pause between SmartSchool API calls

    # ── messages ──────────────────────────────────────────────────────────────
    try:
        msg_data = await webtop.get_messages()
        all_messages = []
        if isinstance(msg_data, dict) and "data" in msg_data:
            d = msg_data["data"]
            if isinstance(d, list):
                all_messages = d
        elif isinstance(msg_data, list):
            all_messages = msg_data

        for msg in all_messages:
            if not isinstance(msg, dict):
                continue
            if _before_year_start(msg.get("sendingDate") or msg.get("msgTime")
                                  or msg.get("date") or ""):
                stale["messages"] += 1
                continue
            key = _msg_key(msg)
            if key not in seen_msgs:
                if first_run:
                    seen_msgs.add(key)
                    continue

                state["pending_messages"].setdefault(
                    key, {"summary": msg, "chats": {}}
                )
    except Exception as exc:
        logger.warning("Messages poll failed: %s", exc)

    # A stream answering with nothing but last year's rows looks exactly like a
    # quiet one. Without this line a permanently dead feed is invisible.
    # The homework count is days, not homework items — the poll drops a whole
    # day at a time — so the opening week of the year reports a steady 2 while
    # it still contains the weekend before 1.9. That is expected, not a fault.
    if any(stale.values()):
        logger.info("Skipped rows dated before %s (homework counts days): %s",
                    vacation_calendar.YEAR_FIRST_DAY,
                    ", ".join(f"{k}={n}" for k, n in stale.items() if n))

    # ── save & send ───────────────────────────────────────────────────────────
    state["initialized"] = True
    state["discipline"]  = list(seen_disc)
    state["homework"]    = list(seen_hw)
    state["messages"]    = list(seen_msgs)
    _save(state)

    if first_run:
        logger.info("Notifier initialized — %d discipline, %d homework items tracked",
                    len(seen_disc), len(seen_hw))
        return

    for msg in alerts:
        for chat_id in ALLOWED_CHAT_IDS:
            try:
                for chunk in split_telegram_html(msg):
                    sent = await context.bot.send_message(
                        chat_id=chat_id, text=chunk, parse_mode="HTML"
                    )
                    main_screen_state.add_notification_msg(chat_id, sent.message_id)
                    await asyncio.sleep(0.4)  # Telegram rate limit: max 30 msg/sec
            except Exception as exc:
                logger.error("Send alert failed (%s)", type(exc).__name__)

    await _deliver_pending_messages(context.bot, state)

    if alerts:
        logger.info("Sent %d alerts", len(alerts))


# ── daily end-of-day summary ──────────────────────────────────────────────────

async def _summary_homework(week_index: int = 0) -> dict:
    """Use the shared bounded retries instead of adding a second retry loop."""
    return await webtop.get_homework(week_index=week_index)


async def _build_daily_summary_payload(
    summary_date: _date | None = None,
    require_complete: bool = False,
) -> tuple[str, dict]:
    """Build one day's summary and return the homework data used for it."""
    summary_date = summary_date or _date.today()
    summary_date_str = summary_date.isoformat()
    current_week_start = _date.today() - timedelta(days=_date.today().isoweekday() % 7)
    summary_week_start = summary_date - timedelta(days=summary_date.isoweekday() % 7)
    week_index = (summary_week_start - current_week_start).days // 7
    _DAYS = {1: "ראשון", 2: "שני", 3: "שלישי", 4: "רביעי", 5: "חמישי", 6: "שישי", 7: "שבת"}
    day_name = _DAYS.get(summary_date.isoweekday() % 7 + 1, "")
    lines = [f"📋 <b>סיכום יום {day_name} {summary_date.strftime('%d/%m/%Y')}</b>\n"]

    # ── lessons + topics + homework ───────────────────────────────────────────
    hw_data: dict = {}
    try:
        hw_data = await _summary_homework(week_index)
        if not (isinstance(hw_data, dict) and hw_data.get('status') and isinstance(hw_data.get('data'), list)):
            raise RuntimeError('School homework feed is unavailable')
        if not any((day.get('date') or '')[:10] == summary_date_str for day in hw_data['data']):
            raise RuntimeError('School homework feed does not contain the requested day')
        entries = []
        if isinstance(hw_data, dict) and hw_data.get("status"):
            for day in hw_data.get("data") or []:
                if (day.get("date") or "")[:10] != summary_date_str:
                    continue
                for slot in day.get("hoursData") or []:
                    for lesson in slot.get("scheduale") or []:
                        subject = homework_subject(lesson, summary_date.isoweekday() % 7 + 1)
                        topic   = html.escape((lesson.get("descClass") or "").strip())
                        hw      = html.escape((lesson.get("homeWork") or "").strip())
                        has_files = bool(homework_files(lesson))
                        if not subject:
                            continue
                        if not topic and not hw and not has_files:
                            continue
                        block = [f"{len(entries) + 1}. <b>{subject}</b>"]
                        if topic:
                            block.append(f"   📖 נושא שיעור: {topic[:200]}")
                        if hw:
                            block.append(f"   ✏️ שיעורי בית: {hw[:200]}")
                        entries.append("\n".join(block))

        if entries:
            lines.append("\n\n".join(entries))
        else:
            lines.append("📚 אין שיעורי בית או נושאי שיעור ליום זה 🎉")
    except Exception as exc:
        logger.warning("Daily summary homework failed: %s", exc)
        if require_complete:
            raise RuntimeError('School homework data is incomplete; summary will retry') from None
        lines.append("📚 שגיאה בטעינת שיעורי בית")

    # ── disciplinary incidents + מילות טוב ──────────────────────────────────
    try:
        disc_data = await webtop.get_discipline_events()
        if not (isinstance(disc_data, dict) and disc_data.get('status') and isinstance(disc_data.get('data'), dict)):
            raise RuntimeError('School event feed is unavailable')
        good_words = []
        incidents = []
        if isinstance(disc_data, dict) and disc_data.get("status"):
            events = (disc_data.get("data") or {}).get("diciplineEvents") or []
            for ev in events:
                if (ev.get("eventDate") or "")[:10] != summary_date_str:
                    continue
                event_type = ev.get("eventType") or ""
                subject = html.escape(ev.get("subjectName") or "")
                teacher = html.escape(ev.get("teacherName") or "")
                remark  = html.escape((ev.get("remark") or "").strip())
                entry   = f"  • <b>{html.escape(event_type or 'אירוע')}</b>"
                details = " — ".join(value for value in (subject, teacher) if value)
                if details:
                    entry += f" — {details}"
                if remark:
                    entry += f"\n     <i>{remark[:300]}</i>"
                if "טוב" in event_type or "מילה" in event_type or "חיובי" in event_type:
                    entry = entry.replace("  •", "  🌟", 1)
                    good_words.append(entry)
                else:
                    incidents.append(entry)
        if incidents:
            lines.append("\n⚠️ <b>אירועי משמעת:</b>")
            lines.extend(incidents)
        if good_words:
            lines.append("\n⭐ <b>מילות טוב:</b>")
            lines.extend(good_words)
    except Exception as exc:
        logger.warning("Daily summary discipline failed: %s", exc)
        if require_complete:
            raise RuntimeError('School event data is incomplete; summary will retry') from None
        lines.append('\n⚠️ לא ניתן לטעון כרגע את המילים הטובות ואירועי המשמעת.')

    return "\n".join(lines), hw_data


async def _build_daily_summary(summary_date: _date | None = None) -> str:
    """Build one day's summary text: lessons + topics + homework + מילות טוב."""
    text, _ = await _build_daily_summary_payload(summary_date)
    return text


async def send_daily_summary(context: ContextTypes.DEFAULT_TYPE):
    """Send today's summary at 17:00 (Sun–Fri, school days only)."""
    today = _date.today()
    if today.isoweekday() == 6:  # Saturday — skip
        return
    if vacation_calendar.on_date(today):  # no school day to summarise
        return
    strict = bool(getattr(context, 'require_complete_school_data', False))
    if strict:
        text, homework_data = await _build_daily_summary_payload(today, require_complete=True)
    else:
        text, homework_data = await _build_daily_summary_payload(today)
    from handlers.homework_attachments import (
        homework_week_index,
        send_homework_attachments,
    )
    for chat_id in ALLOWED_CHAT_IDS:
        try:
            await send_homework_attachments(
                context.bot,
                chat_id,
                homework_data,
                homework_week_index(today),
                today.isoweekday() % 7 + 1,
                date_str=today.isoformat(),
                text=text,
                **({'require_complete': True} if strict else {}),
            )
        except Exception as exc:
            logger.error("Daily summary send failed (%s)", type(exc).__name__)


# ── evening schedule (19:00) ──────────────────────────────────────────────────

async def _build_evening_start_screen(today: _date | None = None) -> str:
    """Build start-screen with TOMORROW's schedule for the 19:00 message."""
    from handlers.start import _tomorrow_schedule_text, build_start_screen

    return build_start_screen(await _tomorrow_schedule_text(include_supplies=False, today=today))


async def _build_evening_messages(today: _date) -> list[str]:
    """Shared content for the 19:00 notification and requests for tomorrow."""
    from handlers.start import _evening_bag_messages

    text = await _build_evening_start_screen(today)
    # One-time parent notice for the 3 November evening message only.
    if today.isoformat() == "2026-11-03":
        text += (
            "\n\nכיתתנו תצא מחר למרכז מיה – "
            "<b>מרכז הדרכה לרכיבה נכונה על אופניים</b>🚴‍♀️🚴‍♂️\n"
            "ביום רביעי ה4/11 מהשעה 10:00\n\n"
            "<b>לכל מפגש יש להביא</b>:\n"
            "----------------\n"
            "אוכל, מים, חטיף, נעליים סגורות (לא נעלי בובה) וכובע שמש.\n\n"
            "<b>לבנות</b> – להגיע עם קוקו נמוך (כדי שהקסדה תשב בצורה תקינה) "
            "<b>מומלץ להגיע עם מכנסיים למען הנוחות</b>\n\n"
            "מערכת רגילה למעט שיעורים 3,4,5 + תיק קטן."
        )
    try:
        bag_messages = await _evening_bag_messages(today)
    except Exception as exc:
        logger.warning("Evening packing list failed: %s", exc)
        bag_messages = ["🎒 לא ניתן לטעון את רשימת הציוד למחר. נסו לפתוח שוב את מערכת השעות."]
    return [text, *bag_messages]


async def send_evening_schedule(context: ContextTypes.DEFAULT_TYPE):
    """At 19:00 send full start screen — appears after the 17:00 daily summary."""
    # This screen arrives unprompted and no longer carries an inline grid, so it
    # brings the fixed keyboard with it: a chat that has never sent /start would
    # otherwise get a message with no way to navigate anywhere.
    from handlers.menu import reply_menu

    today = _date.today()
    if today.isoweekday() == 5:  # Friday — tomorrow is Shabbat, skip
        return
    # Mid-vacation there is nothing to say — the notice goes out on the eve of
    # the first day off, and the schedule returns on the eve of the first day back.
    tomorrow = today + timedelta(days=1)
    if vacation_calendar.on_date(tomorrow) and vacation_calendar.on_date(today):
        return
    messages = await _build_evening_messages(today)
    for chat_id in ALLOWED_CHAT_IDS:
        try:
            for message in messages:
                for chunk in split_telegram_html(message):
                    await context.bot.send_message(
                        chat_id=chat_id, text=chunk,
                        parse_mode="HTML", reply_markup=reply_menu(),
                    )
        except Exception as exc:
            logger.error("Evening schedule send failed (%s)", type(exc).__name__)
