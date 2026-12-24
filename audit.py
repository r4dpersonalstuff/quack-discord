"""Shared moderator audit log helpers.

Every moderator action sends one embed to the server's mod-log channel when
that channel is set in /settings. Audit logging never blocks the action.
"""
import asyncio
import sqlite3

import discord

MOD_LOG_CHANNEL_KEY = "MOD_LOG_CHANNEL_ID"


def _mod_log_channel_id(guild_id: int) -> int:
    """Read the mod-log channel setting without a circular module import."""
    from market import DB_NAME

    try:
        with sqlite3.connect(DB_NAME) as conn:
            row = conn.execute(
                "SELECT value FROM economy_settings WHERE guild_id = ? AND key = ?",
                (guild_id, MOD_LOG_CHANNEL_KEY),
            ).fetchone()
    except sqlite3.Error:
        return 0
    try:
        return int(row[0]) if row else 0
    except (TypeError, ValueError):
        return 0


def actor_text(actor) -> str:
    if actor is None:
        return "Unknown"
    if hasattr(actor, "mention"):
        return f"{actor.mention} (`{actor.id}`)"
    return str(actor)


async def resolve_log_channel(bot, guild, channel_id=None):
    if guild is None:
        return None
    channel_id = channel_id or _mod_log_channel_id(guild.id)
    if not channel_id:
        return None
    channel = guild.get_channel(channel_id)
    if channel is None and bot is not None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            channel = None
    return channel


# Backwards-compatible private alias.
_resolve_log_channel = resolve_log_channel


async def send_mod_log(bot, guild, embed: discord.Embed, file=None, files=None, channel_id=None):
    """Send an audit embed (and optional files) to the mod-log channel."""
    channel = await resolve_log_channel(bot, guild, channel_id)
    if channel is None:
        return False
    try:
        kwargs = {"embed": embed}
        if files:
            kwargs["files"] = files
        elif file is not None:
            kwargs["file"] = file
        await channel.send(**kwargs)
        return True
    except Exception as e:
        print(f"Failed to send to the mod-log channel in {getattr(guild, 'id', '?')}: {e}")
        return False


async def log_audit(bot, guild, actor, title, fields, color=discord.Color.orange(),
                    file=None, channel_id=None):
    """Build and send one audit entry. `fields` is a list of (name, value)."""
    audit = discord.Embed(
        title=title,
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    audit.add_field(name="Moderator", value=actor_text(actor), inline=False)
    for name, value in fields:
        if value is None or value == "":
            continue
        audit.add_field(name=str(name), value=str(value)[:1024], inline=False)
    return await send_mod_log(bot, guild, audit, file=file, channel_id=channel_id)


_background_tasks = set()


async def _run_in_background(coro):
    try:
        await coro
    except Exception as e:
        print(f"Audit log failed: {e}")


async def log_interaction(interaction: discord.Interaction, title, fields,
                          color=discord.Color.orange(), file=None, channel_id=None):
    coro = log_audit(
        interaction.client, interaction.guild, interaction.user,
        title, fields, color=color, file=file, channel_id=channel_id,
    )
    response = getattr(interaction, "response", None)
    if response is not None and not response.is_done():
        # The interaction is not answered yet. Send the audit entry in the
        # background so a slow mod-log channel cannot expire the 3 second
        # interaction window and leave Discord with no reply.
        try:
            task = asyncio.create_task(_run_in_background(coro))
        except RuntimeError:
            return await coro
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)
        return True
    return await coro


async def log_setting_change(bot, guild, actor, title, changes):
    return await log_audit(bot, guild, actor, title, changes)
