import io
import aiohttp
import discord
from PIL import Image, ImageDraw, ImageFont, ImageOps

# Warna border avatar sesuai status user
STATUS_BORDER_COLORS = {
    discord.Status.online: (87, 242, 135, 255),   # hijau
    discord.Status.idle: (254, 231, 92, 255),     # kuning
    discord.Status.dnd: (237, 66, 69, 255),       # merah
    discord.Status.offline: (128, 132, 142, 255), # abu-abu
}


# Cari ukuran font terbesar (mulai dari start_size, turun 1px) yang lebarnya masih muat di max_width
def _fit_font(font_path, text, start_size, min_size, max_width):
    size = start_size
    while size > min_size:
        font = ImageFont.truetype(font_path, size)
        if font.getlength(text) <= max_width:
            return font
        size -= 1
    return ImageFont.truetype(font_path, min_size)


async def generate_rank_card(user, level, current_xp, max_xp, rank, total_users, status=None):
    # 1. Siapkan Kanvas Dasar (Ukuran 1000x300)
    width, height = 1000, 300
    # Ganti dengan nama file background-mu. Jika tidak ada, pakai warna solid gelap.
    try:
        bg = Image.open("background.png").convert("RGBA").resize((width, height))
    except FileNotFoundError:
        bg = Image.new("RGBA", (width, height), (20, 20, 30, 255))

    draw = ImageDraw.Draw(bg)

    # 2. Unduh Avatar User
    async with aiohttp.ClientSession() as session:
        async with session.get(str(user.display_avatar.replace(size=256, format='png').url)) as resp:
            avatar_bytes = await resp.read()
    
    avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    avatar = avatar.resize((150, 150))

    # Membuat Avatar menjadi bulat dengan border oranye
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
        font_name = ImageFont.truetype("Poppins-Bold.ttf", 45)
        font_stats = ImageFont.truetype("Poppins-Bold.ttf", 30)
        font_xp = ImageFont.truetype("Poppins-Regular.ttf", 20)
    except IOError:
        # Fallback jika font tidak ditemukan
        font_username = ImageFont.load_default()
        font_name = ImageFont.load_default()
        font_stats = ImageFont.load_default()
        font_xp = ImageFont.load_default()

    # 4. Gambar Teks (Username, Rank, Level)
    # Username
    draw.text((250, 90), user.display_name, font=font_username, fill=(255, 255, 255, 255))
    
    # Rank
    draw.text((700, 60), f"RANK #{rank}", font=font_stats, fill=(200, 200, 200, 255))
    # Level (rata kanan, font mengecil otomatis agar tidak terpotong tepi kanan gambar)
    level_text = f"LEVEL {level}"
    rank_width = draw.textlength(f"RANK #{rank}", font=font_stats)
    level_max_width = max(975 - (700 + rank_width) - 10, 1)  # sisa ruang di kanan teks RANK
    try:
        font_level = _fit_font("Poppins-Bold.ttf", level_text, 45, 16, level_max_width)
    except OSError:
        font_level = ImageFont.load_default()
    level_x = 975 - draw.textlength(level_text, font=font_level)
    draw.text((level_x, 40), level_text, font=font_level, fill=(170, 100, 255, 255))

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
        # Gambar bagian biru muda dengan ujung membulat
        draw.rounded_rectangle(
            (bar_x, bar_y, bar_x + current_bar_width, bar_y + bar_height), 
            radius=bar_radius, fill=(102, 204, 255, 255) # Warna biru muda
        )

    # Teks XP di atas bar
    xp_text = f"{current_xp:,} / {max_xp:,} XP"
    draw.text((bar_x + bar_width - 200, bar_y - 30), xp_text, font=font_xp, fill=(200, 200, 200, 255))

    # Simpan gambar ke dalam buffer memory
    buffer = io.BytesIO()
    bg.save(buffer, format="PNG")
    buffer.seek(0)
    
    return buffer
