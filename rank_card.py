import io
import aiohttp
import discord
from PIL import Image, ImageDraw, ImageFont

# Warna border avatar sesuai status user
STATUS_BORDER_COLORS = {
    discord.Status.online: (87, 242, 135, 255),   # hijau
    discord.Status.idle: (254, 231, 92, 255),     # kuning
    discord.Status.dnd: (237, 66, 69, 255),       # merah
    discord.Status.offline: (128, 132, 142, 255), # abu-abu
}


# Potong teks yang terlalu panjang dengan elipsis agar tidak menabrak bagian lain kartu
def _truncate(font, text, max_width):
    if font.getlength(text) <= max_width:
        return text
    ellipsis = "…"
    while text and font.getlength(text + ellipsis) > max_width:
        text = text[:-1]
    return f"{text}{ellipsis}" if text else ellipsis


# Avatar pengganti kalau unduhan avatar gagal: kotak abu-abu berisi inisial nama
def _placeholder_avatar(size, initial=""):
    avatar = Image.new("RGBA", (size, size), (60, 63, 75, 255))
    if not initial:
        return avatar
    try:
        font = ImageFont.truetype("Poppins-Bold.ttf", size // 2)
        text_draw = ImageDraw.Draw(avatar)
        left, top, right, bottom = text_draw.textbbox((0, 0), initial.upper(), font=font)
        text_draw.text(
            ((size - (right - left)) / 2 - left, (size - (bottom - top)) / 2 - top),
            initial.upper(), font=font, fill=(200, 204, 212, 255)
        )
    except (OSError, ValueError):
        pass
    return avatar


async def generate_rank_card(user, level, current_xp, max_xp, rank, total_users, status=None, badge=None):
    # 1. Siapkan Kanvas Dasar (Ukuran 1000x300)
    width, height = 1000, 300
    # Ganti dengan nama file background-mu. Jika tidak ada, pakai warna solid gelap.
    try:
        bg = Image.open("background.png").convert("RGBA").resize((width, height))
    except FileNotFoundError:
        bg = Image.new("RGBA", (width, height), (20, 20, 30, 255))

    draw = ImageDraw.Draw(bg)

    # 2. Unduh Avatar User (timeout 10 detik; kalau gagal, pakai avatar placeholder)
    avatar = None
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(str(user.display_avatar.replace(size=256, format='png').url)) as resp:
                resp.raise_for_status()
                avatar_bytes = await resp.read()
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    except Exception:
        avatar = None
    if avatar is None:
        name = getattr(user, "display_name", "") or ""
        avatar = _placeholder_avatar(256, name[:1])
    avatar = avatar.resize((150, 150))

    # Membuat avatar menjadi bulat
    mask = Image.new('L', (150, 150), 0)
    mask_draw = ImageDraw.Draw(mask)
    mask_draw.ellipse((0, 0, 150, 150), fill=255)
    
    # Tempel avatar di kiri (x=50, y=75)
    bg.paste(avatar, (50, 75), mask=mask)
    
    # Gambar border avatar sesuai status user (default abu-abu)
    border_color = STATUS_BORDER_COLORS.get(status, (128, 132, 142, 255))
    draw.ellipse((45, 70, 205, 230), outline=border_color, width=6)

    # 3. Load Font (Pastikan file font ada di folder yang sama)
    try:
        font_username = ImageFont.truetype("Poppins-Regular.ttf", 45)  # lebih kurus
        font_xp = ImageFont.truetype("Poppins-Regular.ttf", 20)
        font_label = ImageFont.truetype("Poppins-Regular.ttf", 22)   # label RANK/LEVEL (kecil)
        font_value = ImageFont.truetype("Poppins-Bold.ttf", 32)      # angka (sedikit lebih besar)
    except IOError:
        # Fallback jika font tidak ditemukan
        font_username = ImageFont.load_default()
        font_xp = ImageFont.load_default()
        font_label = ImageFont.load_default()
        font_value = ImageFont.load_default()

    # 4. Gambar Teks (Username, Rank, Level)
    # Username (dipotong dengan elipsis agar tidak menabrak blok RANK di kanan)
    username_text = _truncate(font_username, user.display_name, 380 if badge else 430)
    draw.text((250, 90), username_text, font=font_username, fill=(255, 255, 255, 255))

    # Badge kosmetik dari item shop, digambar sebagai pill di kanan username
    if badge:
        try:
            badge_font = ImageFont.truetype("Poppins-Bold.ttf", 18)
        except IOError:
            badge_font = font_label
        badge_width = draw.textlength(badge, font=badge_font)
        badge_x = min(250 + draw.textlength(username_text, font=font_username) + 16, 660)
        draw.rounded_rectangle(
            (badge_x, 100, badge_x + badge_width + 24, 130),
            radius=15, fill=(170, 100, 255, 255)
        )
        draw.text((badge_x + 12, 105), badge, font=badge_font, fill=(255, 255, 255, 255))

    # Rank & Level: pola sama (label kecil regular di atas, angka bold lebih besar di bawahnya)
    rank_value = f"#{rank}"
    level_value = str(level)

    draw.text((700, 44), "RANK", font=font_label, fill=(200, 200, 200, 255))
    draw.text((700, 74), rank_value, font=font_value, fill=(200, 200, 200, 255))

    draw.text((975 - draw.textlength("LEVEL", font=font_label), 44), "LEVEL",
              font=font_label, fill=(170, 100, 255, 255))
    draw.text((975 - draw.textlength(level_value, font=font_value), 74), level_value,
              font=font_value, fill=(170, 100, 255, 255))

    # 5. Gambar Progress Bar (XP)
    bar_x, bar_y = 250, 180
    bar_width, bar_height = 650, 40
    bar_radius = 20

    # Background Bar (Hitam transparan)
    draw.rounded_rectangle(
        (bar_x, bar_y, bar_x + bar_width, bar_y + bar_height), 
        radius=bar_radius, fill=(0, 0, 0, 150)
    )

    # Hitung persentase XP
    progress = min(current_xp / max_xp, 1.0) if max_xp > 0 else 0
    current_bar_width = int(bar_width * progress)

    # Foreground Bar (Biru muda)
    if current_bar_width > 0:
        # Radius dibatasi setengah lebar bar agar ujungnya tetap rapi saat XP masih sedikit
        fill_radius = min(bar_radius, current_bar_width // 2)
        draw.rounded_rectangle(
            (bar_x, bar_y, bar_x + current_bar_width, bar_y + bar_height), 
            radius=fill_radius, fill=(102, 204, 255, 255) # Warna biru muda
        )

    # Teks XP + persentase di atas bar (rata kanan dengan ujung bar)
    xp_text = f"{current_xp:,} / {max_xp:,} XP  ·  {round(progress * 100)}%"
    draw.text(
        (bar_x + bar_width - draw.textlength(xp_text, font=font_xp), bar_y - 30),
        xp_text, font=font_xp, fill=(200, 200, 200, 255)
    )

    # Simpan gambar ke dalam buffer memory
    buffer = io.BytesIO()
    bg.save(buffer, format="PNG")
    buffer.seek(0)
    
    return buffer
