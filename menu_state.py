"""Disk-backed flag for the persistent reply keyboard.

``main_screen_state`` is an in-memory dict and dies with the process. This flag
must not: the keyboard the user last chose has to survive a restart of the
scheduled task, so it lives in a small JSON file next to
``notification_state.json`` and is read back in ``bot.main``.

Default is **on**: without ``is_persistent`` the client collapses the panel to
a keyboard icon on the first back press and never brings it back, which is the
opposite of a fixed menu. ``is_persistent`` has been observed to trap the back
button on some Android clients, so ``/menu off`` and ``/menu hide`` stay as
typed escape routes that do not depend on the panel.
"""
import json
import logging
import os

logger = logging.getLogger(__name__)

_STATE_FILE = "menu_state.json"
_DEFAULT = True


def is_persistent() -> bool:
    if not os.path.exists(_STATE_FILE):
        return _DEFAULT
    try:
        with open(_STATE_FILE, encoding="utf-8") as f:
            return bool(json.load(f).get("persistent", _DEFAULT))
    except Exception as exc:
        # A corrupt file must not keep the bot from starting, and falling back
        # to the default is the safe direction: off, not pinned.
        logger.warning("Could not read %s (%s); using default", _STATE_FILE, exc)
        return _DEFAULT


def set_persistent(value: bool) -> None:
    try:
        with open(_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"persistent": bool(value)}, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        logger.error("Could not write %s: %s", _STATE_FILE, exc)
