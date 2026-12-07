import random
import sqlite3
from datetime import datetime, timedelta

import discord

from market import DB_NAME

# ========== CONFIG ==========
CURRENCY_NAME = "Bobux"
CURRENCY_EMOJI = "💵"

DAILY_BASE = 250
DAILY_STREAK_BONUS = 50
DAILY_MAX_STREAK = 7
DAILY_COOLDOWN = timedelta(hours=24)
DAILY_STREAK_WINDOW = timedelta(hours=48)

WORK_MIN, WORK_MAX = 50, 150
WORK_COOLDOWN_MINUTES = 30

MAX_TRANSFER = 1_000_000
LEADERBOARD_SIZE = 10

# Setting ekonomi disimpan per-guild (tabel economy_settings)
LEADERBOARD_CHANNEL_KEY = "LEADERBOARD_CHANNEL_ID"
SHOP_CHANNEL_KEY = "SHOP_CHANNEL_ID"

# Command yang bisa dikunci ke satu channel per server.
COMMAND_CHANNEL_KEYS = {
    "leaderboard": LEADERBOARD_CHANNEL_KEY,
    "shop": SHOP_CHANNEL_KEY,
}
# Pesan salah channel hilang otomatis setelah beberapa detik.
CHANNEL_LOCK_MESSAGE_SECONDS = 5
WORK_COOLDOWN_KEY = "WORK_COOLDOWN_MINUTES"
WORK_MIN_KEY = "WORK_MIN"
WORK_MAX_KEY = "WORK_MAX"


# ========== DATABASE ==========
def migrate_economy_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        balance INTEGER NOT NULL DEFAULT 0,
        last_daily TEXT,
        daily_streak INTEGER NOT NULL DEFAULT 0,
        last_work TEXT,
        PRIMARY KEY (user_id, guild_id)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy_settings (
        guild_id INTEGER NOT NULL,
        key TEXT NOT NULL,
        value INTEGER NOT NULL,
        PRIMARY KEY (guild_id, key)
    )''')


def _ensure_account(cursor, user_id: int, guild_id: int):
    cursor.execute(
        "INSERT OR IGNORE INTO economy (user_id, guild_id, balance) VALUES (?, ?, 0)",
        (user_id, guild_id)
    )


def get_guild_setting(guild_id: int, key: str, default: int = 0) -> int:
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.cursor().execute(
            "SELECT value FROM economy_settings WHERE guild_id = ? AND key = ?", (guild_id, key)
        ).fetchone()
    return row[0] if row else default


def set_guild_setting(guild_id: int, key: str, value: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.cursor().execute(
            "INSERT INTO economy_settings (guild_id, key, value) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
            (guild_id, key, value)
        )
        conn.commit()


def get_command_channel(guild_id: int, command: str) -> int:
    key = COMMAND_CHANNEL_KEYS.get(command)
    return get_guild_setting(guild_id, key) if key else 0


async def enforce_command_channel(interaction: discord.Interaction, command: str) -> bool:
    """Cek apakah command boleh dipakai di channel ini.

    Return True kalau boleh. Kalau channel belum diatur, command bebas dipakai.
    Kalau dipakai di channel yang salah, kirim pesan singkat berbahasa Inggris
    yang hilang otomatis setelah beberapa detik.
    """
    if interaction.guild is None:
        return True
    channel_id = get_command_channel(interaction.guild.id, command)
    if not channel_id or interaction.channel_id == channel_id:
        return True
    try:
        await interaction.response.send_message(
            f"Please use this command in <#{channel_id}>.",
            delete_after=CHANNEL_LOCK_MESSAGE_SECONDS
        )
    except discord.HTTPException as e:
        print(f"Failed to send the channel-lock notice: {e}")
    return False


def get_balance(user_id: int, guild_id: int) -> int:
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.cursor().execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()
    return row[0] if row else 0


def transfer_coins(sender_id: int, guild_id: int, target_id: int, amount: int) -> bool:
    """Move coins between two members. Returns False when the sender cannot afford it."""
    if amount < 1:
        return False
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        _ensure_account(cursor, sender_id, guild_id)
        _ensure_account(cursor, target_id, guild_id)
        # Satu UPDATE bersyarat: saldo tidak bisa minus walau ada dua transaksi bersamaan
        cursor.execute(
            "UPDATE economy SET balance = balance - ? "
            "WHERE user_id = ? AND guild_id = ? AND balance >= ?",
            (amount, sender_id, guild_id, amount)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return False
        cursor.execute(
            "UPDATE economy SET balance = balance + ? WHERE user_id = ? AND guild_id = ?",
            (amount, target_id, guild_id)
        )
        conn.commit()
    return True


def top_balances(guild_id: int, limit: int = LEADERBOARD_SIZE):
    with sqlite3.connect(DB_NAME) as conn:
        return conn.cursor().execute(
            "SELECT user_id, balance FROM economy WHERE guild_id = ? AND balance > 0 "
            "ORDER BY balance DESC, user_id ASC LIMIT ?",
            (guild_id, limit)
        ).fetchall()


# ========== REWARD LOGIC ==========
def claim_daily(user_id: int, guild_id: int):
    """Return ((reward, streak), None) on success or (None, ready_at) while on cooldown."""
    now = datetime.now()
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        _ensure_account(cursor, user_id, guild_id)
        last_daily, streak = cursor.execute(
            "SELECT last_daily, daily_streak FROM economy WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()

        if last_daily:
            last_claim = datetime.fromisoformat(last_daily)
            ready_at = last_claim + DAILY_COOLDOWN
            if ready_at > now:
                return None, ready_at
            # Klaim berurutan dalam 48 jam dihitung sebagai streak, lewat dari itu direset
            streak = streak + 1 if last_claim + DAILY_STREAK_WINDOW >= now else 1
        else:
            streak = 1

        streak = min(streak, DAILY_MAX_STREAK)
        reward = DAILY_BASE + DAILY_STREAK_BONUS * (streak - 1)
        cursor.execute(
            "UPDATE economy SET balance = balance + ?, last_daily = ?, daily_streak = ? "
            "WHERE user_id = ? AND guild_id = ?",
            (reward, now.isoformat(), streak, user_id, guild_id)
        )
        conn.commit()
    return (reward, streak), None


def get_work_config(guild_id: int):
    """Return (cooldown_minutes, work_min, work_max) for this server."""
    cooldown = get_guild_setting(guild_id, WORK_COOLDOWN_KEY, WORK_COOLDOWN_MINUTES)
    low = get_guild_setting(guild_id, WORK_MIN_KEY, WORK_MIN)
    high = get_guild_setting(guild_id, WORK_MAX_KEY, WORK_MAX)
    return max(0, cooldown), min(low, high), max(low, high)


def update_work_config(guild_id: int, cooldown_minutes: int = None, work_min: int = None, work_max: int = None):
    """Simpan setting kerja untuk satu server. Return pesan error, atau None kalau berhasil."""
    _, current_min, current_max = get_work_config(guild_id)
    new_min = current_min if work_min is None else work_min
    new_max = current_max if work_max is None else work_max

    if any(v is not None and v < 0 for v in (cooldown_minutes, work_min, work_max)):
        return "Values must be 0 or higher."
    if new_min > new_max:
        return f"Minimum income cannot be higher than maximum ({new_min:,} - {new_max:,})."

    for key, value in (
        (WORK_COOLDOWN_KEY, cooldown_minutes),
        (WORK_MIN_KEY, work_min),
        (WORK_MAX_KEY, work_max)
    ):
        if value is not None:
            set_guild_setting(guild_id, key, value)
    return None


def work_shift(user_id: int, guild_id: int):
    """Return (earned, None) on success or (None, ready_at) while on cooldown."""
    cooldown_minutes, work_min, work_max = get_work_config(guild_id)
    now = datetime.now()
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        _ensure_account(cursor, user_id, guild_id)
        last_work = cursor.execute(
            "SELECT last_work FROM economy WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()[0]

        if last_work:
            ready_at = datetime.fromisoformat(last_work) + timedelta(minutes=cooldown_minutes)
            if ready_at > now:
                return None, ready_at

        earned = random.randint(work_min, work_max)
        cursor.execute(
            "UPDATE economy SET balance = balance + ?, last_work = ? "
            "WHERE user_id = ? AND guild_id = ?",
            (earned, now.isoformat(), user_id, guild_id)
        )
        conn.commit()
    return earned, None


# ========== UI ==========
def format_coins(amount: int) -> str:
    return f"{amount:,} {CURRENCY_EMOJI}"


def format_work_config(guild_id: int) -> str:
    cooldown_minutes, work_min, work_max = get_work_config(guild_id)
    cooldown_text = f"{cooldown_minutes} minute(s)" if cooldown_minutes else "Disabled"
    return (
        f"Work cooldown: {cooldown_text}\n"
        f"Work income: {format_coins(work_min)} - {format_coins(work_max)}"
    )


async def send_balance(interaction: discord.Interaction, user: discord.Member):
    balance = get_balance(user.id, interaction.guild.id)
    embed = discord.Embed(
        title=f"{CURRENCY_NAME} Balance",
        description=f"{user.mention} has **{format_coins(balance)}**.",
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def send_daily(interaction: discord.Interaction):
    result, ready_at = claim_daily(interaction.user.id, interaction.guild.id)
    if result is None:
        return await interaction.response.send_message(
            f"You already claimed your daily reward. Come back <t:{int(ready_at.timestamp())}:R>.",
            ephemeral=True
        )

    reward, streak = result
    balance = get_balance(interaction.user.id, interaction.guild.id)
    embed = discord.Embed(
        title="Daily Reward Claimed",
        description=(
            f"You received **{format_coins(reward)}** (streak: **{streak} day(s)**).\n"
            f"New balance: **{format_coins(balance)}**"
        ),
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def send_work(interaction: discord.Interaction):
    earned, ready_at = work_shift(interaction.user.id, interaction.guild.id)
    if earned is None:
        return await interaction.response.send_message(
            f"You are still tired. You can work again <t:{int(ready_at.timestamp())}:R>.",
            ephemeral=True
        )

    balance = get_balance(interaction.user.id, interaction.guild.id)
    embed = discord.Embed(
        title="Work Complete",
        description=(
            f"You earned **{format_coins(earned)}**.\n"
            f"New balance: **{format_coins(balance)}**"
        ),
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def send_pay(interaction: discord.Interaction, target: discord.Member, amount: int):
    if target.id == interaction.user.id:
        return await interaction.response.send_message("You cannot pay yourself.", ephemeral=True)
    if target.bot:
        return await interaction.response.send_message(f"Bots cannot hold {CURRENCY_NAME}.", ephemeral=True)
    if amount < 1:
        return await interaction.response.send_message("Amount must be at least 1.", ephemeral=True)
    if amount > MAX_TRANSFER:
        return await interaction.response.send_message(
            f"Amount is too large. Maximum transfer is {format_coins(MAX_TRANSFER)}.", ephemeral=True
        )

    if not transfer_coins(interaction.user.id, interaction.guild.id, target.id, amount):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_NAME}. Your balance: **{format_coins(balance)}**.",
            ephemeral=True
        )

    sender_balance = get_balance(interaction.user.id, interaction.guild.id)
    target_balance = get_balance(target.id, interaction.guild.id)
    embed = discord.Embed(
        title="Payment Sent",
        description=(
            f"You paid **{format_coins(amount)}** to {target.mention}.\n"
            f"Your balance: **{format_coins(sender_balance)}**\n"
            f"{target.mention}'s balance: **{format_coins(target_balance)}**"
        ),
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def send_leaderboard(interaction: discord.Interaction):
    if not await enforce_command_channel(interaction, "leaderboard"):
        return

    rows = top_balances(interaction.guild.id)
    if not rows:
        return await interaction.response.send_message(
            f"No one has earned any {CURRENCY_NAME} yet. Try /daily or /work."
        )

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [
        f"{medals.get(pos, f'**{pos}.**')} <@{user_id}> - **{format_coins(balance)}**"
        for pos, (user_id, balance) in enumerate(rows, start=1)
    ]
    embed = discord.Embed(
        title=f"Richest Members - {CURRENCY_NAME}",
        description="\n".join(lines),
        color=discord.Color.blue()
    )
    embed.set_footer(text=f"Top {len(rows)} balances in this server")
    await interaction.response.send_message(embed=embed)
