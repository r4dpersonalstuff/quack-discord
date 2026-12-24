"""Level rewards: each level can give a Discord role."""
import sqlite3
from datetime import datetime, timezone

import discord

from market import DB_NAME

REWARDS_PER_PAGE = 10
MAX_REWARD_LEVEL = 1_000


# ========== DATABASE ==========
def migrate_level_rewards_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS level_rewards (
        guild_id INTEGER NOT NULL,
        level INTEGER NOT NULL,
        role_id INTEGER NOT NULL,
        created_at TEXT,
        PRIMARY KEY (guild_id, level)
    )''')


def get_level_rewards(guild_id: int):
    """Return every (level, role_id) pair for this server, lowest level first."""
    with sqlite3.connect(DB_NAME) as conn:
        return conn.cursor().execute(
            "SELECT level, role_id FROM level_rewards WHERE guild_id = ? ORDER BY level ASC",
            (guild_id,)
        ).fetchall()


def set_level_reward(guild_id: int, level: int, role_id: int):
    now = str(int(datetime.now(timezone.utc).timestamp()))
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO level_rewards (guild_id, level, role_id, created_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id, level) DO UPDATE SET role_id = excluded.role_id",
            (guild_id, level, role_id, now)
        )
        conn.commit()


def remove_level_reward(guild_id: int, level: int) -> bool:
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.execute(
            "DELETE FROM level_rewards WHERE guild_id = ? AND level = ?", (guild_id, level)
        )
        conn.commit()
        return cursor.rowcount > 0


def rewards_reached(guild_id: int, level: int):
    """Role IDs for every reward at this level or lower."""
    with sqlite3.connect(DB_NAME) as conn:
        return [
            row[0] for row in conn.cursor().execute(
                "SELECT role_id FROM level_rewards WHERE guild_id = ? AND level <= ? "
                "ORDER BY level ASC",
                (guild_id, level)
            ).fetchall()
        ]


def get_guild_levels(guild_id: int) -> dict:
    """Member ID -> level for everyone with XP in this server."""
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.cursor().execute(
            "SELECT user_id, level FROM levels WHERE guild_id = ?", (guild_id,)
        ).fetchall()
    return {user_id: level for user_id, level in rows}


# ========== APPLY ==========
async def grant_level_rewards(member: discord.Member, level: int):
    """Give every role for this level or lower. Return the roles it added."""
    guild = member.guild
    if guild is None:
        return []
    bot_member = guild.me
    added = []
    for role_id in rewards_reached(guild.id, level):
        role = guild.get_role(role_id)
        if role is None or role in member.roles:
            continue
        if bot_member and role >= bot_member.top_role:
            continue
        try:
            await member.add_roles(role, reason=f"Reached level {level}")
        except discord.HTTPException as e:
            print(f"Failed to give role {role_id} to {member.id}: {e}")
            continue
        added.append(role)
    return added


async def apply_rewards_to_members(guild: discord.Guild):
    """Give the rewards to members who already reached a level.

    Return (members_changed, roles_given).
    """
    levels = get_guild_levels(guild.id)
    members_changed = 0
    roles_given = 0
    for member_id, level in levels.items():
        if level < 1:
            continue
        member = guild.get_member(member_id)
        if member is None:
            try:
                member = await guild.fetch_member(member_id)
            except discord.HTTPException:
                continue
        added = await grant_level_rewards(member, level)
        if added:
            members_changed += 1
            roles_given += len(added)
    return members_changed, roles_given


# ========== PANEL ==========
class LevelRewardsView(discord.ui.View):
    """Read-only list of the level rewards. Only the caller can flip the pages."""

    def __init__(self, author_id: int, guild: discord.Guild, rewards: list):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.guild = guild
        self.rewards = rewards
        self.page = 0

        self.previous_button = discord.ui.Button(
            label="Previous", style=discord.ButtonStyle.secondary
        )
        self.page_label = discord.ui.Button(
            label="Page", style=discord.ButtonStyle.secondary, disabled=True
        )
        self.next_button = discord.ui.Button(
            label="Next", style=discord.ButtonStyle.primary
        )
        self.previous_button.callback = self.go_previous
        self.next_button.callback = self.go_next
        for item in (self.previous_button, self.page_label, self.next_button):
            self.add_item(item)
        self._sync()

    @property
    def total_pages(self) -> int:
        return max(1, (len(self.rewards) + REWARDS_PER_PAGE - 1) // REWARDS_PER_PAGE)

    def _sync(self):
        self.page = min(max(0, self.page), self.total_pages - 1)
        self.page_label.label = f"Page {self.page + 1}/{self.total_pages}"
        self.previous_button.disabled = self.page == 0
        self.next_button.disabled = self.page >= self.total_pages - 1

    def build_embed(self) -> discord.Embed:
        start = self.page * REWARDS_PER_PAGE
        chunk = self.rewards[start:start + REWARDS_PER_PAGE]
        lines = []
        for level, role_id in chunk:
            role = self.guild.get_role(role_id)
            mention = role.mention if role else "*deleted role*"
            lines.append(f"**Level {level}** -> {mention}")
        embed = discord.Embed(
            title="Level rewards",
            description="\n".join(lines) if lines else
            "No level rewards yet. Add one with `/levelreward set`.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text=f"{len(self.rewards)} reward(s). Use /levelreward apply to backfill old members."
        )
        return embed

    async def _show(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def go_previous(self, interaction: discord.Interaction):
        self.page -= 1
        await self._show(interaction)

    async def go_next(self, interaction: discord.Interaction):
        self.page += 1
        await self._show(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "Run `/levelreward list` yourself to browse the list.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_level_rewards_panel(interaction: discord.Interaction):
    rewards = get_level_rewards(interaction.guild.id)
    view = LevelRewardsView(interaction.user.id, interaction.guild, rewards)
    await interaction.response.send_message(embed=view.build_embed(), view=view)
