"""Server shop: daftar item, pembelian, dan inventory memakai Bobux."""
import re
import sqlite3
from datetime import datetime, timezone

import discord

import audit
from market import DB_NAME
from achievements import check_achievements, format_unlock
from economy import (
    CURRENCY_EMOJI, format_coins, get_balance, log_change, grant_item_bonus, get_bonuses
)

# Katalog item disimpan di database dan diisi lewat /shopadmin create.
ITEMS_PER_PAGE = 5
# A select menu holds at most 25 options, so the manage panel pages through them.
PICKER_PAGE_SIZE = 25
MAX_ITEM_NAME = 80
MAX_ITEM_PERKS = 500
MAX_ITEM_PRICE = 1_000_000
MAX_ITEM_BADGE = 32
MAX_ITEM_BONUS = 100


# ========== DATABASE ==========
def migrate_shop_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS shop_items (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        price INTEGER NOT NULL,
        perks TEXT NOT NULL DEFAULT '',
        badge TEXT NOT NULL DEFAULT '',
        xp_bonus INTEGER NOT NULL DEFAULT 0,
        work_bonus INTEGER NOT NULL DEFAULT 0,
        role_id INTEGER NOT NULL DEFAULT 0,
        created_by INTEGER,
        created_at TEXT NOT NULL
    )''')
    # Tambah kolom efek untuk database lama yang belum punya kolom ini.
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(shop_items)").fetchall()}
    for column, definition in (
        ("badge", "TEXT NOT NULL DEFAULT ''"),
        ("xp_bonus", "INTEGER NOT NULL DEFAULT 0"),
        ("work_bonus", "INTEGER NOT NULL DEFAULT 0"),
        ("role_id", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if column not in columns:
            cursor.execute(f"ALTER TABLE shop_items ADD COLUMN {column} {definition}")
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


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return (slug or "item")[:60]


def _build_effects(badge: str, xp_bonus: int, work_bonus: int) -> dict:
    """Turn the stored bonus values into the effect keys that purchases use."""
    effects = {}
    if badge:
        effects["badge"] = badge
    if xp_bonus:
        effects["xp_multiplier"] = 1 + min(max(xp_bonus, 0), MAX_ITEM_BONUS) / 100
    if work_bonus:
        effects["work_multiplier"] = 1 + min(max(work_bonus, 0), MAX_ITEM_BONUS) / 100
    return effects


def get_shop_items() -> list:
    """Return every item in the shop, oldest first."""
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        rows = conn.cursor().execute(
            "SELECT id, name, price, perks, badge, xp_bonus, work_bonus, role_id "
            "FROM shop_items ORDER BY created_at ASC, rowid ASC"
        ).fetchall()
    return [
        {
            "id": item_id,
            "name": name,
            "price": price,
            "description": perks or "",
            "effects": _build_effects(badge or "", xp_bonus or 0, work_bonus or 0),
            "role_id": role_id or 0,
        }
        for item_id, name, price, perks, badge, xp_bonus, work_bonus, role_id in rows
    ]


def find_shop_item(item_id: str):
    for item in get_shop_items():
        if item["id"] == item_id:
            return item
    return None


def create_shop_item(
    name: str,
    price: int,
    perks: str,
    created_by: int,
    badge: str = "",
    xp_bonus: int = 0,
    work_bonus: int = 0,
    role_id: int = 0,
):
    """Add a new item. Return its ID, or None if the name is already used."""
    item_id = _slugify(name)
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        cursor = conn.cursor()
        exists = cursor.execute(
            "SELECT 1 FROM shop_items WHERE id = ? OR lower(name) = lower(?)",
            (item_id, name)
        ).fetchone()
        if exists:
            return None
        cursor.execute(
            "INSERT INTO shop_items "
            "(id, name, price, perks, badge, xp_bonus, work_bonus, role_id, created_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item_id, name, price, perks, badge, min(max(xp_bonus, 0), MAX_ITEM_BONUS),
             min(max(work_bonus, 0), MAX_ITEM_BONUS), role_id or 0, created_by, _now_iso())
        )
        conn.commit()
    return item_id


def update_shop_item(
    item_id: str,
    name: str,
    price: int,
    perks: str,
    badge: str = "",
    xp_bonus: int = 0,
    work_bonus: int = 0,
    role_id: int = 0,
):
    """Change every field of an item. Return an error text, or None on success.

    The item ID stays the same, so old purchases and inventories keep working.
    """
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        cursor = conn.cursor()
        exists = cursor.execute(
            "SELECT 1 FROM shop_items WHERE id != ? AND lower(name) = lower(?)",
            (item_id, name)
        ).fetchone()
        if exists:
            return f"An item named **{name}** already exists."
        cursor.execute(
            "UPDATE shop_items SET name = ?, price = ?, perks = ?, badge = ?, "
            "xp_bonus = ?, work_bonus = ?, role_id = ? WHERE id = ?",
            (name, price, perks, badge, min(max(xp_bonus, 0), MAX_ITEM_BONUS),
             min(max(work_bonus, 0), MAX_ITEM_BONUS), role_id or 0, item_id)
        )
        conn.commit()
    return None


def delete_shop_item(item_id: str) -> bool:
    """Remove an item from the shop. Return True if it was there."""
    with sqlite3.connect(DB_NAME, timeout=10) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM shop_items WHERE id = ?", (item_id,))
        conn.commit()
        return cursor.rowcount > 0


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


def build_shop_embed(page: int = 0, items: list = None, guild=None) -> discord.Embed:
    items = get_shop_items() if items is None else items
    total_pages = max(1, (len(items) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)
    page = min(max(0, page), total_pages - 1)
    chunk = items[page * ITEMS_PER_PAGE:(page + 1) * ITEMS_PER_PAGE]

    blocks = []
    for item in chunk:
        block = f"**{item['name']}** - {format_coins(item['price'])}"
        if item["description"]:
            block += f"\n{item['description']}"
        effects = _format_effects(item)
        if effects:
            block += f"\nEffects: {effects}"
        role = guild.get_role(item["role_id"]) if guild and item.get("role_id") else None
        if role:
            block += f"\nRole: {role.mention}"
        blocks.append(block)

    embed = discord.Embed(
        title="Shop",
        description="\n\n".join(blocks) + "\n\nUse `/shop buy` to purchase an item.",
        color=discord.Color.blurple()
    )
    embed.set_footer(text=f"Page {page + 1}/{total_pages}")
    return embed


class ShopView(discord.ui.View):
    """Katalog dengan tombol Previous/Next, hanya untuk pemanggilnya."""

    def __init__(self, author_id: int, guild=None):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.guild = guild
        self.page = 0
        # Simpan daftar item sekali, supaya urutan halaman tidak berubah saat dibuka.
        self.items = get_shop_items()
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
        return max(1, (len(self.items) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE)

    def _sync(self):
        self.page_label.label = f"Page {self.page + 1}/{self.total_pages}"
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    async def _show(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(
            embed=build_shop_embed(self.page, self.items, self.guild), view=self
        )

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
            "Run `/shop browse` yourself to browse the catalogue.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_shop(interaction: discord.Interaction):
    items = get_shop_items()
    if not items:
        return await interaction.response.send_message("The shop is empty right now.", ephemeral=True)
    view = ShopView(interaction.user.id, interaction.guild)
    await interaction.response.send_message(
        embed=build_shop_embed(0, items, interaction.guild), view=view
    )


def _resolve_item(item_id: str):
    items = get_shop_items()
    for item in items:
        if item["id"] == item_id:
            return item
    wanted = item_id.strip().lower()
    for item in items:
        if item["name"].lower() == wanted:
            return item
    return None


async def _give_item_role(interaction: discord.Interaction, item: dict) -> str:
    """Give the buyer the role that the item sells. Return a note for the reply."""
    role = interaction.guild.get_role(item["role_id"])
    if role is None:
        return "The role for this item no longer exists. Ask a moderator to fix the item."
    try:
        await interaction.user.add_roles(role, reason=f"Bought {item['name']}")
    except discord.Forbidden:
        return (
            f"I could not give you {role.mention}. My role must be above it "
            "in the server role list."
        )
    return f"You now have the role {role.mention}."


async def send_buy(interaction: discord.Interaction, item_id: str):
    item = _resolve_item(item_id)
    if item is None:
        return await interaction.response.send_message("That item is not available.")

    result = purchase_item(interaction.user.id, interaction.guild.id, item)
    if result is None:
        balance = get_balance(interaction.user.id, interaction.guild.id)
        return await interaction.response.send_message(
            f"You don't have enough {CURRENCY_EMOJI}. **{item['name']}** costs "
            f"**{format_coins(item['price'])}** and your balance is **{format_coins(balance)}**."
        )

    # Defer first, so giving the sold role never hits the 3 second interaction limit.
    await interaction.response.defer()
    quantity, balance = result
    description = (
        f"You bought **{item['name']}** for **{format_coins(item['price'])}**.\n"
        f"You now own **{quantity}**. Remaining balance: **{format_coins(balance)}**"
    )
    effects = _format_effects(item)
    if effects:
        description += f"\nActive effects: {effects}"
    if item.get("role_id"):
        description += "\n" + await _give_item_role(interaction, item)
    for achievement in check_achievements(interaction.user.id, interaction.guild.id):
        description += "\n" + format_unlock(achievement)
    embed = discord.Embed(
        title="Purchase Complete",
        description=description,
        color=discord.Color.green()
    )
    await interaction.followup.send(embed=embed)


async def send_inventory(interaction: discord.Interaction):
    rows = get_inventory(interaction.user.id, interaction.guild.id)
    if not rows:
        return await interaction.response.send_message(
            "Your inventory is empty. Visit `/shop browse` to buy something.", ephemeral=True
        )

    items_by_id = {item["id"]: item for item in get_shop_items()}
    lines = []
    for item_id, item_name, quantity in rows:
        item = items_by_id.get(item_id)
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


# ========== /shopadmin create PANEL ==========
class RoleSelect(discord.ui.RoleSelect):
    """Pick the role that buyers receive. Used by /shopadmin create and /shopadmin edit."""

    def __init__(self, panel, row: int):
        super().__init__(
            placeholder="Role to give buyers (optional)",
            min_values=0,
            max_values=1,
            row=row,
        )
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        await self.panel.set_role(interaction, self.values[0].id if self.values else 0)


class ItemDetailsModal(discord.ui.Modal, title="Item details"):
    def __init__(self, panel: "SetItemView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.name_input = discord.ui.TextInput(
            label="Item name",
            placeholder="For example: Golden Badge",
            default=panel.name or None,
            max_length=MAX_ITEM_NAME,
        )
        self.price_input = discord.ui.TextInput(
            label="Price in Bobux",
            placeholder="For example: 500",
            default=str(panel.price) if panel.price else None,
            max_length=8,
        )
        self.perks_input = discord.ui.TextInput(
            label="Perks (optional)",
            style=discord.TextStyle.paragraph,
            placeholder="What does this item give the buyer?",
            default=panel.perks or None,
            required=False,
            max_length=MAX_ITEM_PERKS,
        )
        for item in (self.name_input, self.price_input, self.perks_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.name_input.value.strip()
        if not name:
            return await interaction.response.send_message(
                "The item name cannot be empty.", ephemeral=True
            )

        price_text = self.price_input.value.strip().replace(",", "").replace("_", "")
        try:
            price = int(price_text)
        except ValueError:
            return await interaction.response.send_message(
                "The price must be a whole number, for example `500`.", ephemeral=True
            )
        if price < 1 or price > MAX_ITEM_PRICE:
            return await interaction.response.send_message(
                f"The price must be between 1 and {format_coins(MAX_ITEM_PRICE)}.",
                ephemeral=True,
            )

        self.panel.name = name
        self.panel.price = price
        self.panel.perks = self.perks_input.value.strip()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


def _parse_bonus(text: str, label: str):
    """Return (value, error). An empty field means 0."""
    value = text.strip().replace("%", "").strip()
    if not value:
        return 0, None
    try:
        number = int(value)
    except ValueError:
        return None, f"The {label} must be a whole number, for example `5`."
    if number < 0 or number > MAX_ITEM_BONUS:
        return None, f"The {label} must be between 0 and {MAX_ITEM_BONUS} percent."
    return number, None


class ItemEffectsModal(discord.ui.Modal, title="Item effects"):
    def __init__(self, panel: "SetItemView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.badge_input = discord.ui.TextInput(
            label="Badge name (optional)",
            placeholder="Shown on the rank card and in /coins balance",
            default=panel.badge or None,
            required=False,
            max_length=MAX_ITEM_BADGE,
        )
        self.xp_input = discord.ui.TextInput(
            label="XP bonus % (optional)",
            placeholder="For example: 5",
            default=str(panel.xp_bonus) if panel.xp_bonus else None,
            required=False,
            max_length=3,
        )
        self.work_input = discord.ui.TextInput(
            label="Work income bonus % (optional)",
            placeholder="For example: 10",
            default=str(panel.work_bonus) if panel.work_bonus else None,
            required=False,
            max_length=3,
        )
        for item in (self.badge_input, self.xp_input, self.work_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        xp_bonus, error = _parse_bonus(self.xp_input.value, "XP bonus")
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        work_bonus, error = _parse_bonus(self.work_input.value, "work income bonus")
        if error:
            return await interaction.response.send_message(error, ephemeral=True)

        self.panel.badge = self.badge_input.value.strip()
        self.panel.xp_bonus = xp_bonus
        self.panel.work_bonus = work_bonus
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class SetItemView(discord.ui.View):
    """Panel to create one shop item. Only the moderator who ran /shopadmin create can use it."""

    def __init__(self, author_id: int):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.name = ""
        self.price = 0
        self.perks = ""
        self.badge = ""
        self.xp_bonus = 0
        self.work_bonus = 0
        self.role_id = 0
        self.add_item(RoleSelect(self, row=2))

    def effects_list(self) -> str:
        parts = []
        if self.badge:
            parts.append(f"badge {self.badge}")
        if self.xp_bonus:
            parts.append(f"+{self.xp_bonus}% XP")
        if self.work_bonus:
            parts.append(f"+{self.work_bonus}% work income")
        return ", ".join(parts) or "*none*"

    def role_text(self) -> str:
        if not self.role_id:
            return "*none*"
        return f"<@&{self.role_id}>"

    async def set_role(self, interaction: discord.Interaction, role_id: int):
        self.role_id = role_id
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    def panel_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="Create a shop item",
            description=(
                f"**Name:** {self.name or '*not set*'}\n"
                f"**Price:** {format_coins(self.price) if self.price else '*not set*'}\n"
                f"**Perks:** {self.perks or '*none*'}\n"
                f"**Effects:** {self.effects_list()}\n"
                f"**Role sold:** {self.role_text()}\n\n"
                "Press **Write Details** and **Set Effects**, then **Create Item**."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another moderator.", ephemeral=True
        )
        return False

    @discord.ui.button(label="Write Details", style=discord.ButtonStyle.secondary, row=0)
    async def write(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ItemDetailsModal(self))

    @discord.ui.button(label="Set Effects", style=discord.ButtonStyle.secondary, row=0)
    async def set_effects(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(ItemEffectsModal(self))

    @discord.ui.button(label="Create Item", style=discord.ButtonStyle.primary, row=1)
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.name or not self.price:
            return await interaction.response.send_message(
                "Set the name and the price first with **Write Details**.", ephemeral=True
            )

        item_id = create_shop_item(
            self.name, self.price, self.perks, interaction.user.id,
            badge=self.badge, xp_bonus=self.xp_bonus, work_bonus=self.work_bonus,
            role_id=self.role_id,
        )
        if item_id is None:
            return await interaction.response.send_message(
                f"An item named **{self.name}** already exists.", ephemeral=True
            )

        await audit.log_interaction(
            interaction, "Shop item created",
            [("Item", f"**{self.name}** (`{item_id}`)"),
             ("Price", format_coins(self.price)),
             ("Effects", self.effects_list()),
             ("Role sold", self.role_text())],
            color=discord.Color.green(),
        )
        done = discord.Embed(
            title="Item created",
            description=(
                f"**{self.name}** - {format_coins(self.price)} (ID: `{item_id}`)\n"
                f"{self.perks or '*No perks*'}\n"
                f"Effects: {self.effects_list()}\n"
                f"Role sold: {self.role_text()}\n\n"
                f"Added to the shop by {interaction.user.mention}."
            ),
            color=discord.Color.green(),
        )
        await interaction.response.edit_message(embed=done, view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=1)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        done = discord.Embed(title="Item creation cancelled", color=discord.Color.red())
        await interaction.response.edit_message(embed=done, view=None)


async def send_set_item_panel(interaction: discord.Interaction):
    view = SetItemView(interaction.user.id)
    await interaction.response.send_message(embed=view.panel_embed(), view=view)


# ========== /shopadmin edit PANEL ==========
def _stored_fields(item: dict) -> dict:
    """Turn an item dict back into the values that are written to the database."""
    effects = item.get("effects") or {}
    return {
        "name": item["name"],
        "price": item["price"],
        "perks": item["description"],
        "badge": effects.get("badge", ""),
        "xp_bonus": round((effects.get("xp_multiplier", 1.0) - 1) * 100),
        "work_bonus": round((effects.get("work_multiplier", 1.0) - 1) * 100),
        "role_id": item.get("role_id", 0),
    }


def _item_options(items: list, page: int = 0, selected: str = None) -> list:
    """Options for one page of the item picker. A select needs at least one option."""
    start = page * PICKER_PAGE_SIZE
    chunk = items[start:start + PICKER_PAGE_SIZE]
    if not chunk:
        return [discord.SelectOption(label="No items", value="none")]
    return [
        discord.SelectOption(
            label=item["name"][:100],
            value=item["id"],
            description=format_coins(item["price"])[:100],
            default=item["id"] == selected,
        )
        for item in chunk
    ]


class ManageDetailsModal(discord.ui.Modal, title="Edit item details"):
    def __init__(self, panel: "ManageItemView"):
        super().__init__(timeout=600)
        self.panel = panel
        fields = _stored_fields(panel.item)
        self.name_input = discord.ui.TextInput(
            label="Item name",
            default=fields["name"],
            max_length=MAX_ITEM_NAME,
        )
        self.price_input = discord.ui.TextInput(
            label="Price in Bobux",
            default=str(fields["price"]),
            max_length=8,
        )
        self.perks_input = discord.ui.TextInput(
            label="Perks (optional)",
            style=discord.TextStyle.paragraph,
            default=fields["perks"] or None,
            required=False,
            max_length=MAX_ITEM_PERKS,
        )
        for item in (self.name_input, self.price_input, self.perks_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.name_input.value.strip()
        if not name:
            return await interaction.response.send_message(
                "The item name cannot be empty.", ephemeral=True
            )
        price_text = self.price_input.value.strip().replace(",", "").replace("_", "")
        try:
            price = int(price_text)
        except ValueError:
            return await interaction.response.send_message(
                "The price must be a whole number, for example `500`.", ephemeral=True
            )
        if price < 1 or price > MAX_ITEM_PRICE:
            return await interaction.response.send_message(
                f"The price must be between 1 and {format_coins(MAX_ITEM_PRICE)}.",
                ephemeral=True,
            )
        await self.panel.save(
            interaction, name=name, price=price, perks=self.perks_input.value.strip()
        )


class ManageEffectsModal(discord.ui.Modal, title="Edit item effects"):
    def __init__(self, panel: "ManageItemView"):
        super().__init__(timeout=600)
        self.panel = panel
        fields = _stored_fields(panel.item)
        self.badge_input = discord.ui.TextInput(
            label="Badge name (optional)",
            default=fields["badge"] or None,
            required=False,
            max_length=MAX_ITEM_BADGE,
        )
        self.xp_input = discord.ui.TextInput(
            label="XP bonus % (optional)",
            default=str(fields["xp_bonus"]) if fields["xp_bonus"] else None,
            required=False,
            max_length=3,
        )
        self.work_input = discord.ui.TextInput(
            label="Work income bonus % (optional)",
            default=str(fields["work_bonus"]) if fields["work_bonus"] else None,
            required=False,
            max_length=3,
        )
        for item in (self.badge_input, self.xp_input, self.work_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        xp_bonus, error = _parse_bonus(self.xp_input.value, "XP bonus")
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        work_bonus, error = _parse_bonus(self.work_input.value, "work income bonus")
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        await self.panel.save(
            interaction,
            badge=self.badge_input.value.strip(),
            xp_bonus=xp_bonus,
            work_bonus=work_bonus,
        )


class ManageItemView(discord.ui.View):
    """Panel to change or remove one shop item. Only the moderator who ran it can use it."""

    def __init__(self, author_id: int, items: list):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.items = items
        self.page = 0
        self.item = items[0] if items else None
        self.confirm_remove = False

        self.item_select = discord.ui.Select(
            placeholder="Choose an item to change",
            options=_item_options(items, 0, self.item["id"] if self.item else None),
            row=0,
        )
        self.item_select.callback = self.pick_item
        self.add_item(self.item_select)
        self.add_item(RoleSelect(self, row=1))

        self.previous_button = discord.ui.Button(
            label="Previous", style=discord.ButtonStyle.secondary, row=3
        )
        self.page_label = discord.ui.Button(
            label="Page", style=discord.ButtonStyle.secondary, row=3, disabled=True
        )
        self.next_button = discord.ui.Button(
            label="Next", style=discord.ButtonStyle.primary, row=3
        )
        self.previous_button.callback = self.go_previous
        self.next_button.callback = self.go_next
        for item in (self.previous_button, self.page_label, self.next_button):
            self.add_item(item)
        self._sync_pages()

    def effects_list(self) -> str:
        if not self.item:
            return "*none*"
        effects = _format_effects(self.item)
        parts = effects.split(", ") if effects else []
        return ", ".join(parts) or "*none*"

    def role_text(self) -> str:
        if not self.item or not self.item.get("role_id"):
            return "*none*"
        return f"<@&{self.item['role_id']}>"

    def panel_embed(self) -> discord.Embed:
        if not self.item:
            return discord.Embed(
                title="Manage a shop item",
                description="The shop is empty. Use `/shopadmin create` to create an item.",
                color=discord.Color.blurple(),
            )
        item = self.item
        embed = discord.Embed(
            title="Manage a shop item",
            description=(
                f"**Name:** {item['name']}\\n"
                f"**Price:** {format_coins(item['price'])}\\n"
                f"**ID:** `{item['id']}`\\n"
                f"**Perks:** {item['description'] or '*none*'}\\n"
                f"**Effects:** {self.effects_list()}\\n"
                f"**Role sold:** {self.role_text()}\\n\\n"
                "Choose an item, then use a button. The item ID never changes."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another moderator.", ephemeral=True
        )
        return False

    @property
    def total_pages(self) -> int:
        return max(1, (len(self.items) + PICKER_PAGE_SIZE - 1) // PICKER_PAGE_SIZE)

    def _sync_pages(self):
        """Refresh the select options and the page buttons for the current page."""
        self.page = min(max(0, self.page), self.total_pages - 1)
        start = self.page * PICKER_PAGE_SIZE
        end = min(start + PICKER_PAGE_SIZE, len(self.items))
        self.page_label.label = (
            f"Items {start + 1}-{end} of {len(self.items)}" if self.items else "No items"
        )
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.item_select.options = _item_options(
            self.items, self.page, self.item["id"] if self.item else None
        )
        self.item_select.disabled = not self.items

    async def _show(self, interaction: discord.Interaction):
        self._sync_pages()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def go_previous(self, interaction: discord.Interaction):
        self.page -= 1
        await self._show(interaction)

    async def go_next(self, interaction: discord.Interaction):
        self.page += 1
        await self._show(interaction)

    async def _refresh(self, interaction: discord.Interaction):
        items = get_shop_items()
        self.items = items
        if self.item:
            self.item = next((row for row in items if row["id"] == self.item["id"]), None)
        await self._show(interaction)

    async def pick_item(self, interaction: discord.Interaction):
        chosen = self.item_select.values[0] if self.item_select.values else None
        self.item = next((row for row in self.items if row["id"] == chosen), None)
        self.confirm_remove = False
        await self._refresh(interaction)

    async def save(self, interaction: discord.Interaction, **changes):
        if not self.item:
            return await interaction.response.send_message(
                "Choose an item first.", ephemeral=True
            )
        fields = _stored_fields(self.item)
        fields.update(changes)
        error = update_shop_item(self.item["id"], **fields)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        await audit.log_interaction(
            interaction, "Shop item updated",
            [("Item", f"**{fields['name']}** (`{self.item['id']}`)"),
             ("Changed", ", ".join(f"{key}={value}" for key, value in changes.items()) or "details")],
        )
        self.confirm_remove = False
        await self._refresh(interaction)

    async def set_role(self, interaction: discord.Interaction, role_id: int):
        await self.save(interaction, role_id=role_id)

    @discord.ui.button(label="Edit Details", style=discord.ButtonStyle.secondary, row=2)
    async def edit_details(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.item:
            return await interaction.response.send_message(
                "Choose an item first.", ephemeral=True
            )
        await interaction.response.send_modal(ManageDetailsModal(self))

    @discord.ui.button(label="Edit Effects", style=discord.ButtonStyle.secondary, row=2)
    async def edit_effects(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.item:
            return await interaction.response.send_message(
                "Choose an item first.", ephemeral=True
            )
        await interaction.response.send_modal(ManageEffectsModal(self))

    @discord.ui.button(label="Remove Item", style=discord.ButtonStyle.danger, row=3)
    async def remove(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.item:
            return await interaction.response.send_message(
                "Choose an item first.", ephemeral=True
            )
        if not self.confirm_remove:
            self.confirm_remove = True
            button.label = "Confirm remove"
            return await interaction.response.edit_message(
                embed=self.panel_embed(), view=self
            )

        removed_name = self.item["name"]
        removed_id = self.item["id"]
        if not delete_shop_item(removed_id):
            return await interaction.response.send_message(
                "That item is already gone.", ephemeral=True
            )
        await audit.log_interaction(
            interaction, "Shop item removed",
            [("Item", f"**{removed_name}** (`{removed_id}`)")],
            color=discord.Color.red(),
        )
        self.item = None
        self.confirm_remove = False
        button.label = "Remove Item"
        await self._refresh(interaction)


async def send_manage_item_panel(interaction: discord.Interaction):
    items = get_shop_items()
    if not items:
        return await interaction.response.send_message(
            "The shop is empty. Use `/shopadmin create` to create an item.", ephemeral=True
        )
    view = ManageItemView(interaction.user.id, items)
    await interaction.response.send_message(embed=view.panel_embed(), view=view)
