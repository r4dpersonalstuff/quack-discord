"""Draw the shop as a PNG image with Pillow.

The caller gives one page of shop items. Each item is a dict from
`shop.get_shop_items`, plus an optional `role_name` string.
"""
import io

from PIL import Image, ImageDraw, ImageFont

ITEMS_PER_PAGE = 5

WIDTH = 1000
PADDING = 36
HEADER_HEIGHT = 132
CARD_HEIGHT = 118
CARD_GAP = 14
CARD_PAD = 24
FOOTER_HEIGHT = 58

BACKGROUND = (18, 19, 27, 255)
CARD_FILL = (33, 35, 47, 255)
CARD_EDGE = (52, 55, 72, 255)
TEXT = (245, 246, 250, 255)
MUTED = (156, 163, 178, 255)
ACCENT = (170, 100, 255, 255)
PRICE = (255, 209, 102, 255)


def _font(bold: bool, size: int):
    name = "Poppins-Bold.ttf" if bold else "Poppins-Regular.ttf"
    try:
        return ImageFont.truetype(name, size)
    except (OSError, ValueError):
        return ImageFont.load_default()


def _truncate(font, text: str, max_width: float) -> str:
    """Cut text with an ellipsis so it fits in max_width."""
    text = " ".join(str(text).split())
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    while text and font.getlength(text + ellipsis) > max_width:
        text = text[:-1]
    return f"{text.rstrip()}{ellipsis}" if text else ellipsis


def _effects_text(item: dict) -> str:
    effects = item.get("effects") or {}
    parts = []
    if effects.get("badge"):
        parts.append(f"badge {effects['badge']}")
    if effects.get("xp_multiplier", 1.0) > 1.0:
        parts.append(f"+{round((effects['xp_multiplier'] - 1) * 100)}% XP")
    if effects.get("work_multiplier", 1.0) > 1.0:
        parts.append(f"+{round((effects['work_multiplier'] - 1) * 100)}% work income")
    return ", ".join(parts)


def build_shop_image(page: int = 0, items: list = None, guild=None) -> io.BytesIO:
    """Return a PNG of one shop page as a BytesIO buffer, ready to send."""
    items = items or []
    total_pages = max(1, (len(items) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
    page = min(max(0, page), total_pages - 1)
    chunk = items[page * ITEMS_PER_PAGE:(page + 1) * ITEMS_PER_PAGE]

    height = HEADER_HEIGHT + max(1, len(chunk)) * (CARD_HEIGHT + CARD_GAP) - CARD_GAP
    height += FOOTER_HEIGHT + PADDING
    image = Image.new("RGBA", (WIDTH, height), BACKGROUND)
    draw = ImageDraw.Draw(image)

    # Top accent bar
    draw.rectangle((0, 0, WIDTH, 6), fill=ACCENT)

    font_shop = _font(True, 46)
    font_page = _font(False, 20)
    font_name = _font(True, 27)
    font_price = _font(True, 23)
    font_body = _font(False, 19)
    font_small = _font(True, 17)
    font_footer = _font(False, 18)

    # Header
    draw.text((PADDING, 44), "SHOP", font=font_shop, fill=TEXT)
    page_text = f"Page {page + 1} / {total_pages}"
    draw.text(
        (WIDTH - PADDING - draw.textlength(page_text, font=font_page), 58),
        page_text, font=font_page, fill=MUTED,
    )
    draw.line((PADDING, HEADER_HEIGHT - 22, WIDTH - PADDING, HEADER_HEIGHT - 22),
              fill=CARD_EDGE, width=2)

    if not chunk:
        draw.text((PADDING, HEADER_HEIGHT + 20), "The shop has no items yet.",
                  font=font_body, fill=MUTED)

    price_space = 265
    text_left = PADDING + CARD_PAD
    text_right = WIDTH - PADDING - CARD_PAD
    body_width = text_right - text_left - price_space

    for index, item in enumerate(chunk):
        top = HEADER_HEIGHT + index * (CARD_HEIGHT + CARD_GAP)
        draw.rounded_rectangle(
            (PADDING, top, WIDTH - PADDING, top + CARD_HEIGHT),
            radius=16, fill=CARD_FILL, outline=CARD_EDGE, width=2,
        )

        # Item name
        name = _truncate(font_name, item.get("name", "Unnamed item"),
                         text_right - text_left - price_space)
        draw.text((text_left, top + 16), name, font=font_name, fill=TEXT)

        # Price, right aligned. The Bobux emoji is not in Poppins, so use the word.
        price = f"{int(item.get('price', 0)):,} Bobux"
        draw.text(
            (text_right - draw.textlength(price, font=font_price), top + 20),
            price, font=font_price, fill=PRICE,
        )

        # Perks
        perks = item.get("description") or "No perks"
        draw.text(
            (text_left, top + 55),
            _truncate(font_body, perks, text_right - text_left - price_space),
            font=font_body, fill=MUTED,
        )

        # Effects and role on the last line
        x = text_left
        effects = _effects_text(item)
        if effects:
            effects_line = _truncate(font_small, f"Effects: {effects}",
                                     text_right - text_left)
            draw.text((x, top + 86), effects_line, font=font_small, fill=ACCENT)
            x += draw.textlength(effects_line, font=font_small) + 22

        role_name = item.get("role_name")
        if not role_name and guild is not None and item.get("role_id"):
            role = guild.get_role(item["role_id"])
            role_name = role.name if role else None
        if role_name:
            draw.text((x, top + 86),
                      _truncate(font_small, f"Role: {role_name}", text_right - x),
                      font=font_small, fill=MUTED)

    footer = f"Page {page + 1} of {total_pages}  ·  Use /buy to purchase an item"
    draw.text(
        (PADDING, height - FOOTER_HEIGHT - 8),
        footer, font=font_footer, fill=MUTED,
    )

    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
    buffer.seek(0)
    return buffer
