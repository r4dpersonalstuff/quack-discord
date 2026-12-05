import random
import sqlite3
from datetime import datetime, timedelta

import discord

from market import DB_NAME

# ========== CONFIG ==========
CURRENCY_NAME = "Quack Coins"
CURRENCY_EMOJI = "🪙"

DAILY_BASE = 250
DAILY_STREAK_BONUS = 50
DAILY_MAX_STREAK = 7
DAILY_COOLDOWN = timedelta(hours=24)
DAILY_STREAK_WINDOW = timedelta(hours=48)

WORK_MIN, WORK_MAX = 50, 150
WORK_COOLDOWN = timedelta(minutes=30)

MAX_TRANSFER = 1_000_000
LEADERBOARD_SIZE = 10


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


def get_account(user_id: int, guild_id: int):
    """Return (balance, last_daily, daily_streak, last_work) for a member."""
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.cursor().execute(
            "SELECT balance, last_daily, daily_streak, last_work FROM economy "
            "WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()
    return row if row else (0, None, 0, None)


def save_account(user_id: int, guild_id: int, balance: int, last_daily, streak: int, last_work):
    with sqlite3.connect(DB_NAME) as conn:
        conn.cursor().execute(
            "INSERT INTO economy (user_id, guild_id, balance, last_daily, daily_streak, last_work) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id, guild_id) DO UPDATE SET balance = excluded.balance, "
            "last_daily = excluded.last_daily, daily_streak = excluded.daily_streak, "
            "last_work = excluded.last_work",
            (user_id, guild_id, balance, last_daily, streak, last_work)
        )
        conn.commit()


def get_balance(user_id: int, guild_id: int) -> int:
    return get_account(user_id, guild_id)[0]


def transfer_coins(sender_id: int, guild_id: int, target_id: int, amount: int) -> bool:
    """Move coins between two members. Returns False when the sender cannot afford it."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO economy (user_id, guild_id, balance) VALUES (?, ?, 0)",
            (sender_id, guild_id)
        )
        cursor.execute(
            "INSERT OR IGNORE INTO economy (user_id, guild_id, balance) VALUES (?, ?, 0)",
            (target_id, guild_id)
        )
        row = cursor.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (sender_id, guild_id)
        ).fetchone()
        if not row or row[0] < amount:
            conn.rollback()
            return False
        cursor.execute(
            "UPDATE economy SET balance = balance - ? WHERE user_id = ? AND guild_id = ?",
            (amount, sender_id, guild_id)
        )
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
    balance, last_daily, streak, last_work = get_account(user_id, guild_id)
    now = datetime.now()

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
    save_account(user_id, guild_id, balance + reward, now.isoformat(), streak, last_work)
    return (reward, streak), None


def work_shift(user_id: int, guild_id: int):
    """Return (earned, None) on success or (None, ready_at) while on cooldown."""
    balance, last_daily, streak, last_work = get_account(user_id, guild_id)
    now = datetime.now()

    if last_work:
        ready_at = datetime.fromisoformat(last_work) + WORK_COOLDOWN
        if ready_at > now:
            return None, ready_at

    earned = random.randint(WORK_MIN, WORK_MAX)
    save_account(user_id, guild_id, balance + earned, last_daily, streak, now.isoformat())
    return earned, None


# ========== UI ==========
def format_coins(amount: int) -> str:
    return f"{amount:,} {CURRENCY_EMOJI}"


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
        return await interaction.response.send_message("Bots cannot hold coins.", ephemeral=True)
    if amount < 1:
        return await interaction.response.send_message("Amount must be at least 1 coin.", ephemeral=True)
    if amount > MAX_TRANSFER:
        return await interaction.response.send_message(
            f"Amount is too large. Maximum transfer is {format_coins(MAX_TRANSFER)}.", ephemeral=True
        )

    if not transfer_coins(interaction.user.id, interaction.guild.id, target.id, amount):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough coins. Your balance: **{format_coins(balance)}**.", ephemeral=True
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


async def send_eco_leaderboard(interaction: discord.Interaction):
    rows = top_balances(interaction.guild.id)
    if not rows:
        return await interaction.response.send_message(
            "No one has earned any coins yet. Try /daily or /work.", ephemeral=True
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
    await interaction.response.send_message(embed=embed, ephemeral=True)
