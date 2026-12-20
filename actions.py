"""Natural-language moderator actions.

When a moderator talks to the bot, they can ask it to do tasks such as:
    RaDS, say "What do you mean" in #general
    RaDS, embed "Server update" title "News" in #announcements

Only members with Manage Messages can use these actions, plus any member
a moderator adds with /bot_actions_access.
"""
import json
import re
import sqlite3

import discord

from market import DB_NAME

_ALLOW_KEY = "bot_actions_users:{}"

_VERBS = {
    "say": "plain",
    "send": "plain",
    "post": "plain",
    "kirim": "plain",
    "kirimkan": "plain",
    "embed": "embed",
}

_QUOTE_PAIRS = {'"': '"', "\u201c": "\u201d", "\u201d": "\u201d", "'": "'", "\u2018": "\u2019", "\u2019": "\u2019"}
_CHANNEL_RE = re.compile(r"<#(\d+)>|#([A-Za-z0-9_\-]+)")
_TARGET_RE = re.compile(r"\s+(?:in|to|ke|di)\s+(?=(?:<#\d+>|#[\w-]+))", re.I)
_TITLE_RE = re.compile(r"\btitle\s+([\"\u201c'\u2018])(.+?)\1", re.I)


# ========== ACCESS LIST ==========

def _ensure_table():
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS config_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


def get_allowed_users(guild_id: int) -> list[int]:
    try:
        _ensure_table()
        with sqlite3.connect(DB_NAME) as conn:
            row = conn.execute(
                "SELECT value FROM config_settings WHERE key = ?", (_ALLOW_KEY.format(guild_id),)
            ).fetchone()
        if not row:
            return []
        data = json.loads(row[0])
        return [int(uid) for uid in data] if isinstance(data, list) else []
    except Exception:
        return []


def _save_allowed_users(guild_id: int, user_ids: list[int]):
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO config_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_ALLOW_KEY.format(guild_id), json.dumps(sorted(set(user_ids)))),
        )
        conn.commit()


def allow_user(guild_id: int, user_id: int) -> bool:
    ids = get_allowed_users(guild_id)
    if user_id in ids:
        return False
    ids.append(user_id)
    _save_allowed_users(guild_id, ids)
    return True


def revoke_user(guild_id: int, user_id: int) -> bool:
    ids = get_allowed_users(guild_id)
    if user_id not in ids:
        return False
    ids.remove(user_id)
    _save_allowed_users(guild_id, ids)
    return True


def can_use_actions(member: discord.abc.User) -> bool:
    """Manage Messages is enough. Extra members can be added by a moderator."""
    if not isinstance(member, discord.Member):
        return False
    perms = member.guild_permissions
    if perms.administrator or perms.manage_messages:
        return True
    return member.id in get_allowed_users(member.guild.id)


# ========== PARSING ==========

def _read_quoted(text: str):
    """Return (content, rest) when text starts with a quoted string."""
    if not text or text[0] not in _QUOTE_PAIRS:
        return None
    close = _QUOTE_PAIRS[text[0]]
    end = text.find(close, 1)
    if end == -1:
        return None
    return text[1:end], text[end + 1:].strip()


# ========== EVENT REFERENCE ==========
_EVENT_REF_KEY = "event_announcement_reference:{}"


def get_event_reference(guild_id: int) -> str:
    if not guild_id:
        return ""
    try:
        _ensure_table()
        with sqlite3.connect(DB_NAME) as conn:
            row = conn.execute(
                "SELECT value FROM config_settings WHERE key = ?",
                (_EVENT_REF_KEY.format(guild_id),),
            ).fetchone()
        return row[0] if row else ""
    except Exception:
        return ""


def set_event_reference(guild_id: int, text: str) -> bool:
    if not guild_id:
        return False
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO config_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_EVENT_REF_KEY.format(guild_id), text),
        )
        conn.commit()
    return True


def clear_event_reference(guild_id: int) -> bool:
    if not guild_id:
        return False
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "DELETE FROM config_settings WHERE key = ?",
            (_EVENT_REF_KEY.format(guild_id),),
        )
        conn.commit()
    return True


def parse_host(text: str):
    """Detect a request to host an event. Return a dict or None."""
    m = re.search(r"\bhost(?:ing)?\b\s*(.+)", text, re.I | re.S)
    if not m:
        return None
    rest = m.group(1).strip()
    if not rest:
        return None
    # Require either a channel reference or an explicit "here".
    refs = _CHANNEL_RE.findall(rest)
    low = rest.lower()
    if not refs and not re.search(r"\b(here|this channel|channel ini)\b", low):
        return None
    return {"instruction": rest, "refs": refs}


def parse_action(text: str):
    """Parse a natural-language task. Return a dict, or None if it is not a task."""
    m = re.match(r"^\s*([A-Za-z]+)\b\s*(.*)$", text, re.S)
    if not m:
        return None
    verb = m.group(1).lower()
    if verb not in _VERBS:
        return None
    rest = m.group(2).strip()
    if not rest:
        return None
    kind = _VERBS[verb]

    quoted = _read_quoted(rest)
    if quoted:
        content, tail = quoted
        has_explicit_target = False
    else:
        target = _TARGET_RE.search(rest)
        if not target:
            return None
        content = rest[:target.start()].strip()
        tail = rest[target.end():].strip()
        has_explicit_target = True

    content = content.strip()
    if not content:
        return None

    title = None
    if kind == "embed":
        tm = _TITLE_RE.search(tail)
        if tm:
            title = tm.group(2).strip() or None
            tail = (tail[:tm.start()] + " " + tail[tm.end():]).strip()

    refs = _CHANNEL_RE.findall(tail)
    if has_explicit_target and not refs:
        return None

    return {
        "kind": kind,
        "content": content,
        "title": title,
        "channels": refs,  # list of (id or "", name or "")
    }


def _split_text(text: str, limit: int = 2000) -> list[str]:
    chunks = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit + 1)
        if cut < limit // 2:
            cut = rest.rfind(" ", 0, limit + 1)
        if cut < limit // 2:
            cut = limit
        chunk = rest[:cut].strip()
        if chunk:
            chunks.append(chunk)
        rest = rest[cut:].lstrip()
    if rest.strip():
        chunks.append(rest.strip())
    return chunks


async def _resolve_channels(message: discord.Message, refs) -> tuple[list, list[str]]:
    channels = []
    missing = []
    if not refs:
        return [message.channel], missing
    for cid, name in refs:
        channel = None
        if cid:
            channel = message.guild.get_channel_or_thread(int(cid))
            if channel is None:
                try:
                    channel = await message.guild.fetch_channel(int(cid))
                except Exception:
                    channel = None
        else:
            candidates = list(message.guild.channels) + list(getattr(message.guild, "threads", []) or [])
            for ch in candidates:
                if isinstance(ch, (discord.TextChannel, discord.Thread)) and ch.name.lower() == name.lower():
                    channel = ch
                    break
        if channel is None or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            missing.append(f"#{name}" if name else f"<#{cid}>")
            continue
        if channel not in channels:
            channels.append(channel)
    return channels, missing


async def try_handle_action(message: discord.Message, text: str) -> bool:
    """Run a natural-language moderator task. Return True if the message was handled."""
    # Host an event announcement.
    if re.search(r"\bhost(?:ing)?\b", text, re.I) and can_use_actions(message.author):
        parsed_host = parse_host(text)
        if parsed_host is not None:
            return await _handle_host(message, parsed_host)

    action = parse_action(text)
    if action is None:
        return False

    if not can_use_actions(message.author):
        await message.reply(
            "Only moderators with the Manage Messages permission can ask me to do that.",
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return True

    channels, missing = await _resolve_channels(message, action["channels"])
    if not channels:
        await message.reply(
            "I could not find that channel: " + ", ".join(missing),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        return True

    sent = []
    failed = []
    for channel in channels:
        try:
            if action["kind"] == "embed":
                embed = discord.Embed(
                    title=action["title"],
                    description=action["content"],
                    color=0x5865F2,
                    timestamp=discord.utils.utcnow(),
                )
                embed.set_footer(text=f"Posted by {message.author.display_name}")
                await channel.send(embed=embed)
            else:
                for part in _split_text(action["content"]):
                    await channel.send(part, allowed_mentions=discord.AllowedMentions.none())
            sent.append(channel.mention)
        except discord.Forbidden:
            failed.append(f"{channel.mention} (no permission)")
        except discord.HTTPException as e:
            failed.append(f"{channel.mention} (`{e}`)")

    notes = []
    if sent:
        kind = "embed" if action["kind"] == "embed" else "message"
        notes.append(f"Sent the {kind} to {', '.join(sent)}.")
    if failed:
        notes.append("Failed in: " + "; ".join(failed))
    if missing:
        notes.append("Channel not found: " + ", ".join(missing))
    await message.reply(
        "\n".join(notes) or "Nothing was sent.",
        allowed_mentions=discord.AllowedMentions.none(),
    )
    return True


async def _handle_host(message: discord.Message, parsed: dict) -> bool:
    """Post an event announcement (optionally AI-formatted) to one or more channels."""
    channels, missing = await _resolve_channels(message, parsed["refs"])
    if not channels:
        channels = [message.channel]

    instruction = parsed["instruction"]
    guild_id = getattr(message.guild, "id", None)
    reference = get_event_reference(guild_id)

    announcement = None
    used_ai = False
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = (
                "You format Discord event announcements. Output only the announcement "
                "text in Discord markdown. Be clear and engaging."
            )
            user_prompt = "Moderator instructions: " + instruction
            if reference:
                user_prompt += "\n\nReference format to follow:\n" + reference
            user_prompt += (
                "\n\nWrite the announcement now. Include a title line, theme, goal, "
                "rules, how to participate, and a deadline if mentioned."
            )
            msgs = [{"role": "user", "content": user_prompt}]
            announcement = await chat._ai_request(system, msgs)
            if announcement:
                announcement = announcement.strip()
                used_ai = True
    except Exception as e:
        print(f"Host AI failed: {e}")

    if not announcement:
        announcement = instruction

    sent = []
    failed = []
    for channel in channels:
        try:
            if not used_ai:
                title = "Event Announcement"
                desc = announcement
            else:
                lines = announcement.split("\n", 1)
                title = lines[0].strip().lstrip("#").strip() if lines and len(lines[0]) <= 120 else "Event Announcement"
                if not title:
                    title = "Event Announcement"
                desc = lines[1].strip() if len(lines) > 1 else ""
                if not desc:
                    desc = announcement
            embed = discord.Embed(
                title=title[:256],
                description=desc[:4000] if desc else None,
                color=0x5865F2,
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=f"Hosted by {message.author.display_name}")
            await channel.send(embed=embed)
            sent.append(channel.mention)
        except discord.Forbidden:
            failed.append(f"{channel.mention} (no permission)")
        except discord.HTTPException as e:
            failed.append(f"{channel.mention} (`{e}`)")

    notes = []
    if sent:
        notes.append(f"Hosted the event in {', '.join(sent)}.")
    if failed:
        notes.append("Failed in: " + "; ".join(failed))
    if missing:
        notes.append("Channel not found: " + ", ".join(missing))
    await message.reply(
        "\n".join(notes) or "Nothing was sent.",
        allowed_mentions=discord.AllowedMentions.none(),
    )
    return True
