"""Convert raw Webtop API responses to Telegram HTML messages."""
import html
import json
import logging
import re
from datetime import date, timedelta
from html.parser import HTMLParser
from typing import Any
from schedule_overrides import apply as _apply_schedule_overrides
from schedule_overrides import for_day as _schedule_for_day

logger = logging.getLogger(__name__)

ISRAELI_DAYS = {
    1: "ראשון", 2: "שני", 3: "שלישי",
    4: "רביעי", 5: "חמישי", 6: "שישי",
}


def e(text: Any) -> str:
    return html.escape(str(text) if text is not None else "")




class _MessageTextParser(HTMLParser):
    """Turn Webtop's rich HTML message body into readable plain text."""

    _BREAK_TAGS = {"br", "div", "p", "li", "tr", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in self._BREAK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._BREAK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def message_body(msg: dict, limit: int | None = None) -> str:
    """Extract and sanitize a full Webtop message body for Telegram HTML."""
    raw = msg.get("messageContent") or msg.get("content") or msg.get("message") or msg.get("text") or ""
    if not raw:
        return ""
    parser = _MessageTextParser()
    try:
        parser.feed(str(raw))
        text = "".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", str(raw))
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n(?:\s*\n)+", "\n\n", text).strip()
    if limit is not None and len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return e(text)


def split_telegram_html(text: str, limit: int = 3900) -> list[str]:
    """Split formatted output at paragraph/word boundaries for Telegram."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(paragraph) > limit:
            cut = paragraph.rfind("\n", 0, limit)
            if cut < limit // 2:
                cut = paragraph.rfind(" ", 0, limit)
            if cut < limit // 2:
                cut = limit
            chunks.append(paragraph[:cut].rstrip())
            paragraph = paragraph[cut:].lstrip()
        current = paragraph
    if current:
        chunks.append(current)
    return chunks


# ── Schedule ──────────────────────────────────────────────────────────────────

_DAY_LABELS = {1: "א׳", 2: "ב׳", 3: "ג׳", 4: "ד׳", 5: "ה׳", 6: "ו׳"}
_SKIP_SUBJECTS = {"הפסקה", ""}


def _trunc(text: str, n: int) -> str:
    """Truncate Hebrew string to n chars (for table cells)."""
    return text[:n] if len(text) > n else text


def _schedule_matrix(data: Any) -> tuple[dict, set[int]]:
    """Use the printed timetable for text views, just as the PNG/daily views do."""
    days = (data.get("data") or []) if isinstance(data, dict) and data.get("status") else []
    matrix: dict[int, dict[int, tuple[str, str, str]]] = {}
    day_indices: set[int] = set()
    for day in days:
        day_idx = day.get("dayIndex", 0)
        if day_idx not in _DAY_LABELS:
            continue
        day_indices.add(day_idx)
        for slot in day.get("hoursData") or []:
            hour_num = slot.get("hour")
            if hour_num is None:
                continue
            schedule = slot.get("scheduale") or []
            for lesson in schedule:
                subject = (lesson.get("subject") or "").strip()
                if subject in _SKIP_SUBJECTS:
                    continue
                teacher = f"{lesson.get('teacherPrivateName') or ''} {lesson.get('teacherLastName') or ''}".strip()
                matrix.setdefault(hour_num, {})[day_idx] = (subject, teacher, "")
                break  # first real subject per slot

    _apply_schedule_overrides(matrix, day_indices)
    return matrix, day_indices


def format_schedule(data: Any, week_index: int = 0) -> str:
    """Table view: rows=hours, columns=days. Falls back to classic on error."""
    label = "השבוע" if week_index == 0 else f"שבוע {week_index:+d}"
    matrix, day_indices = _schedule_matrix(data)
    if not matrix:
        return format_schedule_classic(data, week_index)

    sorted_days = sorted(day_indices)
    sorted_hours = sorted(matrix.keys())

    # Column width: 5 Hebrew chars + 1 space separator
    CW = 5
    SEP = " "

    # Header: "ש׳  א׳    ב׳    ג׳  ..."
    header = "שע" + SEP + SEP.join(_DAY_LABELS[d].ljust(CW) for d in sorted_days)
    divider = "─" * len(header)

    rows = [header, divider]
    for hour in sorted_hours:
        cells = []
        for d in sorted_days:
            cell = matrix.get(hour, {}).get(d)
            subj = cell[0] if cell else ""
            cells.append(_trunc(subj, CW).ljust(CW) if subj else "·" * 3 + "  ")
        rows.append(f"{hour:<2}" + SEP + SEP.join(cells))

    table = "\n".join(rows)
    text = f"🗓️ <b>מערכת שעות - {e(label)}</b>\n\n<pre>{html.escape(table)}</pre>"
    # Unit names do not fit the compact table cells. Show each once per day.
    topics = []
    for day_idx in sorted_days:
        day_topics = dict.fromkeys(
            (cell[0], cell[2]) for hour in sorted_hours
            if (cell := matrix[hour].get(day_idx)) and cell[2]
        )
        for subject, topic in day_topics:
            topics.append(f"<b>יום {e(ISRAELI_DAYS[day_idx])}:</b> {e(subject)} — {e(topic)}")
    return text + ("\n\n" + "\n".join(topics) if topics else "")


def format_schedule_classic(data: Any, week_index: int = 0) -> str:
    """List-per-day fallback using the same printed timetable as the image."""
    label = "השבוע" if week_index == 0 else f"שבוע {week_index:+d}"
    matrix, day_indices = _schedule_matrix(data)
    if not matrix:
        return f"🗓️ <b>מערכת שעות - {e(label)}</b>\n\nלא נמצאו שיעורים"

    lines = [f"🗓️ <b>מערכת שעות - {e(label)}</b>\n"]

    for day_idx in sorted(day_indices):
        day_name = ISRAELI_DAYS.get(day_idx, f"יום {day_idx}")
        lines.append(f"\n<b>יום {e(day_name)}:</b>")

        has_lessons = False
        for hour_num in sorted(matrix):
            cell = matrix[hour_num].get(day_idx)
            if not cell:
                continue
            subject, teacher, topic = cell
            line = f"  <code>{hour_num}.</code> {e(subject)}"
            if topic:
                line += f" ({e(topic)})"
            if teacher:
                line += f" — {e(teacher)}"
            lines.append(line)
            has_lessons = True

        if not has_lessons:
            lines.append("  אין שיעורים")

    return "\n".join(lines)


# ── Homework + Lessons ────────────────────────────────────────────────────────

def homework_subject_name(lesson: dict, day_index: int) -> str:
    """Use the subject returned by Webtop without assuming a class timetable."""
    return (lesson.get("subject_name") or "").strip()


def homework_subject(lesson: dict, day_index: int) -> str:
    """Return an HTML-safe heading including the day's timetable unit."""
    subject = homework_subject_name(lesson, day_index)
    topics = {
        topic for scheduled_subject, _, topic in (_schedule_for_day(day_index) or {}).values()
        if scheduled_subject == subject and topic
    }
    if len(topics) == 1:
        return e(f"{subject} ({next(iter(topics))})")
    return e(subject)


def message_files(message: dict) -> list[dict]:
    """Return unique downloadable files from a full inbox message."""
    result = []
    seen = set()
    for collection in ("filesList", "files", "attachments"):
        for item in message.get(collection) or []:
            if not isinstance(item, dict) or not item.get("fileUrl"):
                continue
            key = (str(item["fileUrl"]), str(item.get("fileName") or ""))
            if key not in seen:
                seen.add(key)
                result.append(item)
    return result


def homework_files(lesson: dict) -> list[dict]:
    """Return unique homework attachments that the bot can fetch itself."""
    result = []
    seen = set()
    for file_info in lesson.get("files") or []:
        if not isinstance(file_info, dict) or not file_info.get("fileUrl"):
            continue
        key = (str(file_info.get("fileUrl")), str(file_info.get("fileName") or ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(file_info)
    return result


def format_homework(data: Any) -> str:
    if not isinstance(data, dict) or not data.get("status"):
        err = e(data.get("errorDescription", "שגיאה") if isinstance(data, dict) else data)
        return f"📚 <b>שיעורי בית</b>\n\nשגיאה: {err}"

    days = data.get("data") or []
    if not days:
        return "📚 <b>שיעורי בית ונושאי שיעור</b>\n\nלא נמצא מידע השבוע"

    lines = ["📚 <b>שיעורי בית ונושאי שיעור</b>\n"]

    for day in days:
        day_idx = day.get("dayIndex", 0)
        day_name = ISRAELI_DAYS.get(day_idx, f"יום {day_idx}")
        date_str = (day.get("date") or "")[:10]

        day_lines = []
        entry_num = 0
        for slot in day.get("hoursData") or []:
            for lesson in slot.get("scheduale") or []:
                subject = homework_subject(lesson, day_idx)
                teacher = e(lesson.get("teacher") or "")
                topic = e(lesson.get("descClass") or "")
                hw = e(lesson.get("homeWork") or "")

                if not topic and not hw:
                    continue

                entry_num += 1
                line = f"  <code>{entry_num}.</code> <b>{subject}</b>"
                if teacher:
                    line += f" <i>({teacher})</i>"
                day_lines.append(line)
                if topic:
                    day_lines.append(f"    📖 <b>נושא שיעור:</b> {topic[:150]}")
                if hw:
                    day_lines.append(f"    ✏️ <b>שיעורי בית:</b> {hw[:200]}")

        if day_lines:
            lines.append(f"\n<b>יום {e(day_name)}</b> {e(date_str)}:")
            lines.extend(day_lines)

    if len(lines) == 1:
        lines.append("\nלא נמצאו נושאי שיעור או שיעורי בית השבוע")

    return "\n".join(lines)


def format_homework_day(data: Any, day_index: int) -> str:
    """Show homework for a single day with clean formatting."""
    if not isinstance(data, dict) or not data.get("status"):
        err = e(data.get("errorDescription", "שגיאה") if isinstance(data, dict) else data)
        return f"📚 <b>שיעורי בית</b>\n\nשגיאה: {err}"

    days = data.get("data") or []
    day_name = ISRAELI_DAYS.get(day_index, f"יום {day_index}")

    # Find the requested day
    day_data = None
    for day in days:
        if day.get("dayIndex") == day_index:
            day_data = day
            break

    if day_data is None:
        return f"📚 <b>שיעורי בית — יום {e(day_name)}</b>\n\nאין נתונים ליום זה"

    # Format date as DD/MM
    raw_date = (day_data.get("date") or "")[:10]
    try:
        d = date.fromisoformat(raw_date)
        date_fmt = d.strftime("%d/%m")
    except Exception:
        date_fmt = raw_date

    lines = [f"📚 <b>שיעורי בית — יום {e(day_name)} {e(date_fmt)}</b>\n"]

    entries = []
    entry_num = 0
    for slot in day_data.get("hoursData") or []:
        for lesson in slot.get("scheduale") or []:
            subject = homework_subject(lesson, day_index)
            topic = e(lesson.get("descClass") or "")
            hw = e(lesson.get("homeWork") or "")
            has_files = bool(homework_files(lesson))

            if not topic and not hw and not has_files:
                continue

            entry_num += 1
            entry_lines = [f"{entry_num}. <b>{subject}</b>"]
            if topic:
                entry_lines.append(f"   📖 <b>נושא שיעור:</b> {topic[:150]}")
            if hw:
                entry_lines.append(f"   ✏️ <b>שיעורי בית:</b> {hw[:200]}")
            entries.append("\n".join(entry_lines))

    if not entries:
        lines.append("אין שיעורי בית או נושאי שיעור ביום זה")
    else:
        lines.append("\n\n".join(entries))

    return "\n".join(lines)


# ── Notifications ─────────────────────────────────────────────────────────────

def format_notifications(data: Any) -> str:
    items = []
    if isinstance(data, dict):
        for key in ("data", "notifications", "items", "list"):
            v = data.get(key)
            if isinstance(v, list):
                items = v
                break
    elif isinstance(data, list):
        items = data

    if not items:
        # The payload goes to the log, not to the chat: an empty inbox is a
        # normal state, and dumping the envelope at the user makes it look
        # like a failure.
        logger.warning("Notification response contained no items")
        return "🔔 <b>התראות</b>\n\nאין התראות חדשות"

    lines = [f"🔔 <b>התראות</b> ({len(items)})\n"]
    for item in items[:15]:
        if not isinstance(item, dict):
            continue
        msg = e(item.get("message") or item.get("text") or item.get("content") or item.get("title") or str(item))
        date_str = e(item.get("date") or item.get("time") or item.get("createdAt") or "")
        lines.append(f"• {msg[:200]}")
        if date_str:
            lines.append(f"  <i>{date_str}</i>")

    return "\n".join(lines)


# ── Messages ──────────────────────────────────────────────────────────────────

_MONTH_NAMES_HE = {
    1: "ינואר", 2: "פברואר", 3: "מרץ", 4: "אפריל",
    5: "מאי", 6: "יוני", 7: "יולי", 8: "אוגוסט",
    9: "ספטמבר", 10: "אוקטובר", 11: "נובמבר", 12: "דצמבר",
}


def _target_month(month_offset: int = 0) -> tuple[int, int]:
    """Return (year, month) for the given offset from today."""
    today = date.today()
    month = today.month + month_offset
    year = today.year
    while month < 1:
        month += 12
        year -= 1
    while month > 12:
        month -= 12
        year += 1
    return year, month


def _parse_msg_date(msg: dict) -> date | None:
    raw = msg.get("sendingDate") or msg.get("msgTime") or msg.get("date") or ""
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return date.fromisoformat(raw[:10]) if fmt == "%Y-%m-%d" else \
                   date(*[int(x) for x in raw[:10].replace("/", "-").split("-")][::-1] if "/" in raw[:10] else
                        [int(x) for x in raw[:10].split("-")])
        except Exception:
            continue
    return None


def message_date_label(msg: dict) -> str:
    """Return a compact, consistent date for an inbox message."""
    parsed = _parse_msg_date(msg)
    return f"{parsed.day}/{parsed.month}/{parsed:%y}" if parsed else ""


def messages_for_month(data: Any, month_offset: int = 0) -> list[dict]:
    """Return inbox rows belonging to the requested month."""
    year, month = _target_month(month_offset)
    if isinstance(data, dict) and isinstance(data.get("data"), list):
        all_messages = data["data"]
    elif isinstance(data, list):
        all_messages = data
    else:
        return []
    result = []
    for msg in all_messages:
        if not isinstance(msg, dict):
            continue
        parsed = _parse_msg_date(msg)
        if parsed is None or (parsed.year == year and parsed.month == month):
            result.append(msg)
    return result


def format_message_detail(msg: dict) -> str:
    """Format one complete inbox message."""
    f_name = msg.get("privateName") or msg.get("student_F_name") or ""
    l_name = msg.get("lastName") or msg.get("student_L_name") or ""
    sender = e(f"{f_name} {l_name}".strip() or msg.get("senderName") or msg.get("sender") or "לא ידוע")
    subject = e(msg.get("subject") or msg.get("title") or "ללא נושא")
    date_str = e(msg.get("sendingDate") or msg.get("msgTime") or msg.get("date") or "")
    lines = [f"📬 <b>{subject}</b>", f"מאת: {sender}"]
    if date_str:
        lines.append(f"<i>{date_str[:16]}</i>")
    body = message_body(msg)
    if body:
        lines.append(f"\n{body}")
    return "\n".join(lines)


def format_messages(data: Any, month_offset: int = 0) -> str:
    year, month = _target_month(month_offset)
    month_label = f"{_MONTH_NAMES_HE[month]} {year}"

    all_messages = []
    if isinstance(data, dict) and "data" in data:
        d = data["data"]
        if isinstance(d, list):
            all_messages = d
    elif isinstance(data, list):
        all_messages = data

    if not all_messages:
        logger.warning("Message response contained no items")
        return "📬 <b>הודעות</b>\n\nאין הודעות"

    messages = messages_for_month(all_messages, month_offset)

    header = f"📬 <b>הודעות — {e(month_label)}</b>"
    if not messages:
        return f"{header}\n\nאין הודעות בחודש זה"

    lines = [f"{header} ({len(messages)})\n"]
    for msg in messages[:15]:
        f_name = msg.get("student_F_name", "")
        l_name = msg.get("student_L_name", "")
        sender = e(f"{f_name} {l_name}".strip() or msg.get("senderName") or msg.get("sender") or "לא ידוע")
        subject = e(msg.get("subject") or msg.get("title") or "ללא נושא")
        date_str = e(msg.get("sendingDate") or msg.get("msgTime") or msg.get("date") or "")
        is_read = msg.get("hasRead") or msg.get("is_read") or msg.get("read", False)

        icon = "📩" if is_read else "📨"
        lines.append(f"{icon} <b>{subject}</b>")
        lines.append(f"   מאת: {sender}")
        if date_str:
            lines.append(f"   <i>{date_str[:16]}</i>")
        body = message_body(msg)
        if body:
            lines.append(f"\n{body}")
        lines.append("")

    return "\n".join(lines)


# ── Discipline ────────────────────────────────────────────────────────────────

def _week_range() -> tuple[date, date]:
    """Return (sunday, saturday) of current Israeli week."""
    today = date.today()
    # weekday(): Mon=0 … Sun=6
    days_since_sunday = (today.weekday() + 1) % 7
    sunday = today - timedelta(days=days_since_sunday)
    saturday = sunday + timedelta(days=6)
    return sunday, saturday


def format_discipline(data: Any) -> str:
    if not isinstance(data, dict) or not data.get("status"):
        err = e(data.get("errorDescription", "שגיאה") if isinstance(data, dict) else data)
        return f"📋 <b>אירועי שיעור</b>\n\nשגיאה: {err}"

    inner = data.get("data") or {}
    all_events = inner.get("diciplineEvents") or []

    # Filter to current week only
    week_start, week_end = _week_range()
    events = []
    for ev in all_events:
        raw_date = (ev.get("eventDate") or "")[:10]
        try:
            ev_date = date.fromisoformat(raw_date)
            if week_start <= ev_date <= week_end:
                events.append((ev_date, ev))
        except ValueError:
            pass

    events.sort(key=lambda x: x[0])

    week_str = f"{week_start.strftime('%d/%m/%Y')} – {week_end.strftime('%d/%m/%Y')}"
    lines = [f"📋 <b>אירועי שיעור השבוע</b>\n<i>{week_str}</i>\n"]

    if not events:
        lines.append("לא נמצאו אירועים השבוע")
        return "\n".join(lines)

    for ev_date, ev in events:
        day_name = ISRAELI_DAYS.get(ev_date.isoweekday() % 7 + 1, "")
        date_fmt = ev_date.strftime("%d/%m/%Y")
        event_type = e(ev.get("eventType") or "")
        subject = e(ev.get("subjectName") or "")
        teacher = e(ev.get("teacherName") or "")
        remark = e(ev.get("remark") or "")

        study_group = f"{subject} - {teacher}" if subject and teacher else subject or teacher

        lines.append(f"• <b>{event_type}</b> — יום {e(day_name)}, {date_fmt}")
        if study_group:
            lines.append(f"  {study_group}")
        if remark:
            lines.append(f"  <i>{remark[:150]}</i>")

    return "\n".join(lines)


# ── Grades ────────────────────────────────────────────────────────────────────

def format_grades(data: Any) -> str:
    if not isinstance(data, dict) or not data.get("status"):
        err = e(data.get("errorDescription", "שגיאה") if isinstance(data, dict) else data)
        return f"📊 <b>ציונים</b>\n\nשגיאה: {err}"

    items = data.get("data") or []
    if not items:
        return "📊 <b>ציונים</b>\n\nלא נמצאו ציונים"

    # Group by subject
    by_subject: dict[str, list] = {}
    for item in items:
        if item.get("isDeleted"):
            continue
        subj = item.get("subject") or "כללי"
        by_subject.setdefault(subj, []).append(item)

    lines = ["📊 <b>ציונים</b>\n"]

    for subject, evals in sorted(by_subject.items()):
        lines.append(f"<b>{e(subject)}</b>")
        for ev in sorted(evals, key=lambda x: x.get("date") or ""):
            title     = e(ev.get("title") or "")
            ev_type   = e(ev.get("type") or "")
            raw_date  = (ev.get("date") or "")[:10]
            grade     = ev.get("grade")
            grade_tr  = ev.get("gradeTranslation")
            assessment = ev.get("assessment")
            remark    = e(ev.get("remark") or "")

            try:
                d = date.fromisoformat(raw_date)
                date_fmt = d.strftime("%d/%m/%Y")
            except Exception:
                date_fmt = raw_date

            # Grade display
            if grade is not None:
                grade_str = f"<b>{e(str(grade))}</b>"
            elif grade_tr:
                grade_str = f"<b>{e(grade_tr)}</b>"
            elif assessment:
                grade_str = f"<b>{e(assessment)}</b>"
            else:
                grade_str = "<i>טרם נמסר</i>"

            line = f"  • {e(title)}"
            if ev_type:
                line += f" <i>({ev_type})</i>"
            line += f" — {date_fmt} → {grade_str}"
            lines.append(line)
            if remark:
                lines.append(f"    💬 <i>{remark[:150]}</i>")
        lines.append("")

    return "\n".join(lines).rstrip()
