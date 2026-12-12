"""Achievements and profile badges for RaDS.

Each achievement has one metric and one target. Progress is read from tables
that already exist (levels, economy, trivia, shop and the economy ledger), so
no extra counter table is needed. A member unlocks an achievement when the bot
checks after an action and the metric has reached the target.
"""

import sqlite3
import time

import discord

from market import DB_NAME

# id, name, description, badge, metric, target
ACHIEVEMENTS = (
    ("level_10", "Rising star", "Reach Level 10.", "LVL 10", "level", 10),
    ("rich_10k", "Deep pockets", "Hold 10,000 Bobux at once.", "10K", "balance", 10_000),
    ("trivia_50", "Quiz master", "Answer 50 trivia questions correctly.", "QUIZ", "trivia_correct", 50),
    ("blackjack_10", "Card shark", "Win 10 blackjack hands.", "BJ 10", "blackjack_wins", 10),
    ("shopper_5", "Shopper", "Buy 5 items from the shop.", "SHOP 5", "items_bought", 5),
    ("streak_7", "Loyal", "Reach a 7-day daily streak.", "7 DAY", "daily_streak", 7),
)

FIELDS = ("id", "name", "description", "badge", "metric", "target")


# ========== DATABASE ==========
def migrate_achievements_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS achievements (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        badge TEXT NOT NULL,
        metric TEXT NOT NULL,
        target INTEGER NOT NULL
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS user_achievements (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        achievement_id TEXT NOT NULL,
        unlocked_at INTEGER NOT NULL,
        PRIMARY KEY (user_id, guild_id, achievement_id)
    )''')
    # Pilihan badge untuk rank card: 'auto', 'shop', 'none', atau ID achievement.
    cursor.execute('''CREATE TABLE IF NOT EXISTS badge_preferences (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        choice TEXT NOT NULL DEFAULT 'auto',
        PRIMARY KEY (user_id, guild_id)
    )''')
    # Simpan definisi di database supaya teks dan target bisa diubah tanpa migrasi baru.
    for achievement_id, name, description, badge, metric, target in ACHIEVEMENTS:
        cursor.execute(
            "INSERT INTO achievements (id, name, description, badge, metric, target) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "name = excluded.name, description = excluded.description, "
            "badge = excluded.badge, metric = excluded.metric, target = excluded.target",
            (achievement_id, name, description, badge, metric, target),
        )


def _connect():
    return sqlite3.connect(DB_NAME, timeout=10)


def _now() -> int:
    return int(time.time())


def get_definitions() -> list:
    """Every achievement, in the order the bot added it."""
    try:
        with _connect() as conn:
            rows = conn.cursor().execute(
                f"SELECT {', '.join(FIELDS)} FROM achievements ORDER BY rowid"
            ).fetchall()
    except sqlite3.Error:
        rows = []
    if not rows:
        return [dict(zip(FIELDS, row)) for row in ACHIEVEMENTS]
    return [dict(zip(FIELDS, row)) for row in rows]


# ========== PROGRESS ==========
def get_progress(user_id: int, guild_id: int) -> dict:
    """Current value for every metric, from data the bot already stores."""
    with _connect() as conn:
        cursor = conn.cursor()
        level = cursor.execute(
            "SELECT level FROM levels WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()
        account = cursor.execute(
            "SELECT balance, daily_streak FROM economy WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        ).fetchone()
        trivia = cursor.execute(
            "SELECT COUNT(*) FROM trivia_answers a JOIN trivia_events e ON e.id = a.event_id "
            "WHERE a.user_id = ? AND e.guild_id = ? AND a.is_correct = 1",
            (user_id, guild_id),
        ).fetchone()
        # Setiap kemenangan blackjack mencatat satu baris payout di ledger.
        blackjack_wins = cursor.execute(
            "SELECT COUNT(*) FROM economy_log WHERE guild_id = ? AND user_id = ? "
            "AND reason = 'blackjack_payout'",
            (guild_id, user_id),
        ).fetchone()
        bought = cursor.execute(
            "SELECT COUNT(*) FROM shop_purchases WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        ).fetchone()
    return {
        "level": level[0] if level else 0,
        "balance": account[0] if account else 0,
        "daily_streak": account[1] if account else 0,
        "trivia_correct": trivia[0] if trivia else 0,
        "blackjack_wins": blackjack_wins[0] if blackjack_wins else 0,
        "items_bought": bought[0] if bought else 0,
    }


def get_unlocked(user_id: int, guild_id: int) -> dict:
    """Achievement ID -> unlock timestamp."""
    with _connect() as conn:
        rows = conn.cursor().execute(
            "SELECT achievement_id, unlocked_at FROM user_achievements "
            "WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        ).fetchall()
    return {row[0]: row[1] for row in rows}


def get_equipped_badge(user_id: int, guild_id: int):
    """Badge of the newest unlocked achievement, or None."""
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT a.badge FROM user_achievements ua "
            "JOIN achievements a ON a.id = ua.achievement_id "
            "WHERE ua.user_id = ? AND ua.guild_id = ? "
            "ORDER BY ua.unlocked_at DESC, ua.achievement_id DESC LIMIT 1",
            (user_id, guild_id),
        ).fetchone()
    return row[0] if row else None


def get_shop_badge(user_id: int, guild_id: int):
    """Badge from a bought shop item, or None."""
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT badge FROM economy_bonus WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        ).fetchone()
    return row[0] if row and row[0] else None


def get_badge_choice(user_id: int, guild_id: int) -> str:
    with _connect() as conn:
        row = conn.cursor().execute(
            "SELECT choice FROM badge_preferences WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id),
        ).fetchone()
    return row[0] if row else "auto"


def set_badge_choice(user_id: int, guild_id: int, choice: str):
    with _connect() as conn:
        conn.execute(
            "INSERT INTO badge_preferences (user_id, guild_id, choice) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id, guild_id) DO UPDATE SET choice = excluded.choice",
            (user_id, guild_id, choice),
        )


def _achievement_by_id(achievement_id: str):
    for achievement in get_definitions():
        if achievement["id"] == achievement_id:
            return achievement
    return None


def resolve_badge(user_id: int, guild_id: int, shop_badge: str = None):
    """Badge to draw on the rank card, based on the member's choice.

    'auto' keeps the old behaviour: shop badge first, then the newest
    achievement. A saved choice is used until the member changes it.
    """
    choice = get_badge_choice(user_id, guild_id)
    fallback = shop_badge or get_equipped_badge(user_id, guild_id)
    if choice == "none":
        return None
    if choice == "shop":
        return shop_badge or fallback
    if choice != "auto":
        achievement = _achievement_by_id(choice)
        if achievement and choice in get_unlocked(user_id, guild_id):
            return achievement["badge"]
        return fallback
    return fallback


def check_achievements(user_id: int, guild_id: int) -> list:
    """Unlock every achievement whose target is reached. Return the new ones."""
    definitions = get_definitions()
    if not definitions:
        return []
    progress = get_progress(user_id, guild_id)
    unlocked = get_unlocked(user_id, guild_id)
    now = _now()
    newly_unlocked = []
    with _connect() as conn:
        cursor = conn.cursor()
        for achievement in definitions:
            if achievement["id"] in unlocked:
                continue
            if progress.get(achievement["metric"], 0) < achievement["target"]:
                continue
            result = cursor.execute(
                "INSERT OR IGNORE INTO user_achievements "
                "(user_id, guild_id, achievement_id, unlocked_at) VALUES (?, ?, ?, ?)",
                (user_id, guild_id, achievement["id"], now),
            )
            if result.rowcount > 0:
                newly_unlocked.append(achievement)
    return newly_unlocked


def get_achievements(user_id: int, guild_id: int) -> list:
    """Every achievement with its progress and unlock time (None while locked)."""
    progress = get_progress(user_id, guild_id)
    unlocked = get_unlocked(user_id, guild_id)
    return [
        (achievement, progress.get(achievement["metric"], 0), unlocked.get(achievement["id"]))
        for achievement in get_definitions()
    ]


# ========== TEXT & UI ==========
def format_unlock(achievement: dict, owner: str = None) -> str:
    label = f" for {owner}" if owner else ""
    return (
        f"🏆 New achievement{label}: **{achievement['name']}** "
        f"({achievement['badge']} badge)"
    )


async def send_achievements(interaction: discord.Interaction, target: discord.Member = None):
    """Show the achievements of `target`, or of the caller when target is None."""
    target = target or interaction.user
    rows = get_achievements(target.id, interaction.guild.id)
    if not rows:
        return await interaction.response.send_message(
            "No achievements are set up yet.", ephemeral=True
        )

    lines = []
    unlocked_count = 0
    for achievement, progress, unlocked_at in rows:
        if unlocked_at:
            unlocked_count += 1
            lines.append(f"✅ **{achievement['name']}** — {achievement['description']}")
        else:
            shown = min(progress, achievement["target"])
            lines.append(
                f"🔒 **{achievement['name']}** — {achievement['description']} "
                f"({shown:,}/{achievement['target']:,})"
            )

    badge = resolve_badge(
        target.id, interaction.guild.id,
        get_shop_badge(target.id, interaction.guild.id),
    )
    is_self = target.id == interaction.user.id
    title = "Achievements" if is_self else f"Achievements — {target.display_name}"
    embed = discord.Embed(
        title=title,
        description="\n".join(lines),
        color=discord.Color.gold(),
    )
    footer = f"{unlocked_count}/{len(rows)} unlocked · Rank card badge: {badge or 'none'}"
    if is_self:
        footer += " · Change it with /badge"
    embed.set_footer(text=footer)
    await interaction.response.send_message(embed=embed, ephemeral=True)


def _badge_options(user_id: int, guild_id: int) -> list:
    options = [
        discord.SelectOption(
            label="Automatic", value="auto",
            description="Shop badge first, then your newest achievement",
        ),
        discord.SelectOption(
            label="No badge", value="none",
            description="Show no badge on your rank card",
        ),
    ]
    shop_badge = get_shop_badge(user_id, guild_id)
    if shop_badge:
        options.append(
            discord.SelectOption(
                label=f"Shop badge: {shop_badge}", value="shop",
                description="Badge from the item you bought",
            )
        )
    for achievement, _, unlocked_at in get_achievements(user_id, guild_id):
        if unlocked_at:
            options.append(
                discord.SelectOption(
                    label=f"Achievement: {achievement['name']}",
                    value=achievement["id"],
                    description=f"{achievement['badge']} badge",
                )
            )
    return options[:25]


def _build_badge_embed(user_id: int, guild_id: int) -> discord.Embed:
    choice = get_badge_choice(user_id, guild_id)
    shop_badge = get_shop_badge(user_id, guild_id)
    shown = resolve_badge(user_id, guild_id, shop_badge)
    choice_text = {"auto": "Automatic", "none": "No badge", "shop": "Shop badge"}.get(choice)
    if choice_text is None:
        achievement = _achievement_by_id(choice)
        choice_text = f"Achievement: {achievement['name']}" if achievement else "Automatic"
    embed = discord.Embed(
        title="Rank card badge",
        description=(
            f"Current choice: **{choice_text}**\n"
            f"Shown on `/rank`: **{shown or 'no badge'}**\n\n"
            "Pick a badge below. Automatic keeps the shop badge first, then your newest "
            "achievement."
        ),
        color=discord.Color.purple(),
    )
    return embed


class BadgeSelect(discord.ui.Select):
    def __init__(self, options):
        super().__init__(placeholder="Choose the badge for your rank card", options=options)

    async def callback(self, interaction: discord.Interaction):
        choice = self.values[0]
        if choice not in ("auto", "none", "shop"):
            if choice not in get_unlocked(interaction.user.id, interaction.guild.id):
                return await interaction.response.send_message(
                    "You have not unlocked that achievement.", ephemeral=True
                )
        set_badge_choice(interaction.user.id, interaction.guild.id, choice)
        await interaction.response.edit_message(
            embed=_build_badge_embed(interaction.user.id, interaction.guild.id),
            view=self.view,
        )


class BadgeView(discord.ui.View):
    """Only the member who ran /badge can change the selection."""

    def __init__(self, author_id: int, options):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.add_item(BadgeSelect(options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Run `/badge` yourself to change your badge.", ephemeral=True
        )
        return False


async def send_badge_panel(interaction: discord.Interaction):
    view = BadgeView(
        interaction.user.id, _badge_options(interaction.user.id, interaction.guild.id)
    )
    await interaction.response.send_message(
        embed=_build_badge_embed(interaction.user.id, interaction.guild.id),
        view=view, ephemeral=True,
    )
