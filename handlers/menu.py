"""Shared menu keyboard."""
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from formatters import message_date_label

SCHEDULE_NAV = lambda week: InlineKeyboardMarkup([
    [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
])

def HOMEWORK_NAV(week: int, day: int) -> InlineKeyboardMarkup:
    # Previous day: if Sunday (1) → go to previous week Friday (6)
    if day <= 1:
        prev_cb = f"homework:{week - 1}:6"
    else:
        prev_cb = f"homework:{week}:{day - 1}"
    # Next day: if Friday (6) → go to next week Sunday (1)
    if day >= 6:
        next_cb = f"homework:{week + 1}:1"
    else:
        next_cb = f"homework:{week}:{day + 1}"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("יום הבא ◀️", callback_data=next_cb),
            InlineKeyboardButton("▶️ יום קודם", callback_data=prev_cb),
        ],
        [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
    ])


def SUMMARY_NAV(day: date) -> InlineKeyboardMarkup:
    """Navigate between school-day summaries, skipping Saturday."""
    previous_day = day - timedelta(days=1)
    if previous_day.isoweekday() == 6:
        previous_day -= timedelta(days=1)

    next_day = day + timedelta(days=1)
    if next_day.isoweekday() == 6:
        next_day += timedelta(days=1)

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "יום הבא ◀️", callback_data=f"summary:{next_day.isoformat()}"
            ),
            InlineKeyboardButton(
                "▶️ יום קודם", callback_data=f"summary:{previous_day.isoformat()}"
            ),
        ],
        [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
    ])

BACK_MENU = InlineKeyboardMarkup([
    [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
])

MESSAGES_NAV = lambda month: InlineKeyboardMarkup([
    [
        InlineKeyboardButton("חודש הבא ◀️", callback_data=f"messages:{month + 1}"),
        InlineKeyboardButton("▶️ חודש קודם", callback_data=f"messages:{month - 1}"),
    ],
    [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
])


def MESSAGES_LIST_NAV(messages: list[dict], month: int) -> InlineKeyboardMarkup:
    rows = []
    for index, message in enumerate(messages):
        subject = str(message.get("subject") or message.get("title") or "ללא נושא")
        date_label = message_date_label(message)
        icons = []
        signature_state = message.get("_signature_state")
        if signature_state == "signed":
            icons.append("✅")
        elif signature_state == "required":
            icons.append("✍️")
        attached = message.get("filesWereAttached")
        if attached is True or str(attached).strip().lower() in {"1", "true", "yes"}:
            icons.append("📎")
        icon_label = " ".join(icons or ["📩"])
        subject_limit = max(20, 48 - len(icons) * 3)
        subject_label = f"{icon_label} {subject[:subject_limit]}"
        callback_data = f"message:{month}:{index}"
        combined_label = (
            f"{subject_label} · {date_label}" if date_label else subject_label
        )
        if date_label and len(combined_label) > 44:
            short_subject = subject[:subject_limit]
            split_at = short_subject.rfind(" שנה")
            if split_at <= 0:
                split_at = short_subject.rfind(" ", 0, 30)
            if split_at <= 0:
                split_at = min(30, len(short_subject))
            first_line = short_subject[:split_at].strip()
            second_line = short_subject[split_at:].strip()
            wrapped_label = (
                f"{icon_label} {first_line}\n{second_line} {date_label}"
            )
            rows.append([InlineKeyboardButton(
                wrapped_label, callback_data=callback_data
            )])
        else:
            rows.append([InlineKeyboardButton(
                combined_label, callback_data=callback_data
            )])
    rows.extend([
        [
            InlineKeyboardButton("חודש הבא ◀️", callback_data=f"messages:{month + 1}"),
            InlineKeyboardButton("▶️ חודש קודם", callback_data=f"messages:{month - 1}"),
        ],
        [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
    ])
    return InlineKeyboardMarkup(rows)


def MESSAGE_DETAIL_NAV(
    month: int, message_index: int | None = None, can_sign: bool = False
) -> InlineKeyboardMarkup:
    rows = []
    if can_sign and message_index is not None:
        rows.append([
            InlineKeyboardButton(
                "✍️ חתימת מאשר",
                callback_data=f"sign:open:{month}:{message_index}",
            )
        ])
    rows.extend([
        [InlineKeyboardButton("↩️ חזרה להודעות", callback_data=f"messages:{month}")],
        [InlineKeyboardButton("🏠 תפריט ראשי", callback_data="back")],
    ])
    return InlineKeyboardMarkup(rows)


# ── the fixed menu under the input box ────────────────────────────────────────
#
# The navigation keyboards above are *inline*: they hang off one message and
# scroll away with it. The main screen used to carry a grid of the six features
# that way, which only felt fixed while it was the last message in the chat.
# The keyboard below is a *reply* keyboard — it hangs off the chat itself and
# stays under the input box, so it replaced that grid entirely.
#
# Presses arrive as ordinary text messages, so NAV_ACTIONS maps every label to
# the callback_data the same feature already answers to — the inline paths are
# still what serves them. Keep the two tables in sync: a label with no entry
# here is just an unanswered message.

from telegram import KeyboardButton, ReplyKeyboardMarkup

import menu_state

MAIN_SCREEN_LABEL = "🏠 ראשי"
TOMORROW_LABEL = "🎒 מחר"
SUMMARY_LABEL = "📋 סיכום"

NAV_ACTIONS: dict[str, str] = {
    "📬 הודעות":      "messages:0",
    "📋 משמעת":       "discipline",
    "🗓️ מערכת שעות": "schedule:0",
    "📊 ציונים":      "grades",
    "📚 שיעורי בית":  "homework:0:0",
    "🌴 חופשות":      "vacations",
    TOMORROW_LABEL:     "tomorrow",
    SUMMARY_LABEL:      "summary",
}

_ROWS = [
    ["📬 הודעות", "📋 משמעת"],
    ["🗓️ מערכת שעות", "📊 ציונים"],
    ["📚 שיעורי בית", "🌴 חופשות"],
    [TOMORROW_LABEL, SUMMARY_LABEL],
    [MAIN_SCREEN_LABEL],
]

NAV_LABELS = frozenset(NAV_ACTIONS) | {MAIN_SCREEN_LABEL}


def build_reply_menu(persistent: bool) -> ReplyKeyboardMarkup:
    """The single source for the keyboard.

    ``resize_keyboard`` is always on — without it Telegram gives the panel half
    the screen. ``is_persistent`` only ever comes from the stored flag.
    """
    return ReplyKeyboardMarkup(
        [[KeyboardButton(label) for label in row] for row in _ROWS],
        resize_keyboard=True,
        is_persistent=persistent,
    )


_REPLY_MENU = build_reply_menu(menu_state.is_persistent())


def reply_menu() -> ReplyKeyboardMarkup:
    """Current keyboard. A function, not the bare object, so that callers can't
    hold a stale copy from before a flag change."""
    return _REPLY_MENU


def rebuild_reply_menu() -> ReplyKeyboardMarkup:
    """Re-read the stored flag and rebuild. Called at startup and after a
    toggle; without the startup call the keyboard would reset on every restart."""
    global _REPLY_MENU
    _REPLY_MENU = build_reply_menu(menu_state.is_persistent())
    return _REPLY_MENU
