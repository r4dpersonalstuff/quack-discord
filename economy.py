import random
import sqlite3
from datetime import datetime, timedelta, timezone

import discord

from market import DB_NAME
from achievements import check_achievements, format_unlock

# ========== CONFIG ==========
CURRENCY_NAME = "Bobux"
CURRENCY_EMOJI = "🅱️"

DAILY_BASE = 250
DAILY_STREAK_BONUS = 50
DAILY_MAX_STREAK = 30
# Bonus tambahan saat streak mencapai jumlah hari tertentu.
DAILY_MILESTONES = {7: 250, 30: 1_000}
DAILY_COOLDOWN = timedelta(hours=24)
DAILY_STREAK_WINDOW = timedelta(hours=48)

WORK_MIN, WORK_MAX = 50, 150
WORK_COOLDOWN_MINUTES = 30
# Batas atas config supaya satu salah input tidak menghancurkan ekonomi server.
MAX_WORK_COOLDOWN_MINUTES = 10_080  # 7 hari
MAX_WORK_INCOME = 100_000

MAX_TRANSFER = 1_000_000
LEADERBOARD_SIZE = 10
LEADERBOARD_MAX_ROWS = 100

# Batas default pemberian /give bobux; hanya owner server yang boleh melewatinya.
BOBUX_CAP_DEFAULT = 1_000_000

# Setting ekonomi disimpan per-guild (tabel economy_settings)
LEADERBOARD_CHANNEL_KEY = "LEADERBOARD_CHANNEL_ID"
SHOP_CHANNEL_KEY = "SHOP_CHANNEL_ID"
MOD_LOG_CHANNEL_KEY = "MOD_LOG_CHANNEL_ID"
HONEYPOT_CHANNEL_KEY = "HONEYPOT_CHANNEL_ID"
HONEYPOT_BAN_COUNT_KEY = "HONEYPOT_BAN_COUNT"
HONEYPOT_MESSAGE_KEY = "HONEYPOT_MESSAGE_ID"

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
BOBUX_CAP_KEY = "BOBUX_GRANT_CAP"


# ========== DATABASE ==========
def migrate_economy_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        balance INTEGER NOT NULL DEFAULT 0,
        last_daily TEXT,
        daily_streak INTEGER NOT NULL DEFAULT 0,
        last_work TEXT,
        work_pending INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, guild_id)
    )''')
    # Older databases may not have the pending work reward column yet.
    try:
        cols = [r[1] for r in cursor.execute("PRAGMA table_info(economy)").fetchall()]
        if "work_pending" not in cols:
            cursor.execute("ALTER TABLE economy ADD COLUMN work_pending INTEGER NOT NULL DEFAULT 0")
    except Exception:
        pass
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy_settings (
        guild_id INTEGER NOT NULL,
        key TEXT NOT NULL,
        value INTEGER NOT NULL,
        PRIMARY KEY (guild_id, key)
    )''')
    # Append-only ledger: satu baris untuk setiap perubahan saldo.
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        delta INTEGER NOT NULL,
        reason TEXT NOT NULL,
        actor_id INTEGER,
        balance_after INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )''')
    cursor.execute('''CREATE INDEX IF NOT EXISTS economy_log_guild_user
        ON economy_log (guild_id, user_id, id)''')
    # Efek permanen dari item yang sudah dibeli (badge & multiplier).
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy_bonus (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        xp_multiplier REAL NOT NULL DEFAULT 1.0,
        work_multiplier REAL NOT NULL DEFAULT 1.0,
        badge TEXT,
        PRIMARY KEY (user_id, guild_id)
    )''')


def _connect():
    return sqlite3.connect(DB_NAME, timeout=10)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_timestamp(value):
    """Baca waktu yang tersimpan, baik epoch (baru) maupun ISO lama."""
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ensure_account(cursor, user_id: int, guild_id: int):
    cursor.execute(
        "INSERT OR IGNORE INTO economy (user_id, guild_id, balance) VALUES (?, ?, 0)",
        (user_id, guild_id)
    )


def get_guild_setting(guild_id: int, key: str, default: int = 0) -> int:
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT value FROM economy_settings WHERE guild_id = ? AND key = ?", (guild_id, key)
        ).fetchone()
    return row[0] if row else default


def set_guild_setting(guild_id: int, key: str, value: int):
    with _connect() as conn:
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


# ========== LEDGER ==========
def log_change(cursor, guild_id: int, user_id: int, delta: int, reason: str,
               actor_id: int = None, balance_after: int = 0):
    """Catat satu perubahan saldo. Dipanggil di dalam transaksi yang sama."""
    cursor.execute(
        "INSERT INTO economy_log (guild_id, user_id, delta, reason, actor_id, balance_after, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (guild_id, user_id, delta, reason, actor_id, balance_after, str(int(_now().timestamp())))
    )


def _credit(cursor, guild_id: int, user_id: int, amount: int, reason: str, actor_id: int = None) -> int:
    """Tambah saldo + catat ledger. Return saldo setelah perubahan."""
    _ensure_account(cursor, user_id, guild_id)
    cursor.execute(
        "UPDATE economy SET balance = balance + ? WHERE user_id = ? AND guild_id = ?",
        (amount, user_id, guild_id)
    )
    balance_after = cursor.execute(
        "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
    ).fetchone()[0]
    log_change(cursor, guild_id, user_id, amount, reason, actor_id, balance_after)
    return balance_after


def add_balance(guild_id: int, user_id: int, amount: int, reason: str, actor_id: int = None):
    """Tambah saldo secara atomik. Return (saldo_lama, saldo_baru)."""
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _ensure_account(conn.cursor(), user_id, guild_id)
        before = conn.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()[0]
        after = _credit(conn.cursor(), guild_id, user_id, amount, reason, actor_id)
        conn.commit()
        return before, after
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_balance(user_id: int, guild_id: int) -> int:
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()
    return row[0] if row else 0


def debit_balance(guild_id: int, user_id: int, amount: int, reason: str,
                  actor_id: int = None) -> bool:
    """Remove coins if the balance covers them. Return False when it does not."""
    if amount < 1:
        return False
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _ensure_account(cursor, user_id, guild_id)
        # Satu UPDATE bersyarat: saldo tidak bisa minus walau ada dua transaksi bersamaan
        cursor.execute(
            "UPDATE economy SET balance = balance - ? "
            "WHERE user_id = ? AND guild_id = ? AND balance >= ?",
            (amount, user_id, guild_id, amount)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return False
        balance_after = cursor.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()[0]
        log_change(cursor, guild_id, user_id, -amount, reason, actor_id, balance_after)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def transfer_coins(sender_id: int, guild_id: int, target_id: int, amount: int) -> bool:
    """Move coins between two members. Returns False when the sender cannot afford it."""
    if amount < 1:
        return False
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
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
        sender_balance = cursor.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (sender_id, guild_id)
        ).fetchone()[0]
        log_change(cursor, guild_id, sender_id, -amount, "transfer_out", sender_id, sender_balance)
        target_balance = _credit(cursor, guild_id, target_id, amount, "transfer_in", sender_id)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def top_balances(guild_id: int, limit: int = LEADERBOARD_SIZE):
    with _connect() as conn:
        return conn.cursor().execute(
            "SELECT user_id, balance FROM economy WHERE guild_id = ? AND balance > 0 "
            "ORDER BY balance DESC, user_id ASC LIMIT ?",
            (guild_id, limit)
        ).fetchall()


def recent_changes(guild_id: int, user_id: int, limit: int = 10):
    with _connect() as conn:
        return conn.cursor().execute(
            "SELECT delta, reason, created_at FROM economy_log "
            "WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
            (guild_id, user_id, limit)
        ).fetchall()


# ========== ITEM BONUSES ==========
def get_bonuses(user_id: int, guild_id: int):
    """Return (xp_multiplier, work_multiplier, badge) milik member."""
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT xp_multiplier, work_multiplier, badge FROM economy_bonus "
            "WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()
    if not row:
        return 1.0, 1.0, None
    return row[0] or 1.0, row[1] or 1.0, row[2]


def grant_item_bonus(cursor, user_id: int, guild_id: int, xp_multiplier: float = 1.0,
                     work_multiplier: float = 1.0, badge: str = None):
    """Terapkan efek item. Multiplier diambil nilai tertinggi, badge terbaru dipakai."""
    cursor.execute(
        "INSERT INTO economy_bonus (user_id, guild_id, xp_multiplier, work_multiplier, badge) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, guild_id) DO UPDATE SET "
        "xp_multiplier = MAX(xp_multiplier, excluded.xp_multiplier), "
        "work_multiplier = MAX(work_multiplier, excluded.work_multiplier), "
        "badge = COALESCE(excluded.badge, badge)",
        (user_id, guild_id, xp_multiplier, work_multiplier, badge)
    )


# ========== REWARD LOGIC ==========
def claim_daily(user_id: int, guild_id: int):
    """Return ((reward, streak, milestone), None) atau (None, ready_at) saat cooldown."""
    now = _now()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _ensure_account(cursor, user_id, guild_id)
        last_daily, streak = cursor.execute(
            "SELECT last_daily, daily_streak FROM economy WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()

        last_claim = _parse_timestamp(last_daily)
        if last_claim:
            ready_at = last_claim + DAILY_COOLDOWN
            if ready_at > now:
                conn.rollback()
                return None, ready_at
            # Klaim berurutan dalam 48 jam dihitung sebagai streak, lewat dari itu direset
            streak = streak + 1 if last_claim + DAILY_STREAK_WINDOW >= now else 1
        else:
            streak = 1

        streak = min(streak, DAILY_MAX_STREAK)
        milestone = DAILY_MILESTONES.get(streak, 0)
        reward = DAILY_BASE + DAILY_STREAK_BONUS * (streak - 1) + milestone
        cursor.execute(
            "UPDATE economy SET balance = balance + ?, last_daily = ?, daily_streak = ? "
            "WHERE user_id = ? AND guild_id = ?",
            (reward, str(int(now.timestamp())), streak, user_id, guild_id)
        )
        balance_after = cursor.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()[0]
        log_change(cursor, guild_id, user_id, reward, "daily", user_id, balance_after)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return (reward, streak, milestone), None


def get_work_config(guild_id: int):
    """Return (cooldown_minutes, work_min, work_max) for this server."""
    cooldown = get_guild_setting(guild_id, WORK_COOLDOWN_KEY, WORK_COOLDOWN_MINUTES)
    low = get_guild_setting(guild_id, WORK_MIN_KEY, WORK_MIN)
    high = get_guild_setting(guild_id, WORK_MAX_KEY, WORK_MAX)
    cooldown = min(max(0, cooldown), MAX_WORK_COOLDOWN_MINUTES)
    return cooldown, min(low, high), max(low, high)


def apply_work_settings(guild_id: int, cooldown_minutes: int = None,
                        work_min: int = None, work_max: int = None,
                        bobux_cap: int = None):
    """Simpan setting ekonomi untuk satu server. Return pesan error, atau None kalau berhasil."""
    _, current_min, current_max = get_work_config(guild_id)
    new_min = current_min if work_min is None else work_min
    new_max = current_max if work_max is None else work_max

    if any(v is not None and v < 0 for v in (cooldown_minutes, work_min, work_max, bobux_cap)):
        return "Values must be 0 or higher."
    if cooldown_minutes is not None and cooldown_minutes > MAX_WORK_COOLDOWN_MINUTES:
        return f"Work cooldown cannot exceed {MAX_WORK_COOLDOWN_MINUTES:,} minutes (7 days)."
    if new_min > MAX_WORK_INCOME or new_max > MAX_WORK_INCOME:
        return f"Work income cannot exceed {MAX_WORK_INCOME:,} per shift."
    if new_min > new_max:
        return f"Minimum income cannot be higher than maximum ({new_min:,} - {new_max:,})."
    if bobux_cap is not None and bobux_cap > MAX_TRANSFER:
        return f"The /give bobux cap cannot exceed {MAX_TRANSFER:,}."

    for key, value in (
        (WORK_COOLDOWN_KEY, cooldown_minutes),
        (WORK_MIN_KEY, work_min),
        (WORK_MAX_KEY, work_max),
        (BOBUX_CAP_KEY, bobux_cap),
    ):
        if value is not None:
            set_guild_setting(guild_id, key, value)
    return None


# Nama lama dipertahankan supaya pemanggil lain tetap jalan.
def update_work_config(guild_id: int, cooldown_minutes: int = None,
                       work_min: int = None, work_max: int = None,
                       bobux_cap: int = None):
    return apply_work_settings(guild_id, cooldown_minutes, work_min, work_max, bobux_cap)


def work_shift(user_id: int, guild_id: int):
    """Start a work shift.

    Return (payout, next_reward, ready_at, first_time) on success, or
    (None, None, ready_at, False) while on cooldown. The payout is the reward
    earned during the previous shift; next_reward is the reward for this shift,
    which will be paid out the next time the member works.
    """
    cooldown_minutes, work_min, work_max = get_work_config(guild_id)
    _, work_multiplier, _ = get_bonuses(user_id, guild_id)
    now = _now()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        _ensure_account(cursor, user_id, guild_id)
        row = cursor.execute(
            "SELECT last_work, work_pending FROM economy WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()
        last_work, pending = row[0], (row[1] or 0)

        last_shift = _parse_timestamp(last_work)
        first_time = last_shift is None
        if last_shift:
            ready_at = last_shift + timedelta(minutes=cooldown_minutes)
            if ready_at > now:
                conn.rollback()
                return None, None, ready_at, False

        payout = 0 if first_time else int(pending or 0)
        next_reward = max(1, round(random.randint(work_min, work_max) * work_multiplier)) if work_max > 0 else 0

        if payout > 0:
            cursor.execute(
                "UPDATE economy SET balance = balance + ? WHERE user_id = ? AND guild_id = ?",
                (payout, user_id, guild_id)
            )
            balance_after = cursor.execute(
                "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
            ).fetchone()[0]
            log_change(cursor, guild_id, user_id, payout, "work", user_id, balance_after)

        cursor.execute(
            "UPDATE economy SET last_work = ?, work_pending = ? "
            "WHERE user_id = ? AND guild_id = ?",
            (str(int(now.timestamp())), next_reward, user_id, guild_id)
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    ready_at = now + timedelta(minutes=cooldown_minutes)
    return payout, next_reward, ready_at, first_time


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


def format_bobux_cap(guild_id: int) -> str:
    return format_coins(get_guild_setting(guild_id, BOBUX_CAP_KEY, BOBUX_CAP_DEFAULT))


async def send_balance(interaction: discord.Interaction, user: discord.Member):
    balance = get_balance(user.id, interaction.guild.id)
    _, _, badge = get_bonuses(user.id, interaction.guild.id)
    embed = discord.Embed(
        title=f"{CURRENCY_NAME} Balance",
        description=f"{user.mention} has **{format_coins(balance)}**."
                    + (f"\nBadge: {badge}" if badge else ""),
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def send_daily(interaction: discord.Interaction):
    result, ready_at = claim_daily(interaction.user.id, interaction.guild.id)
    if result is None:
        return await interaction.response.send_message(
            f"You already claimed your daily reward. Come back <t:{int(ready_at.timestamp())}:R>."
        )

    reward, streak, milestone = result
    balance = get_balance(interaction.user.id, interaction.guild.id)
    description = (
        f"You received **{format_coins(reward)}** (streak: **{streak} day(s)**).\n"
        f"New balance: **{format_coins(balance)}**"
    )
    if milestone:
        description += f"\n🎉 **{streak}-day streak milestone:** +{format_coins(milestone)} extra!"
    for achievement in check_achievements(interaction.user.id, interaction.guild.id):
        description += "\n" + format_unlock(achievement)
    embed = discord.Embed(
        title="Daily Reward Claimed",
        description=description,
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)


async def send_work(interaction: discord.Interaction):
    payout, next_reward, ready_at, first_time = work_shift(interaction.user.id, interaction.guild.id)
    if payout is None and next_reward is None:
        return await interaction.response.send_message(
            f"You are still tired. You can work again <t:{int(ready_at.timestamp())}:R>."
        )

    name = discord.utils.escape_markdown(interaction.user.display_name)
    cooldown_minutes, _, _ = get_work_config(interaction.guild.id)
    if cooldown_minutes == 1:
        time_text = "1 minute"
    else:
        time_text = f"{cooldown_minutes} minutes"
    if first_time:
        description = (
            f"{name}, you started working. Come back in **{time_text}** "
            f"to claim your paycheck of {format_coins(next_reward)}."
        )
    else:
        description = (
            f"{name}, you started working again. You gain {format_coins(payout)} from your last work. "
            f"Come back in **{time_text}** to claim your paycheck of "
            f"{format_coins(next_reward)} to work again."
        )
    embed = discord.Embed(
        title="Work",
        description=description,
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)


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
    unlocked_lines = [
        format_unlock(achievement)
        for achievement in check_achievements(interaction.user.id, interaction.guild.id)
    ]
    unlocked_lines += [
        format_unlock(achievement, target.mention)
        for achievement in check_achievements(target.id, interaction.guild.id)
    ]
    embed = discord.Embed(
        title="Payment Sent",
        description=(
            f"You paid **{format_coins(amount)}** to {target.mention}.\n"
            f"Your balance: **{format_coins(sender_balance)}**\n"
            f"{target.mention}'s balance: **{format_coins(target_balance)}**"
            + ("\n" + "\n".join(unlocked_lines) if unlocked_lines else "")
        ),
        color=discord.Color.blue()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class LeaderboardView(discord.ui.View):
    """Papan skor dengan tombol Previous/Next, hanya untuk pemanggilnya."""

    PER_PAGE = 10

    def __init__(self, author_id: int, guild_name: str, rows):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.guild_name = guild_name
        self.rows = rows
        self.page = 0

        self.previous_button = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary)
        self.page_label = discord.ui.Button(label="Page", style=discord.ButtonStyle.secondary, disabled=True)
        self.next_button = discord.ui.Button(label="Next", style=discord.ButtonStyle.primary)
        self.previous_button.callback = self.go_previous
        self.next_button.callback = self.go_next
        for item in (self.previous_button, self.page_label, self.next_button):
            self.add_item(item)
        self._sync()

    @property
    def total_pages(self):
        return max(1, (len(self.rows) + self.PER_PAGE - 1) // self.PER_PAGE)

    def _sync(self):
        self.page_label.label = f"Page {self.page + 1}/{self.total_pages}"
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        start = self.page * self.PER_PAGE
        chunk = self.rows[start:start + self.PER_PAGE]
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = [
            f"{medals.get(pos, f'**{pos}.**')} <@{user_id}> - **{format_coins(balance)}**"
            for pos, (user_id, balance) in enumerate(chunk, start=start + 1)
        ]
        embed = discord.Embed(
            title=f"Richest Members - {CURRENCY_NAME}",
            description="\n".join(lines),
            color=discord.Color.blue()
        )
        embed.set_footer(text=f"Top {len(self.rows)} balances in {self.guild_name}")
        return embed

    async def _show(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def go_previous(self, interaction: discord.Interaction):
        self.page = max(0, self.page - 1)
        await self._show(interaction)

    async def go_next(self, interaction: discord.Interaction):
        self.page = min(self.total_pages - 1, self.page + 1)
        await self._show(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Run `/coins leaderboard` yourself to browse it.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_leaderboard(interaction: discord.Interaction):
    if not await enforce_command_channel(interaction, "leaderboard"):
        return

    rows = top_balances(interaction.guild.id, LEADERBOARD_MAX_ROWS)
    if not rows:
        return await interaction.response.send_message(
            f"No one has earned any {CURRENCY_NAME} yet. Try /coins daily or /coins work."
        )

    view = LeaderboardView(interaction.user.id, interaction.guild.name, rows)
    await interaction.response.send_message(embed=view.build_embed(), view=view)
