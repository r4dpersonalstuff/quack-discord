"""Kartu /rank RoSchool: teks ditulis di atas template kartu pelajar."""
import asyncio
import io
import os
import unicodedata

from PIL import Image, ImageDraw, ImageFont

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
TEMPLATE = os.path.join(_ASSETS, "rank_card_template.png")
FONT = os.path.join(_ASSETS, "Nunito-Black.ttf")

DARK = (38, 73, 131, 255)
LIGHT = (158, 177, 213, 255)
TRACK = (165, 197, 246, 255)

# Bar EXP: kiri, atas, kanan, bawah (koordinat file asli)
BAR = (1154, 1194, 1567, 1211)

# Posisi diukur dari gambar contoh (koordinat file asli). Template sudah dipotong
# mulai dari OFFSET, jadi offset ini dikurangkan saat menggambar.
OFFSET = (504, 179)
#           x, baseline, ukuran, ukuran minimum, lebar maksimum, warna
FIELDS = {
    "display_name": (1155, 756, 58, 36, 430, DARK),
    "username": (1154, 806, 38, 26, 430, LIGHT),
    "student_id": (1279, 986, 38, 28, 310, DARK),
    "rank_name": (1279, 1120, 43, 28, 310, DARK),
    "level": (1159, 1186, 38, 24, 200, LIGHT),
}


def _printable(text):
    """Buang karakter yang tidak ada di Nunito (emoji dll.) supaya tidak jadi kotak."""
    font = ImageFont.truetype(FONT, 40)
    missing = bytes(font.getmask("\U0010FFFF"))
    text = unicodedata.normalize("NFKC", text or "")
    kept = "".join(c for c in text if c.isspace() or bytes(font.getmask(c)) != missing)
    return " ".join(kept.split())


def _fit(text, size, min_size, max_width):
    """Kecilkan font dulu; kalau masih kepanjangan, potong dengan elipsis."""
    font = ImageFont.truetype(FONT, size)
    while font.getlength(text) > max_width and size > min_size:
        size -= 1
        font = ImageFont.truetype(FONT, size)
    if font.getlength(text) > max_width:
        while text and font.getlength(text + "…") > max_width:
            text = text[:-1]
        text += "…"
    return text, font


def _short(number):
    """950 -> 950, 1500 -> 1.5K, 2000 -> 2K. Dibulatkan ke bawah."""
    for unit, suffix in ((1_000_000, "M"), (1_000, "K")):
        if number >= unit:
            tenths = number * 10 // unit
            whole, rest = divmod(tenths, 10)
            return f"{whole}.{rest}{suffix}" if rest else f"{whole}{suffix}"
    return str(number)


def _draw_bar(card, progress):
    """Track berujung bulat; isi biru tua bulat di kiri dan rata di kanan."""
    scale = 4  # digambar 4x lalu diperkecil supaya tepinya halus
    width, height = BAR[2] - BAR[0], BAR[3] - BAR[1]
    size = (width * scale, height * scale)
    shape = Image.new("L", size, 0)
    ImageDraw.Draw(shape).rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1), radius=size[1] // 2, fill=255)
    bar = Image.new("RGBA", size, TRACK)
    filled = round(size[0] * max(0.0, min(progress, 1.0)))
    if filled:
        ImageDraw.Draw(bar).rectangle((0, 0, filled - 1, size[1] - 1), fill=DARK)
    box = (BAR[0] - OFFSET[0], BAR[1] - OFFSET[1])
    card.paste(bar.resize((width, height), Image.LANCZOS), box,
               shape.resize((width, height), Image.LANCZOS))


def _render(values, current_xp, max_xp):
    card = Image.open(TEMPLATE).convert("RGBA")
    draw = ImageDraw.Draw(card)
    for key, (x, baseline, size, min_size, max_width, color) in FIELDS.items():
        text, font = _fit(values[key], size, min_size, max_width)
        draw.text((x - OFFSET[0], baseline - OFFSET[1]), text, font=font, fill=color, anchor="ls")
    _draw_bar(card, current_xp / max_xp if max_xp else 0)
    # Angka EXP rata kanan dengan ujung bar.
    draw.text((1563 - OFFSET[0], 1187 - OFFSET[1]), f"{_short(current_xp)}/{_short(max_xp)}",
              font=ImageFont.truetype(FONT, 26), fill=DARK, anchor="rs")
    buffer = io.BytesIO()
    card.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


async def generate_rank_card(user, student_id, rank_name, level, current_xp, max_xp):
    values = {
        "display_name": _printable(user.display_name) or user.name,
        "username": f"@{user.name}",
        "student_id": student_id,
        "rank_name": _printable(rank_name) or "Newbie",
        "level": f"Level {level}",
    }
    # Gambar dibuat di thread terpisah supaya bot tidak macet.
    return await asyncio.to_thread(_render, values, current_xp, max_xp)
