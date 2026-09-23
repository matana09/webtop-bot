"""Build a Telegram photo with a day heading and its homework images."""

import io
import os
import re
from html.parser import HTMLParser

from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont, ImageOps


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(markup: str) -> str:
    parser = _PlainText()
    parser.feed(markup)
    return "".join(parser.parts)


def _font(size: int, bold: bool = False):
    paths = (
        ["C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold else
        ["C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for path in paths:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _display(value: str) -> str:
    # The Arial fallback cannot draw color emoji; keep the lesson words clear.
    value = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F]", "", value)
    return get_display(value)


def _wrap(draw, value: str, font, width: int) -> list[str]:
    if not value.strip():
        return [""]
    words = value.split()
    lines = []
    current = ""
    for word in words:
        candidate = f"{current} {word}" if current else word
        if current and draw.textlength(_display(candidate), font=font) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def render_card(heading: str, image_bytes: list[bytes], body: str = "") -> bytes:
    """Render heading, original image previews, then optional overflow text."""
    width = 1080
    margin = 42
    gap = 18
    header_height = 104
    columns = 1 if len(image_bytes) == 1 else 2
    cell_width = (width - 2 * margin - (columns - 1) * gap) // columns
    max_image_height = 700 if columns == 2 else 1200
    photos = []
    for content in image_bytes:
        with Image.open(io.BytesIO(content)) as source:
            photo = ImageOps.exif_transpose(source).convert("RGB")
        photo.thumbnail((cell_width, max_image_height), Image.Resampling.LANCZOS)
        photos.append(photo)

    rows = []
    for start in range(0, len(photos), columns):
        row = photos[start:start + columns]
        rows.append((row, max(photo.height for photo in row)))

    body_font = _font(29)
    heading_font = _font(37, bold=True)
    measuring = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    title = plain_text(heading).lstrip("📋📚📬 ")
    title_lines = _wrap(measuring, title, heading_font, width - 2 * margin)
    header_height = max(header_height, len(title_lines) * 48 + 40)
    body_lines = []
    for paragraph in plain_text(body).splitlines():
        body_lines.extend(_wrap(measuring, paragraph, body_font, width - 2 * margin))
    body_height = (len(body_lines) * 43 + 22) if body_lines else 0
    height = header_height + margin + sum(row_height for _, row_height in rows)
    height += gap * max(0, len(rows) - 1) + margin + body_height
    if height > 9800:
        raise ValueError("Homework card exceeds Telegram image height")

    canvas = Image.new("RGB", (width, height), "#f4f7fb")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width, header_height), fill="#1e3a5f")
    for index, line in enumerate(title_lines):
        y = (header_height - len(title_lines) * 48) // 2 + index * 48 + 24
        draw.text((width - margin, y), _display(line),
                  font=heading_font, fill="white", anchor="rm")

    y = header_height + margin
    for row, row_height in rows:
        for index, photo in enumerate(row):
            cell_x = margin + index * (cell_width + gap)
            x = cell_x + (cell_width - photo.width) // 2
            canvas.paste(photo, (x, y + (row_height - photo.height) // 2))
        y += row_height + gap

    if body_lines:
        y += 10
        for line in body_lines:
            if line:
                draw.text((width - margin, y), _display(line), font=body_font,
                          fill="#172b4d", anchor="ra")
            y += 43

    output = io.BytesIO()
    canvas.save(output, format="JPEG", quality=88, optimize=True)
    return output.getvalue()
