"""The fixed reply keyboard: dispatching its presses, and the /menu switch.

A reply-keyboard press arrives as an ordinary text message, not as a
``callback_query``, so it cannot reach the feature handlers directly — every one
of them starts with ``query = update.callback_query``. Rather than grow a second
code path per feature, a press sends a fresh bot message and hands it to the
existing handler through ``_QueryShim``, which offers the small slice of the
CallbackQuery interface those handlers actually use.

``/menu`` is the escape hatch. ``is_persistent`` can trap the back button on some
Android clients, and WEBTOP has no web UI to switch it off from — so the way out
has to be a typed command, which works no matter what the keyboard panel is
doing. That is why the flag is off by default and why ``/menu off`` is not
optional.
"""
import html
import logging

from telegram import ReplyKeyboardRemove, Update
from telegram.ext import ContextTypes

from config import ALLOWED_CHAT_IDS
from handlers.auth import restricted
from handlers.menu import (
    MAIN_SCREEN_LABEL,
    NAV_ACTIONS,
    rebuild_reply_menu,
    reply_menu,
)
from handlers.start import main_screen_handler
import menu_state

logger = logging.getLogger(__name__)

_PUSH_TEXT = "📌 התפריט למטה 👇"
_MENU_ON = (
    "📌 התפריט ננעל מתחת לתיבת ההקלדה.\n"
    "אם כפתור ה'חזרה' בטלפון נתקע — שלח <code>/menu off</code>."
)
_MENU_OFF = "📌 התפריט חזר להתנהגות רגילה — אפשר לסגור אותו בכפתור המקלדת."
_MENU_HIDE = "📌 התפריט הוסתר. להחזרה: /menu"
_MENU_UNKNOWN = "לא מכיר את האפשרות <code>{arg}</code>.\n\n"
_MENU_USAGE = (
    "🏠 <b>תפריט</b>\n\n"
    "<code>/menu</code> — הצגת התפריט\n"
    "<code>/menu on</code> — נעילת התפריט מתחת לתיבת ההקלדה\n"
    "<code>/menu off</code> — ביטול הנעילה\n"
    "<code>/menu hide</code> — הסתרת התפריט לגמרי\n\n"
    "מצב נוכחי: <b>{state}</b>"
)

# ── serving a press with the existing callback handlers ───────────────────────

class _QueryShim:
    """The part of CallbackQuery the feature handlers use, backed by a real
    message the bot just sent (and may therefore edit)."""

    def __init__(self, message, data: str):
        self.message = message
        self.data = data

    async def answer(self, *args, **kwargs):
        return None  # nothing to acknowledge: this was a text message

    async def edit_message_text(self, *args, **kwargs):
        return await self.message.edit_text(*args, **kwargs)

    async def edit_message_caption(self, *args, **kwargs):
        return await self.message.edit_caption(*args, **kwargs)


class _UpdateShim:
    """Carries the shim to a handler. Update itself has __slots__ and cannot be
    given a callback_query after the fact."""

    def __init__(self, update: Update, query: _QueryShim):
        self.callback_query = query
        self.effective_chat = update.effective_chat
        self.effective_user = update.effective_user
        self.effective_message = query.message
        self.message = None


def _handlers() -> dict:
    """callback_data prefix → handler. Imported lazily so this module can be
    imported from bot.py without ordering constraints on the feature modules."""
    from handlers.discipline import discipline_handler
    from handlers.grades import grades_handler
    from handlers.homework import homework_handler
    from handlers.messages import messages_handler
    from handlers.schedule import schedule_handler
    from handlers.start import tomorrow_handler
    from handlers.summary import summary_handler
    from handlers.vacations import vacations_handler

    return {
        "messages": messages_handler,
        "discipline": discipline_handler,
        "schedule": schedule_handler,
        "grades": grades_handler,
        "homework": homework_handler,
        "vacations": vacations_handler,
        "tomorrow": tomorrow_handler,
        "summary": summary_handler,
    }


@restricted
async def nav_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Answer a press on the fixed keyboard."""
    label = (update.message.text or "").strip()

    if label == MAIN_SCREEN_LABEL:
        # The main button shows today's timetable without repeating a packing
        # list. Packing remains available in the dedicated tomorrow flow.
        await main_screen_handler(update, context)
        return

    data = NAV_ACTIONS.get(label)
    if data is None:
        return  # not one of ours; the filter should have kept it out

    handler = _handlers().get(data.split(":")[0])
    if handler is None:
        logger.error("Menu label %r maps to %r, which has no handler", label, data)
        return

    # The handlers all open by editing their message into a loading state, so
    # they need one of the bot's own messages to work on.
    placeholder = await update.message.reply_text("⏳ טוען...")
    await handler(_UpdateShim(update, _QueryShim(placeholder, data)), context)


# ── showing the keyboard ──────────────────────────────────────────────────────

async def push_menu(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    """Send a message carrying the current keyboard.

    The keyboard in effect in a chat is the one attached to the last message the
    chat received — not whatever the bot has in memory. Changing the flag without
    sending anything leaves the user looking at the old keyboard.
    """
    try:
        await context.bot.send_message(chat_id, _PUSH_TEXT, reply_markup=reply_menu())
        logger.info("Pushed the menu")
    except Exception as exc:
        logger.warning("Could not push the menu (%s)", type(exc).__name__)


@restricted
async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    arg = (context.args[0].lower() if context.args else "")
    chat_id = update.effective_chat.id

    if arg == "hide":
        # Also clears the flag: this is the way out of a stuck keyboard, so it
        # must not leave anything behind that pins the panel again.
        menu_state.set_persistent(False)
        rebuild_reply_menu()
        await update.message.reply_text(_MENU_HIDE, reply_markup=ReplyKeyboardRemove())
        return

    if arg in ("on", "off"):
        menu_state.set_persistent(arg == "on")
        rebuild_reply_menu()
        logger.info("Menu persistence set to %s", arg)
        await update.message.reply_text(
            _MENU_ON if arg == "on" else _MENU_OFF,
            parse_mode="HTML",
            reply_markup=reply_menu(),
        )
        # The other allowed chats hold their own copy of the keyboard.
        for other in ALLOWED_CHAT_IDS:
            if other != chat_id:
                await push_menu(context, other)
        return

    state = "נעול" if menu_state.is_persistent() else "רגיל"
    text = _MENU_USAGE.format(state=state)
    if arg:
        # The argument is whatever the user typed, and the message is sent
        # with parse_mode HTML — an unescaped "<" or "&" would make Telegram
        # reject the whole send.
        text = _MENU_UNKNOWN.format(arg=html.escape(arg)) + text
    await update.message.reply_text(
        text, parse_mode="HTML", reply_markup=reply_menu()
    )
