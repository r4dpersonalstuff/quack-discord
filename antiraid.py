"""Automatic raid handling.

When 5 accounts younger than 7 days join one server within 30 seconds,
Auto-Raid locks all channels, raises the server verification level, bans
the new accounts, times out the older accounts that joined with them, and
announces the result. Lockdown ends automatically after 10 minutes, also
after a bot restart: the lockdown state is kept in the database.
"""
import asyncio
import copy
import json
import sqlite3
import time
from collections import deque
from datetime import datetime, timedelta, timezone

import discord

import audit
from economy import get_guild_setting
from market import DB_NAME

ANTI_RAID_CHANNEL_KEY = "ANTI_RAID_CHANNEL_ID"
JOIN_LIMIT = 5
JOIN_WINDOW_SECONDS = 30
NEW_ACCOUNT_DAYS = 7
LOCKDOWN_SECONDS = 10 * 60
TIMEOUT_MINUTES = 60

_LOCKDOWN_TABLE = """CREATE TABLE IF NOT EXISTS antiraid_lockdowns (
    guild_id INTEGER PRIMARY KEY,
    started REAL NOT NULL,
    banned INTEGER NOT NULL DEFAULT 0,
    timed_out INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    overwrites TEXT NOT NULL,
    channels INTEGER NOT NULL DEFAULT 0,
    verification INTEGER NOT NULL,
    verification_raised INTEGER NOT NULL DEFAULT 0,
    announcement_channel_id INTEGER,
    announcement_message_id INTEGER
)"""

# guild_id -> deque[(monotonic time, member)]
_recent_joins: dict[int, deque] = {}
# guild_id -> lock state (mirrored in antiraid_lockdowns)
_lockdowns: dict[int, dict] = {}


def is_new_account(member, now=None) -> bool:
    created = getattr(member, "created_at", None)
    if created is None:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return now - created < timedelta(days=NEW_ACCOUNT_DAYS)


def record_join(guild_id: int, member, now_mono: float, now_utc: datetime):
    """Record one join. Return all joins in the window when a raid starts."""
    joins = _recent_joins.setdefault(guild_id, deque())
    joins.append((now_mono, member))
    while joins and now_mono - joins[0][0] > JOIN_WINDOW_SECONDS:
        joins.popleft()
    new_accounts = [m for _, m in joins if is_new_account(m, now_utc)]
    if len(new_accounts) >= JOIN_LIMIT:
        recent = [m for _, m in joins]
        joins.clear()
        return recent
    return None


def reset_state():
    _recent_joins.clear()
    _lockdowns.clear()


# ========== DATABASE ==========
def _connect():
    conn = sqlite3.connect(DB_NAME, timeout=10)
    conn.execute(_LOCKDOWN_TABLE)
    return conn


def _serialize_overwrites(overwrites: dict) -> str:
    data = {}
    for channel_id, overwrite in overwrites.items():
        allow, deny = overwrite.pair()
        data[str(channel_id)] = [allow.value, deny.value]
    return json.dumps(data)


def _deserialize_overwrites(text: str) -> dict:
    data = {}
    for channel_id, (allow, deny) in json.loads(text or "{}").items():
        data[int(channel_id)] = discord.PermissionOverwrite.from_pair(
            discord.Permissions(allow), discord.Permissions(deny)
        )
    return data


def _save_lockdown(state: dict):
    with _connect() as conn:
        conn.execute(
            """INSERT INTO antiraid_lockdowns (
                guild_id, started, banned, timed_out, failed, overwrites,
                channels, verification, verification_raised,
                announcement_channel_id, announcement_message_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                started = excluded.started,
                banned = excluded.banned,
                timed_out = excluded.timed_out,
                failed = excluded.failed,
                overwrites = excluded.overwrites,
                channels = excluded.channels,
                verification = excluded.verification,
                verification_raised = excluded.verification_raised,
                announcement_channel_id = excluded.announcement_channel_id,
                announcement_message_id = excluded.announcement_message_id""",
            (
                state["guild_id"],
                state["started"],
                state["banned"],
                state["timed_out"],
                state["failed"],
                _serialize_overwrites(state["overwrites"]),
                state["channels"],
                int(state["verification"]),
                1 if state["verification_raised"] else 0,
                state.get("announcement_channel_id"),
                state.get("announcement_message_id"),
            ),
        )
        conn.commit()


def _delete_lockdown(guild_id: int):
    with _connect() as conn:
        conn.execute("DELETE FROM antiraid_lockdowns WHERE guild_id = ?", (guild_id,))
        conn.commit()


def _load_lockdowns() -> dict[int, dict]:
    with _connect() as conn:
        rows = conn.execute(
            """SELECT guild_id, started, banned, timed_out, failed, overwrites,
                channels, verification, verification_raised,
                announcement_channel_id, announcement_message_id
            FROM antiraid_lockdowns"""
        ).fetchall()
    result = {}
    for row in rows:
        (guild_id, started, banned, timed_out, failed, overwrites, channels,
         verification, verification_raised, channel_id, message_id) = row
        result[guild_id] = {
            "guild_id": guild_id,
            "started": started,
            "banned": banned,
            "timed_out": timed_out,
            "failed": failed,
            "overwrites": _deserialize_overwrites(overwrites),
            "channels": channels,
            "verification": discord.VerificationLevel(verification),
            "verification_raised": bool(verification_raised),
            "announcement_channel_id": channel_id,
            "announcement_message_id": message_id,
        }
    return result


# ========== ACTIONS ==========
async def _action_joiner(guild, member) -> str:
    try:
        if is_new_account(member):
            await guild.ban(member, reason="Anti-Raid: new account during raid")
            return "banned"
        await member.timeout(
            timedelta(minutes=TIMEOUT_MINUTES),
            reason="Anti-Raid: joined during raid",
        )
        return "timed_out"
    except Exception as e:
        print(f"Anti-Raid action failed for {member.id} in {guild.id}: {e}")
        return "failed"


async def _lock_channels(guild, state: dict) -> int:
    count = 0
    for channel in guild.channels:
        if not isinstance(channel, (
            discord.TextChannel, discord.NewsChannel,
            discord.VoiceChannel, discord.StageChannel,
        )):
            continue
        prev = channel.overwrites_for(guild.default_role)
        state["overwrites"][channel.id] = prev
        locked = copy.copy(prev)
        if isinstance(channel, (discord.TextChannel, discord.NewsChannel)):
            locked.send_messages = False
            locked.send_messages_in_threads = False
        else:
            locked.connect = False
        try:
            await channel.set_permissions(guild.default_role, overwrite=locked)
            count += 1
        except Exception as e:
            print(f"Anti-Raid lock failed for channel {channel.id} in {guild.id}: {e}")
    return count


async def _unlock_guild(guild, state: dict):
    for channel in guild.channels:
        prev = state["overwrites"].get(channel.id)
        if prev is None:
            continue
        try:
            await channel.set_permissions(guild.default_role, overwrite=prev)
        except Exception as e:
            print(f"Anti-Raid unlock failed for channel {channel.id} in {guild.id}: {e}")
    if state["verification_raised"]:
        try:
            await guild.edit(verification_level=state["verification"], reason="Anti-Raid: lockdown ended")
        except Exception as e:
            print(f"Anti-Raid verification restore failed in {guild.id}: {e}")


def _build_embed(state: dict) -> discord.Embed:
    unlock_ts = int(state["started"] + LOCKDOWN_SECONDS)
    lockdown_text = f"{state['channels']} channel(s) locked"
    if state["verification_raised"]:
        lockdown_text += ", verification level set to Highest"
    else:
        lockdown_text += ", verification level could not be raised"
    embed = discord.Embed(
        title="🚨 Anti-Raid handled",
        description=(
            f"{JOIN_LIMIT} new accounts joined in {JOIN_WINDOW_SECONDS} seconds. "
            "The bot locked the server and handled the new accounts."
        ),
        color=discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Banned", value=f"{state['banned']} account(s) younger than {NEW_ACCOUNT_DAYS} days", inline=False)
    embed.add_field(name="Timed out", value=f"{state['timed_out']} account(s) for {TIMEOUT_MINUTES} minutes", inline=False)
    if state["failed"]:
        embed.add_field(name="Failed", value=f"{state['failed']} account(s)", inline=False)
    embed.add_field(name="Lockdown", value=lockdown_text, inline=False)
    embed.add_field(name="Unlock", value=f"<t:{unlock_ts}:R> (automatic)", inline=False)
    return embed


async def _announce(bot, guild, state: dict):
    unlock_ts = int(state["started"] + LOCKDOWN_SECONDS)
    lockdown_text = f"{state['channels']} channel(s) locked"
    if state["verification_raised"]:
        lockdown_text += ", verification level set to Highest"
    else:
        lockdown_text += ", verification level could not be raised"

    channel_id = get_guild_setting(guild.id, ANTI_RAID_CHANNEL_KEY)
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel is not None:
        try:
            message = await channel.send(embed=_build_embed(state))
            state["announcement_channel_id"] = channel.id
            state["announcement_message_id"] = message.id
        except Exception as e:
            print(f"Anti-Raid announcement failed in {guild.id}: {e}")

    fields = [
        ("Trigger", f"{JOIN_LIMIT} new accounts joined in {JOIN_WINDOW_SECONDS} seconds"),
        ("Banned", str(state["banned"])),
        ("Timed out", str(state["timed_out"])),
        ("Lockdown", lockdown_text),
        ("Unlock", f"<t:{unlock_ts}:R> (automatic)"),
    ]
    await audit.log_audit(bot, guild, "Anti-Raid", "Anti-Raid: raid handled", fields, color=discord.Color.red())


async def _update_announcement(bot, state: dict):
    """Edit the announcement so counts include joins handled during lockdown."""
    channel_id = state.get("announcement_channel_id")
    message_id = state.get("announcement_message_id")
    if not channel_id or not message_id:
        return
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception:
            return
    try:
        message = await channel.fetch_message(message_id)
        await message.edit(embed=_build_embed(state))
    except Exception as e:
        print(f"Anti-Raid announcement update failed in {state['guild_id']}: {e}")


async def _end_lockdown(guild, delay=None):
    await asyncio.sleep(LOCKDOWN_SECONDS if delay is None else delay)
    state = _lockdowns.pop(guild.id, None)
    if state is None:
        return
    await _unlock_guild(guild, state)
    _delete_lockdown(guild.id)


async def _start_lockdown(bot, guild, recent):
    state = {
        "guild_id": guild.id,
        "started": time.time(),
        "banned": 0,
        "timed_out": 0,
        "failed": 0,
        "overwrites": {},
        "channels": 0,
        "verification": guild.verification_level,
        "verification_raised": False,
        "announcement_channel_id": None,
        "announcement_message_id": None,
    }
    _lockdowns[guild.id] = state
    state["channels"] = await _lock_channels(guild, state)
    try:
        await guild.edit(verification_level=discord.VerificationLevel.highest, reason="Anti-Raid")
        state["verification_raised"] = True
    except Exception as e:
        print(f"Anti-Raid verification change failed in {guild.id}: {e}")
    for member in recent:
        state[await _action_joiner(guild, member)] += 1
    _save_lockdown(state)
    await _announce(bot, guild, state)
    _save_lockdown(state)
    asyncio.create_task(_end_lockdown(guild))


async def handle_member_join(bot, member) -> bool:
    """Handle one guild join. Return True when Auto-Raid acted on the member."""
    guild = getattr(member, "guild", None)
    if guild is None:
        return False
    state = _lockdowns.get(guild.id)
    if state is not None:
        state[await _action_joiner(guild, member)] += 1
        _save_lockdown(state)
        await _update_announcement(bot, state)
        return True
    now_utc = datetime.now(timezone.utc)
    recent = record_join(guild.id, member, time.monotonic(), now_utc)
    if recent is None:
        return False
    await _start_lockdown(bot, guild, recent)
    return True


async def restore_lockdowns(bot):
    """Resume saved lockdowns after a restart so they still unlock on time."""
    for guild_id, state in _load_lockdowns().items():
        _lockdowns[guild_id] = state
        guild = bot.get_guild(guild_id)
        if guild is None:
            try:
                guild = await bot.fetch_guild(guild_id)
            except Exception as e:
                print(f"Anti-Raid restore could not get guild {guild_id}: {e}")
                continue
        if not guild.channels:
            try:
                await guild.fetch_channels()
            except Exception as e:
                print(f"Anti-Raid restore could not fetch channels in {guild_id}: {e}")
        remaining = state["started"] + LOCKDOWN_SECONDS - time.time()
        if remaining <= 0:
            _lockdowns.pop(guild_id, None)
            await _unlock_guild(guild, state)
            _delete_lockdown(guild_id)
        else:
            asyncio.create_task(_end_lockdown(guild, remaining))
