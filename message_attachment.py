"""Prepare inbox attachments with their message text in the same Telegram bubble."""

import io
from pathlib import Path

from telegram import InputFile

from homework_card import plain_text, render_card


def _text_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _take_text(text: str, limit: int) -> tuple[str, str]:
    units = 0
    end = 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if units + width > limit:
            break
        units += width
        end += 1
    if end == len(text):
        return text, ""
    boundary = max(text.rfind("\n", 0, end), text.rfind(" ", 0, end))
    if boundary > end // 2:
        end = boundary
    return text[:end].rstrip(), text[end:].lstrip()


def attachment_payload(content: bytes, filename: str, text: str) -> tuple[str, dict, list[str]]:
    """Return one media call and any text beyond Telegram's caption limit."""
    if Path(filename).suffix.lower() in {".jpg", ".jpeg", ".png"}:
        heading, _, body = text.partition("\n")
        body = body.strip()
        caption = body if _text_units(plain_text(body)) <= 1024 else ""
        card = render_card(heading, [content], body="" if caption else body)
        kwargs = {"photo": InputFile(io.BytesIO(card), filename="message.jpg")}
        if caption:
            kwargs.update(caption=caption, parse_mode="HTML")
        return "send_photo", kwargs, []

    kwargs = {"document": InputFile(io.BytesIO(content), filename=filename)}
    plain = plain_text(text)
    if _text_units(plain) <= 1024:
        kwargs.update(caption=text, parse_mode="HTML")
        return "send_document", kwargs, []

    # Keep the original document intact. Long text continues below it without
    # cutting through HTML entities or formatting tags.
    caption, rest = _take_text(plain, 1024)
    kwargs["caption"] = caption
    continuation = []
    while rest:
        part, rest = _take_text(rest, 3900)
        continuation.append(part)
    return "send_document", kwargs, continuation
