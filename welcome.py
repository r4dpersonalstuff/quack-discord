"""Welcome and goodbye messages.

A server moderator sets one channel and one message for each event with `/manage welcome`
(members who join) and `/manage goodbye` (members who leave). The messages can use:
    {user}          the member as a mention
    {name}          the member's display name
    {server}        the server name
    {member_count}  how many members the server has now
Attributes also work, for example {user.mention} or {user.name}.
"""

import io
import os
import sqlite3
import time

import discord
from PIL import Image, ImageDraw, ImageFont, ImageOps

import audit
from emojis import GREETINGS_EMOJI
from market import DB_NAME

# Keep the member ping available, but never let a template ping roles or @everyone.
MESSAGE_ALLOWED_MENTIONS = discord.AllowedMentions(
    users=True, roles=False, everyone=False, replied_user=False
)
MAX_MESSAGE_LENGTH = 1500
WELCOME_IMAGE_SIZE = (1460, 620)
WELCOME_BG_NAMES = ("WelcomeBanner.png", "WelcomeBanner.jpg", "WelcomeBanner.jpeg", "WelcomeBanner.webp")
DEFAULT_MESSAGE = (
    f"{GREETINGS_EMOJI} Welcome to **{{server}}**, {{user}}!\n"
    "You are member number **{member_count}**. Say hi and read the rules to get started."
)
DEFAULT_GOODBYE = (
    "**{name}** left **{server}**.\n"
    "We are now **{member_count}** members. Take care!"
)

# Both features work the same way, so they share the code below and only
# differ in their table, default message and panel words.
KINDS = {
    "welcome": {
        "table": "welcome_settings",
        "default": DEFAULT_MESSAGE,
        "title": "👋 Welcome messages",
        "modal": "Welcome message",
        "placeholder": "Welcome to {server}, {user}! You are member {member_count}.",
        "channel": "Channel for the welcome message",
        "who": "new member",
        "empty": "The welcome message cannot be empty.",
        "log": "Welcome",
    },
    "goodbye": {
        "table": "goodbye_settings",
        "default": DEFAULT_GOODBYE,
        "title": "👋 Goodbye messages",
        "modal": "Goodbye message",
        "placeholder": "**{name}** left **{server}**. We are now {member_count} members.",
        "channel": "Channel for the goodbye message",
        "who": "member who left",
        "empty": "The goodbye message cannot be empty.",
        "log": "Goodbye",
    },
}


# ========== DATABASE ==========
def migrate_welcome_db(cursor):
    for kind in KINDS.values():
        cursor.execute(f'''CREATE TABLE IF NOT EXISTS {kind["table"]} (
            guild_id INTEGER PRIMARY KEY,
            channel_id INTEGER,
            message TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER
        )''')


def get_settings(kind: str, guild_id: int):
    """Return {'channel_id', 'message', 'enabled'} for one feature."""
    spec = KINDS[kind]
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.cursor().execute(
            f"SELECT channel_id, message, enabled FROM {spec['table']} WHERE guild_id = ?",
            (guild_id,)
        ).fetchone()
    if row is None:
        return {"channel_id": None, "message": spec["default"], "enabled": False}
    channel_id, message, enabled = row
    return {"channel_id": channel_id, "message": message or spec["default"],
            "enabled": bool(enabled)}


def save_settings(kind: str, guild_id: int, channel_id, message: str, enabled: bool):
    table = KINDS[kind]["table"]
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            f"INSERT INTO {table} (guild_id, channel_id, message, enabled, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id, "
            "message = excluded.message, enabled = excluded.enabled, updated_at = excluded.updated_at",
            (guild_id, channel_id, message, 1 if enabled else 0, int(time.time()))
        )
        conn.commit()


def get_welcome_settings(guild_id: int):
    return get_settings("welcome", guild_id)


def save_welcome_settings(guild_id: int, channel_id, message: str, enabled: bool):
    save_settings("welcome", guild_id, channel_id, message, enabled)


# ========== MESSAGE ==========
def render_message(template: str, member: discord.Member) -> str:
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


def render_welcome(template: str, member: discord.Member) -> str:
    return render_message(template, member)


# ========== WELCOME PICTURE ==========
def _load_font(size: int):
    for name in ("Poppins-Bold.ttf", "Poppins-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _welcome_background():
    """Open welcome_bg.* from the project folder, or draw a simple banner."""
    width, height = WELCOME_IMAGE_SIZE
    for name in WELCOME_BG_NAMES:
        if os.path.exists(name):
            try:
                with Image.open(name) as img:
                    return ImageOps.fit(img.convert("RGBA"), (width, height), Image.LANCZOS)
            except OSError:
                continue

    # Fallback: blue gradient with the word WELCOME.
    bg = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(bg)
    left, right = (18, 110, 235), (85, 185, 255)
    for x in range(width):
        t = x / max(width - 1, 1)
        color = tuple(int(left[i] + (right[i] - left[i]) * t) for i in range(3))
        draw.line([(x, 0), (x, height)], fill=color + (255,))

    size = 240
    while size > 40:
        font = _load_font(size)
        if draw.textlength("WELCOME", font=font) <= width - 80:
            break
        size -= 4
    draw.text((width / 2, 170), "WELCOME", font=font, fill=(255, 255, 255, 255), anchor="mm")
    return bg


async def _welcome_avatar(member: discord.Member, size: int):
    avatar = None
    try:
        data = await member.display_avatar.with_size(256).with_format("png").read()
        avatar = Image.open(io.BytesIO(data)).convert("RGBA")
    except Exception:
        avatar = None
    if avatar is None:
        avatar = Image.new("RGBA", (size, size), (60, 63, 75, 255))
        initial = (member.display_name or "?")[:1].upper()
        draw = ImageDraw.Draw(avatar)
        draw.text((size / 2, size / 2), initial, font=_load_font(size // 2),
                  fill=(220, 224, 232, 255), anchor="mm")
    return avatar.resize((size, size), Image.LANCZOS)


def _fit_text(draw, text: str, max_width: int, max_size: int):
    size = max_size
    while size > 14:
        font = _load_font(size)
        if draw.textlength(text, font=font) <= max_width:
            break
        size -= 2
    return font, text


async def generate_welcome_image(member: discord.Member):
    """Draw the member avatar and name at the bottom center of the banner."""
    width, height = WELCOME_IMAGE_SIZE
    bg = _welcome_background()
    draw = ImageDraw.Draw(bg)

    avatar_size = 170
    center_x = width // 2
    avatar_top = height - 250

    avatar = await _welcome_avatar(member, avatar_size)
    mask = Image.new("L", (avatar_size * 4, avatar_size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, avatar_size * 4, avatar_size * 4), fill=255)
    mask = mask.resize((avatar_size, avatar_size), Image.LANCZOS)
    avatar_left = center_x - avatar_size // 2
    bg.paste(avatar, (avatar_left, avatar_top), mask=mask)
    draw.ellipse((avatar_left - 5, avatar_top - 5, avatar_left + avatar_size + 5, avatar_top + avatar_size + 5),
                 outline=(255, 255, 255, 255), width=6)

    name = (member.display_name or "member").strip() or "member"
    font, name = _fit_text(draw, name, width - 200, 44)
    text_y = avatar_top + avatar_size + 34
    for dx, dy in ((-2, 2), (2, 2), (2, -2), (-2, -2)):
        draw.text((center_x + dx, text_y + dy), name, font=font, fill=(10, 60, 140, 255), anchor="mm")
    draw.text((center_x, text_y), name, font=font, fill=(255, 255, 255, 255), anchor="mm")

    buffer = io.BytesIO()
    bg.save(buffer, format="PNG")
    buffer.seek(0)
    return buffer


async def _send(kind: str, member: discord.Member) -> bool:
    """Post the message of one feature. Return True if it was sent."""
    guild = member.guild
    if guild is None:
        return False

    settings = get_settings(kind, guild.id)
    if not settings["enabled"] or not settings["channel_id"]:
        return False

    channel = guild.get_channel(settings["channel_id"])
    if channel is None:
        try:
            channel = await guild.fetch_channel(settings["channel_id"])
        except Exception as e:
            print(f"{KINDS[kind]['log']} channel {settings['channel_id']} is not available: {e}")
            return False

    extra = {}
    if kind == "welcome":
        try:
            buffer = await generate_welcome_image(member)
            extra["file"] = discord.File(buffer, filename="welcome.png")
        except Exception as e:
            print(f"Failed to make the welcome picture for {member.id}: {e}")

    try:
        await channel.send(
            render_message(settings["message"], member),
            allowed_mentions=MESSAGE_ALLOWED_MENTIONS,
            **extra,
        )
    except discord.HTTPException as e:
        print(f"Failed to send the {kind} message in {guild.id}: {e}")
        return False
    return True


async def send_welcome(member: discord.Member) -> bool:
    """Post the welcome message for a new member."""
    return await _send("welcome", member)


async def send_goodbye(member: discord.Member) -> bool:
    """Post the goodbye message for a member who left."""
    return await _send("goodbye", member)


# ========== PANEL ==========
class MessageModal(discord.ui.Modal):
    def __init__(self, panel: "MessagePanelView"):
        super().__init__(title=panel.spec["modal"], timeout=600)
        self.panel = panel
        self.message_input = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            placeholder=panel.spec["placeholder"],
            default=panel.message,
            max_length=MAX_MESSAGE_LENGTH,
        )
        self.add_item(self.message_input)

    async def on_submit(self, interaction: discord.Interaction):
        content = self.message_input.value.strip()
        if not content:
            return await interaction.response.send_message(
                self.panel.spec["empty"], ephemeral=True
            )
        self.panel.message = content
        self.panel.save(interaction.guild.id)
        await audit.log_interaction(
            interaction, f"{self.panel.spec['log']} message changed",
            [("Channel", f"<#{self.panel.channel_id}>" if self.panel.channel_id else "Not set"),
             ("Message", content[:500])],
        )
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class MessagePanelView(discord.ui.View):
    """Setup panel for one feature. Only the caller can use it."""

    def __init__(self, kind: str, author_id: int, guild: discord.Guild, settings: dict):
        super().__init__(timeout=600)
        self.kind = kind
        self.spec = KINDS[kind]
        self.author_id = author_id
        self.guild = guild
        self.channel_id = settings["channel_id"]
        self.message = settings["message"]
        self.enabled = settings["enabled"]

        self.channel_select = discord.ui.ChannelSelect(
            placeholder=self.spec["channel"],
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            row=0,
        )
        if self.channel_id:
            self.channel_select.default_values = [discord.Object(id=self.channel_id)]
        self.channel_select.callback = self.pick_channel
        self.add_item(self.channel_select)

    def save(self, guild_id: int):
        save_settings(self.kind, guild_id, self.channel_id, self.message, self.enabled)

    def panel_embed(self) -> discord.Embed:
        preview = self.message if len(self.message) <= 700 else self.message[:700] + "..."
        if self.channel_id:
            channel_line = f"<#{self.channel_id}>"
        else:
            channel_line = "*not chosen yet*"
        state = "On" if self.enabled else "Off"
        embed = discord.Embed(
            title=self.spec["title"],
            description=(
                f"**Channel:** {channel_line}\n"
                f"**Status:** {state}\n\n"
                f"**Message preview**\n{preview}\n\n"
                "**Variables you can use**\n"
                f"`{{user}}` mentions the {self.spec['who']}, `{{name}}` is their display name, "
                "`{server}` is the server name and `{member_count}` is the member count.\n"
                "You can also use member attributes such as `{user.mention}`.\n\n"
                "Pick a channel and write a message, then turn the feature on."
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

    async def pick_channel(self, interaction: discord.Interaction):
        self.channel_id = int(self.channel_select.values[0].id)
        self.save(interaction.guild.id)
        await audit.log_interaction(
            interaction, f"{self.spec['log']} channel changed",
            [("Channel", f"<#{self.channel_id}>")],
        )
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Edit Message", style=discord.ButtonStyle.secondary, row=1)
    async def edit_message(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MessageModal(self))

    @discord.ui.button(label="Turn On / Off", style=discord.ButtonStyle.primary, row=1)
    async def toggle(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.channel_id and not self.enabled:
            return await interaction.response.send_message(
                "Pick a channel first with the dropdown above.", ephemeral=True
            )
        self.enabled = not self.enabled
        self.save(interaction.guild.id)
        await audit.log_interaction(
            interaction, f"{self.spec['log']} messages toggled",
            [("Channel", f"<#{self.channel_id}>" if self.channel_id else "Not set"),
             ("Status", "On" if self.enabled else "Off")],
        )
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
        # Defer first, so the welcome picture and the test send never hit the
        # 3 second interaction limit.
        await interaction.response.defer(ephemeral=True)
        extra = {}
        if self.kind == "welcome":
            try:
                buffer = await generate_welcome_image(interaction.user)
                extra["file"] = discord.File(buffer, filename="welcome.png")
            except Exception as e:
                print(f"Failed to make the welcome test picture: {e}")
        try:
            await channel.send(
                render_message(self.message, interaction.user),
                allowed_mentions=MESSAGE_ALLOWED_MENTIONS,
                **extra,
            )
        except discord.Forbidden:
            return await interaction.followup.send(
                f"The bot has no permission to send messages in {channel.mention}.", ephemeral=True
            )
        except discord.HTTPException as e:
            return await interaction.followup.send(
                f"Failed to send the test message: `{e}`", ephemeral=True
            )
        await interaction.followup.send(
            f"Test message sent to {channel.mention}.", ephemeral=True
        )


async def _send_panel(kind: str, interaction: discord.Interaction):
    settings = get_settings(kind, interaction.guild.id)
    view = MessagePanelView(kind, interaction.user.id, interaction.guild, settings)
    await interaction.response.send_message(embed=view.panel_embed(), view=view)


async def send_welcome_panel(interaction: discord.Interaction):
    await _send_panel("welcome", interaction)


async def send_goodbye_panel(interaction: discord.Interaction):
    await _send_panel("goodbye", interaction)


# Old names, kept for any code that still calls them.
WelcomeMessageModal = MessageModal
WelcomePanelView = MessagePanelView
