"""Server shop: daftar item dan pembelian sederhana memakai Bobux."""
import sqlite3
from datetime import datetime

import discord

from market import DB_NAME
from economy import CURRENCY_EMOJI, format_coins, get_balance

# Katalog masih placeholder. Tambah entri baru cukup di list ini.
SHOP_ITEMS = [
    {
        "id": "obama",
        "name": "Obama",
        "price": 500,
        "description": "Placeholder shop item.",
    },
]

ITEMS_BY_ID = {item["id"]: item for item in SHOP_ITEMS}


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


def purchase_item(user_id: int, guild_id: int, item: dict) -> bool:
    """Potong saldo dan catat pembelian dalam satu transaksi.

    Return False kalau saldo tidak cukup; saldo tidak pernah bisa minus.
    """
    price = item["price"]
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE economy SET balance = balance - ? "
            "WHERE user_id = ? AND guild_id = ? AND balance >= ?",
            (price, user_id, guild_id, price)
        )
        if cursor.rowcount == 0:
            return False
        cursor.execute(
            "INSERT INTO shop_purchases (user_id, guild_id, item_id, item_name, price, purchased_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, guild_id, item["id"], item["name"], price, datetime.now().isoformat())
        )
        conn.commit()
    return True


# ========== UI ==========
def build_shop_embed() -> discord.Embed:
    lines = [
        f"**{item['name']}** - {format_coins(item['price'])}\n{item['description']}"
        for item in SHOP_ITEMS
    ]
    return discord.Embed(
        title="Shop",
        description="\n\n".join(lines) + "\n\nUse `/buy` to purchase an item.",
        color=discord.Color.blurple()
    )


async def send_shop(interaction: discord.Interaction):
    if not SHOP_ITEMS:
        return await interaction.response.send_message("The shop is empty right now.", ephemeral=True)
    await interaction.response.send_message(embed=build_shop_embed())


async def send_buy(interaction: discord.Interaction, item_id: str):
    item = ITEMS_BY_ID.get(item_id)
    if item is None:
        return await interaction.response.send_message("That item is not available.", ephemeral=True)

    if not purchase_item(interaction.user.id, interaction.guild.id, item):
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_EMOJI}. **{item['name']}** costs "
            f"**{format_coins(item['price'])}** and your balance is **{format_coins(balance)}**.",
            ephemeral=True
        )

    balance = get_balance(interaction.user.id, interaction.guild.id)
    embed = discord.Embed(
        title="Purchase Complete",
        description=(
            f"You bought **{item['name']}** for **{format_coins(item['price'])}**.\n"
            f"Remaining balance: **{format_coins(balance)}**"
        ),
        color=discord.Color.green()
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)
