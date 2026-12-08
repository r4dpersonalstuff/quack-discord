"""Server shop: daftar item, pembelian, dan inventory memakai Bobux."""
import sqlite3
from datetime import datetime, timezone

import discord

from market import DB_NAME
from economy import (
    CURRENCY_EMOJI, format_coins, get_balance, log_change, grant_item_bonus, get_bonuses
)

# Katalog item. `effects` opsional: badge tampil di rank card & /balance,
# multiplier menaikkan XP per pesan dan pendapatan /work.
SHOP_ITEMS = [
    {
        "id": "obama",
        "name": "Obama",
        "price": 500,
        "description": (
            "Grants the Collector badge on your rank card "
            "and a small bonus to XP and work income."
        ),
        "effects": {"badge": "Collector", "xp_multiplier": 1.05, "work_multiplier": 1.05},
    },
]

ITEMS_BY_ID = {item["id"]: item for item in SHOP_ITEMS}
ITEMS_PER_PAGE = 5


# ========== DATABASE ==========
def migrate_shop_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS shop_purchases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        item_name TEXT NOT NULL,
        price INTEGER NOT NULL,
        purchased_at TEXT NOT NULL
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS shop_inventory (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        item_name TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        first_acquired_at TEXT NOT NULL,
        last_acquired_at TEXT NOT NULL,
        PRIMARY KEY (user_id, guild_id, item_id)
    )''')


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def purchase_item(user_id: int, guild_id: int, item: dict):
    """Potong saldo, catat pembelian, tambah inventory, terapkan efek.

    Return (quantity, saldo_baru) kalau berhasil, atau None kalau saldo kurang.
    """
    price = item["price"]
    effects = item.get("effects") or {}
    conn = sqlite3.connect(DB_NAME, timeout=10)
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE economy SET balance = balance - ? "
            "WHERE user_id = ? AND guild_id = ? AND balance >= ?",
            (price, user_id, guild_id, price)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None

        now = _now_iso()
        cursor.execute(
            "INSERT INTO shop_purchases (user_id, guild_id, item_id, item_name, price, purchased_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, guild_id, item["id"], item["name"], price, now)
        )
        cursor.execute(
            "INSERT INTO shop_inventory "
            "(user_id, guild_id, item_id, item_name, quantity, first_acquired_at, last_acquired_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?) ON CONFLICT(user_id, guild_id, item_id) DO UPDATE SET "
            "quantity = quantity + 1, last_acquired_at = excluded.last_acquired_at",
            (user_id, guild_id, item["id"], item["name"], now, now)
        )
        quantity = cursor.execute(
            "SELECT quantity FROM shop_inventory WHERE user_id = ? AND guild_id = ? AND item_id = ?",
            (user_id, guild_id, item["id"])
        ).fetchone()[0]

        grant_item_bonus(
            cursor, user_id, guild_id,
            xp_multiplier=effects.get("xp_multiplier", 1.0),
            work_multiplier=effects.get("work_multiplier", 1.0),
            badge=effects.get("badge")
        )

        balance_after = cursor.execute(
            "SELECT balance FROM economy WHERE user_id = ? AND guild_id = ?", (user_id, guild_id)
        ).fetchone()[0]
        log_change(cursor, guild_id, user_id, -price, f"purchase:{item['id']}", user_id, balance_after)
        conn.commit()
        return quantity, balance_after
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_inventory(user_id: int, guild_id: int):
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        return conn.cursor().execute(
            "SELECT item_id, item_name, quantity FROM shop_inventory "
            "WHERE user_id = ? AND guild_id = ? ORDER BY last_acquired_at DESC",
            (user_id, guild_id)
        ).fetchall()


# ========== UI ==========
def _format_effects(item: dict) -> str:
    effects = item.get("effects") or {}
    parts = []
    if effects.get("badge"):
        parts.append(f"badge {effects['badge']}")
    if effects.get("xp_multiplier", 1.0) > 1.0:
        parts.append(f"+{round((effects['xp_multiplier'] - 1) * 100)}% XP")
    if effects.get("work_multiplier", 1.0) > 1.0:
        parts.append(f"+{round((effects['work_multiplier'] - 1) * 100)}% work income")
    return ", ".join(parts)


def build_shop_embed(page: int = 0) -> discord.Embed:
    total_pages = max(1, (len(SHOP_ITEMS) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
    page = min(max(0, page), total_pages - 1)
    chunk = SHOP_ITEMS[page * ITEMS_PER_PAGE:(page + 1) * ITEMS_PER_PAGE]

    blocks = []
    for item in chunk:
        block = f"**{item['name']}** - {format_coins(item['price'])}\n{item['description']}"
        effects = _format_effects(item)
        if effects:
            block += f"\nEffects: {effects}"
        blocks.append(block)

    embed = discord.Embed(
        title="Shop",
        description="\n\n".join(blocks) + "\n\nUse `/buy` to purchase an item.",
        color=discord.Color.blurple()
    )
    embed.set_footer(text=f"Page {page + 1}/{total_pages}")
    return embed


class ShopView(discord.ui.View):
    """Katalog dengan tombol Previous/Next, hanya untuk pemanggilnya."""

    def __init__(self, author_id: int):
        super().__init__(timeout=180)
        self.author_id = author_id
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
        return max(1, (len(SHOP_ITEMS) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)

    def _sync(self):
        self.page_label.label = f"Page {self.page + 1}/{self.total_pages}"
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    async def _show(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(embed=build_shop_embed(self.page), view=self)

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
            "Run `/shop` yourself to browse the catalogue.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_shop(interaction: discord.Interaction):
    if not SHOP_ITEMS:
        return await interaction.response.send_message("The shop is empty right now.", ephemeral=True)
    view = ShopView(interaction.user.id)
    await interaction.response.send_message(embed=build_shop_embed(0), view=view)


async def send_buy(interaction: discord.Interaction, item_id: str):
    item = ITEMS_BY_ID.get(item_id)
    if item is None:
        return await interaction.response.send_message("That item is not available.")

    result = purchase_item(interaction.user.id, interaction.guild.id, item)
    if result is None:
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_EMOJI}. **{item['name']}** costs "
            f"**{format_coins(item['price'])}** and your balance is **{format_coins(balance)}**."
        )

    quantity, balance = result
    description = (
        f"You bought **{item['name']}** for **{format_coins(item['price'])}**.\n"
        f"You now own **{quantity}**. Remaining balance: **{format_coins(balance)}**"
    )
    effects = _format_effects(item)
    if effects:
        description += f"\nActive effects: {effects}"
    embed = discord.Embed(
        title="Purchase Complete",
        description=description,
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed)


async def send_inventory(interaction: discord.Interaction):
    rows = get_inventory(interaction.user.id, interaction.guild.id)
    if not rows:
        return await interaction.response.send_message(
            "Your inventory is empty. Visit `/shop` to buy something.", ephemeral=True
        )

    lines = []
    for item_id, item_name, quantity in rows:
        item = ITEMS_BY_ID.get(item_id)
        effects = _format_effects(item) if item else ""
        line = f"**{item_name}** x{quantity}"
        if effects:
            line += f" - {effects}"
        lines.append(line)

    _, _, badge = get_bonuses(interaction.user.id, interaction.guild.id)
    embed = discord.Embed(
        title="Your Inventory",
        description="\n".join(lines),
        color=discord.Color.blurple()
    )
    if badge:
        embed.set_footer(text=f"Active badge: {badge}")
    await interaction.response.send_message(embed=embed, ephemeral=True)
