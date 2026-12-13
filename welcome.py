"""Welcome messages for new members.

A server admin sets one channel and one message with `/welcome`. When a member
joins, the bot posts that message in the channel. The message can use variables:
    {user}          the new member as a mention
    {name}          the new member's display name
    {server}        the server name
    {member_count}  how many members the server has now
Attributes also work, for example {user.mention} or {user.name}.
"""

import sqlite3
import time

import discord

from market import DB_NAME

MAX_MESSAGE_LENGTH = 1500
DEFAULT_MESSAGE = (
    "Welcome to **{server}**, {user}!\n"
    "You are member number **{member_count}**. Say hi and read the rules to get started."
)

WELCOME_CHANNEL = "welcome_channel"
WELCOME_MESSAGE = "welcome_message"
WELCOME_ENABLED = "welcome_enabled"


# ========== DATABASE ==========
def migrate_welcome_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS welcome_settings (
        guild_id INTEGER PRIMARY KEY,
        channel_id INTEGER,
        message TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER
    )''')


def get_welcome_settings(guild_id: int):
    """Return {'channel_id', 'message', 'enabled'} for this server."""
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.cursor().execute(
            "SELECT channel_id, message, enabled FROM welcome_settings WHERE guild_id = ?",
            (guild_id,)
        ).fetchone()
    if row is None:
        return {"channel_id": None, "message": DEFAULT_MESSAGE, "enabled": False}
    channel_id, message, enabled = row
    return {"channel_id": channel_id, "message": message or DEFAULT_MESSAGE, "enabled": bool(enabled)}


def save_welcome_settings(guild_id: int, channel_id, message: str, enabled: bool):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO welcome_settings (guild_id, channel_id, message, enabled, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id, "
            "message = excluded.message, enabled = excluded.enabled, updated_at = excluded.updated_at",
            (guild_id, channel_id, message, 1 if enabled else 0, int(time.time()))
        )
        conn.commit()


# ========== MESSAGE ==========
def render_welcome(template: str, member: discord.Member) -> str:
    """Fill the variables in the template. Unknown variables stay as they are."""

    class _Safe(dict):
        def __missing__(self, key):
            return "{" + key + "}"

    values = _Safe(
        user=member,
        name=member.display_name,
        server=member.guild.name,
        member_count=member.guild.member_count or 0,
    )
    try:
        text = template.format_map(values)
    except (ValueError, AttributeError, IndexError):
        # Broken braces or a bad attribute: send the template unchanged.
        return template
    return text[:2000]


async def send_welcome(member: discord.Member) -> bool:
    """Post the welcome message for a new member. Return True if it was sent."""
    guild = member.guild
    if guild is None:
        return False

    settings = get_welcome_settings(guild.id)
    if not settings["enabled"] or not settings["channel_id"]:
        return False

    channel = guild.get_channel(settings["channel_id"])
    if channel is None:
        try:
            channel = await guild.fetch_channel(settings["channel_id"])
        except Exception as e:
            print(f"Welcome channel {settings['channel_id']} is not available: {e}")
            return False

    try:
        await channel.send(render_welcome(settings["message"], member))
    except discord.HTTPException as e:
        print(f"Failed to send the welcome message in {guild.id}: {e}")
        return False
    return True


# ========== PANEL ==========
class WelcomeMessageModal(discord.ui.Modal, title="Welcome message"):
    def __init__(self, panel: "WelcomePanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.message_input = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            placeholder="Welcome to {server}, {user}! You are member {member_count}.",
            default=panel.message,
            max_length=MAX_MESSAGE_LENGTH,
        )
        self.add_item(self.message_input)

    async def on_submit(self, interaction: discord.Interaction):
        content = self.message_input.value.strip()
        if not content:
            return await interaction.response.send_message(
                "The welcome message cannot be empty.", ephemeral=True
            )
        self.panel.message = content
        self.panel.save(interaction.guild.id)
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class WelcomePanelView(discord.ui.View):
    """Setup panel for the welcome message. Only the caller can use it."""

    def __init__(self, author_id: int, guild: discord.Guild, settings: dict):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.guild = guild
        self.channel_id = settings["channel_id"]
        self.message = settings["message"]
        self.enabled = settings["enabled"]

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Channel for the welcome message",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            row=0,
        )
        if self.channel_id:
            self.channel_select.default_values = [discord.Object(id=self.channel_id)]
        self.channel_select.callback = self.pick_channel
        self.add_item(self.channel_select)

    def save(self, guild_id: int):
        save_welcome_settings(guild_id, self.channel_id, self.message, self.enabled)

    def panel_embed(self) -> discord.Embed:
        preview = self.message if len(self.message) <= 700 else self.message[:700] + "..."
        if self.channel_id:
            channel_line = f"<#{self.channel_id}>"
        else:
            channel_line = "*not chosen yet*"
        state = "On" if self.enabled else "Off"
        embed = discord.Embed(
            title="👋 Welcome messages",
            description=(
                f"**Channel:** {channel_line}\n"
                f"**Status:** {state}\n\n"
                f"**Message preview**\n{preview}\n\n"
                "**Variables you can use**\n"
                "`{user}` mentions the new member, `{name}` is their display name, "
                "`{server}` is the server name and `{member_count}` is the new member count.\n"
                "You can also use member attributes such as `{user.mention}`.\n\n"
                "Pick a channel and write a message, then turn the feature on."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only this admin can use this panel.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another admin.", ephemeral=True
        )
        return False

    async def pick_channel(self, interaction: discord.Interaction):
        self.channel_id = int(self.channel_select.values[0].id)
        self.save(interaction.guild.id)
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Edit Message", style=discord.ButtonStyle.secondary, row=1)
    async def edit_message(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WelcomeMessageModal(self))

    @discord.ui.button(label="Turn On / Off", style=discord.ButtonStyle.primary, row=1)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.channel_id and not self.enabled:
            return await interaction.response.send_message(
                "Pick a channel first with the dropdown above.", ephemeral=True
            )
        self.enabled = not self.enabled
        self.save(interaction.guild.id)
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Send Test", style=discord.ButtonStyle.success, row=1)
    async def send_test(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.channel_id:
            return await interaction.response.send_message(
                "Pick a channel first with the dropdown above.", ephemeral=True
            )
        channel = interaction.guild.get_channel(self.channel_id)
        if channel is None:
            return await interaction.response.send_message(
                "That channel no longer exists.", ephemeral=True
            )
        try:
            await channel.send(render_welcome(self.message, interaction.user))
        except discord.Forbidden:
            return await interaction.response.send_message(
                f"The bot has no permission to send messages in {channel.mention}.", ephemeral=True
            )
        except discord.HTTPException as e:
            return await interaction.response.send_message(
                f"Failed to send the test message: `{e}`", ephemeral=True
            )
        await interaction.response.send_message(
            f"Test welcome message sent to {channel.mention}.", ephemeral=True
        )


async def send_welcome_panel(interaction: discord.Interaction):
    settings = get_welcome_settings(interaction.guild.id)
    view = WelcomePanelView(interaction.user.id, interaction.guild, settings)
    await interaction.response.send_message(embed=view.panel_embed(), view=view)
