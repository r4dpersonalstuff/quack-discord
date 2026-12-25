"""Kartu /rank RoSchool: teks ditulis di atas template kartu pelajar."""
import asyncio
import io
import os
import unicodedata

from PIL import Image, ImageDraw, ImageFont

_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
TEMPLATE = os.path.join(_ASSETS, "rank_card_template.png")
FONT = os.path.join(_ASSETS, "Nunito-Bold.ttf")

DARK = (38, 73, 131, 255)
LIGHT = (158, 177, 213, 255)

# Posisi diukur dari gambar contoh (koordinat file asli). Template sudah dipotong
# mulai dari OFFSET, jadi offset ini dikurangkan saat menggambar.
OFFSET = (504, 179)
#           x, baseline, ukuran, ukuran minimum, lebar maksimum, warna
FIELDS = {
    "display_name": (1155, 756, 60, 36, 430, DARK),
    "username": (1154, 806, 40, 26, 430, LIGHT),
    "student_id": (1279, 1018, 39, 28, 310, DARK),
    "level": (1279, 1152, 45, 28, 310, DARK),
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


def _render(values):
    card = Image.open(TEMPLATE).convert("RGBA")
    draw = ImageDraw.Draw(card)
    for key, (x, baseline, size, min_size, max_width, color) in FIELDS.items():
        text, font = _fit(values[key], size, min_size, max_width)
        draw.text((x - OFFSET[0], baseline - OFFSET[1]), text, font=font, fill=color, anchor="ls")
    buffer = io.BytesIO()
    card.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


async def generate_rank_card(user, student_id, level_name):
    values = {
        "display_name": _printable(user.display_name) or user.name,
        "username": f"@{user.name}",
        "student_id": student_id,
        "level": _printable(level_name) or "New Student",
    }
    # Gambar dibuat di thread terpisah supaya bot tidak macet.
    return await asyncio.to_thread(_render, values)
