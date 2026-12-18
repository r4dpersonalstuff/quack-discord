"""Automatic spam and dangerous-link moderation.

Configured per server through /settings > Auto-Mod. Every automatic action
(delete, timeout, bad link) is copied to the mod-log channel when one is set.
"""
import json
import re
import sqlite3
import time
from datetime import timedelta

import discord

import audit
from market import DB_NAME

CONFIG_KEY = "AUTOMOD_CONFIG:{}"

DEFAULT_ENABLED = True
DEFAULT_FLOOD_LIMIT = 5
FLOOD_WINDOW_SECONDS = 5
DUPLICATE_LIMIT = 3
DUPLICATE_WINDOW_SECONDS = 30
MENTION_LIMIT = 5
DEFAULT_TIMEOUT_MINUTES = 10
MIN_FLOOD_LIMIT, MAX_FLOOD_LIMIT = 1, 50
MIN_TIMEOUT_MINUTES, MAX_TIMEOUT_MINUTES = 1, 40320  # 28 days

BUILTIN_DOMAINS = frozenset({
    # Common URL shorteners.
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly", "rb.gy",
    "s.id", "linktr.ee", "shorturl.at", "t.ly", "v.gd", "ow.ly", "buff.ly",
    "rebrand.ly", "bl.ink", "adf.ly", "lnkd.in", "tiny.cc", "cutt.us",
    # Common IP logger / phishing helper sites.
    "grabify.link", "iplogger.org", "iplogger.com", "2no.co", "yip.su",
    "blasze.tk", "blasze.com",
})

_BASE_CONFIG = {
    "enabled": DEFAULT_ENABLED,
    "flood_limit": DEFAULT_FLOOD_LIMIT,
    "timeout_minutes": DEFAULT_TIMEOUT_MINUTES,
    "excluded_channels": [],
    "excluded_roles": [],
    "extra_domains": [],
}

_URL_RE = re.compile(
    r"(?:https?://|www\.)?(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?::\d+)?(?:[/?#][^\s<>()]*)?",
    re.I,
)
_DOMAIN_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$"
)
_SPLIT_RE = re.compile(r"[\s,;]+")

# (guild, channel, user) -> [(monotonic time, normalized content), ...]
_recent: dict[tuple[int, int, int], list[tuple[float, str]]] = {}


# ========== CONFIG ==========
def _ensure_table(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS config_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )


def _clean_int(value, default, low, high):
    try:
        return min(max(int(value), low), high)
    except (TypeError, ValueError):
        return default


def _clean_id_list(value):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        try:
            item = int(item)
        except (TypeError, ValueError):
            continue
        if item not in result:
            result.append(item)
    return result


def _clean_domain_list(value):
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        domain = normalize_domain(str(item))
        if domain and domain not in result:
            result.append(domain)
    return result


def _clean_config(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "enabled": bool(raw.get("enabled", DEFAULT_ENABLED)),
        "flood_limit": _clean_int(
            raw.get("flood_limit", DEFAULT_FLOOD_LIMIT),
            DEFAULT_FLOOD_LIMIT, MIN_FLOOD_LIMIT, MAX_FLOOD_LIMIT,
        ),
        "timeout_minutes": _clean_int(
            raw.get("timeout_minutes", DEFAULT_TIMEOUT_MINUTES),
            DEFAULT_TIMEOUT_MINUTES, MIN_TIMEOUT_MINUTES, MAX_TIMEOUT_MINUTES,
        ),
        "excluded_channels": _clean_id_list(raw.get("excluded_channels", [])),
        "excluded_roles": _clean_id_list(raw.get("excluded_roles", [])),
        "extra_domains": _clean_domain_list(raw.get("extra_domains", [])),
    }


def get_config(guild_id: int) -> dict:
    try:
        with sqlite3.connect(DB_NAME) as conn:
            _ensure_table(conn)
            row = conn.execute(
                "SELECT value FROM config_settings WHERE key = ?",
                (CONFIG_KEY.format(guild_id),),
            ).fetchone()
    except sqlite3.Error:
        return _clean_config({})
    if not row:
        return _clean_config({})
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError):
        data = {}
    return _clean_config(data)


def save_config(guild_id: int, config: dict) -> dict:
    data = _clean_config(config)
    with sqlite3.connect(DB_NAME) as conn:
        _ensure_table(conn)
        conn.execute(
            "INSERT INTO config_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (CONFIG_KEY.format(guild_id), json.dumps(data)),
        )
        conn.commit()
    return data


def update_config(guild_id: int, **changes) -> dict:
    config = get_config(guild_id)
    config.update(changes)
    return save_config(guild_id, config)


# ========== DOMAIN HELPERS ==========
def normalize_domain(text: str) -> str:
    """Turn a domain or URL into a lower-case domain. Return '' when invalid."""
    value = (text or "").strip().lower()
    if not value:
        return ""
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value)
    value = value.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    if ":" in value:
        value = value.split(":", 1)[0]
    value = value.rstrip(".")
    if value.startswith("www."):
        value = value[4:]
    if not _DOMAIN_RE.match(value):
        return ""
    return value


def parse_domains_text(text: str):
    """Parse a comma/space/newline list. Return (valid domains, invalid tokens)."""
    domains, invalid = [], []
    for token in _SPLIT_RE.split((text or "").strip()):
        if not token:
            continue
        domain = normalize_domain(token)
        if not domain:
            invalid.append(token)
        elif domain not in domains:
            domains.append(domain)
    return domains, invalid


def get_extra_domains(guild_id: int) -> list[str]:
    return get_config(guild_id)["extra_domains"]


def set_extra_domains(guild_id: int, domains: list[str]) -> list[str]:
    return update_config(guild_id, extra_domains=domains)["extra_domains"]


def add_blocked_domain(guild_id: int, domain: str):
    """Return (ok, message, domain)."""
    clean = normalize_domain(domain)
    if not clean:
        return False, "That is not a valid domain. Example: `example.com`.", ""
    if clean in BUILTIN_DOMAINS:
        return False, f"`{clean}` is already in the built-in blocklist.", clean
    domains = get_extra_domains(guild_id)
    if clean in domains:
        return False, f"`{clean}` is already in the extra blocklist.", clean
    domains.append(clean)
    set_extra_domains(guild_id, domains)
    return True, f"Added `{clean}` to the blocklist.", clean


def remove_blocked_domain(guild_id: int, domain: str):
    """Return (ok, message, domain)."""
    clean = normalize_domain(domain)
    if not clean:
        return False, "That is not a valid domain. Example: `example.com`.", ""
    if clean in BUILTIN_DOMAINS:
        return False, f"`{clean}` is a built-in domain and cannot be removed.", clean
    domains = get_extra_domains(guild_id)
    if clean not in domains:
        return False, f"`{clean}` is not in the extra blocklist.", clean
    domains.remove(clean)
    set_extra_domains(guild_id, domains)
    return True, f"Removed `{clean}` from the blocklist.", clean


def find_blocked_domains(text: str, extra_domains=None) -> list[str]:
    """Return the blocked domains found in text, in the order they appear."""
    blocked = set(BUILTIN_DOMAINS)
    blocked.update(extra_domains or [])
    found = []
    for match in _URL_RE.finditer(text or ""):
        host = normalize_domain(match.group(0).rstrip(".,;:!?)]}'\"`"))
        if not host:
            continue
        for domain in blocked:
            if host == domain or host.endswith("." + domain):
                if domain not in found:
                    found.append(domain)
                break
    return found


# ========== DETECTION ==========
def normalize_content(text: str) -> str:
    return " ".join((text or "").lower().split())


def reset_recent():
    _recent.clear()


def check_rate(key, content: str, now: float, flood_limit: int):
    """Record one message and return 'duplicate' or 'flood', or None."""
    norm = normalize_content(content)
    entries = _recent.setdefault(key, [])
    keep_seconds = max(FLOOD_WINDOW_SECONDS, DUPLICATE_WINDOW_SECONDS)
    entries[:] = [(t, c) for t, c in entries if now - t < keep_seconds]

    if norm:
        same = sum(
            1 for t, c in entries
            if c == norm and now - t <= DUPLICATE_WINDOW_SECONDS
        )
        if same + 1 >= DUPLICATE_LIMIT:
            entries.append((now, norm))
            return "duplicate"

    entries.append((now, norm))
    recent_flood = sum(1 for t, _ in entries if now - t <= FLOOD_WINDOW_SECONDS)
    if flood_limit and recent_flood >= flood_limit:
        return "flood"
    return None


def is_mass_mention(mention_count: int, mention_everyone: bool) -> bool:
    return bool(mention_everyone) or mention_count >= MENTION_LIMIT


def is_exempt(message, config: dict) -> bool:
    member = message.author
    if getattr(member, "bot", False):
        return True
    perms = getattr(member, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_messages):
        return True
    if message.channel.id in config["excluded_channels"]:
        return True
    role_ids = {role.id for role in getattr(member, "roles", [])}
    if role_ids.intersection(config["excluded_roles"]):
        return True
    return False


def detect_spam(message, config: dict):
    """Return a reason text for spam, or None."""
    mention_count = len(message.mentions) + len(getattr(message, "role_mentions", []))
    if is_mass_mention(mention_count, getattr(message, "mention_everyone", False)):
        return "Mass mention"
    key = (message.guild.id, message.channel.id, message.author.id)
    reason = check_rate(key, message.content, time.monotonic(), config["flood_limit"])
    if reason == "duplicate":
        return f"Duplicate message ({DUPLICATE_LIMIT}x in {DUPLICATE_WINDOW_SECONDS}s)"
    if reason == "flood":
        return (
            f"Flood ({config['flood_limit']} messages in "
            f"{FLOOD_WINDOW_SECONDS}s)"
        )
    return None


# ========== ACTIONS ==========
async def _safe_delete(message) -> bool:
    try:
        await message.delete()
        return True
    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
        return False


def _member_field(member) -> str:
    if hasattr(member, "mention"):
        return f"{member.mention} (`{member.id}`)"
    return f"{getattr(member, 'name', 'Unknown')} (`{getattr(member, 'id', '?')}`)"


async def _handle_spam(bot, message, reason: str, config: dict):
    member = message.author
    await _safe_delete(message)
    timeout_text = "Not applied"
    if isinstance(member, discord.Member):
        try:
            await member.timeout(
                timedelta(minutes=config["timeout_minutes"]),
                reason=f"Auto-Mod: {reason}",
            )
            timeout_text = f"{config['timeout_minutes']} minute(s)"
        except Exception as e:
            timeout_text = f"Failed: {e}"
    content = message.content or "(no text)"
    await audit.log_audit(
        bot, message.guild, "Auto-Mod", f"Auto-Mod: {reason}",
        [
            ("Member", _member_field(member)),
            ("Channel", getattr(message.channel, "mention", str(message.channel.id))),
            ("Reason", reason),
            ("Timeout", timeout_text),
            ("Message", content),
            ("Jump", getattr(message, "jump_url", "")),
        ],
        color=discord.Color.red(),
    )


async def _handle_bad_link(bot, message, domains: list[str]):
    notice = "This link is not allowed here."
    try:
        await message.reply(
            notice, allowed_mentions=discord.AllowedMentions.none()
        )
    except (discord.Forbidden, discord.HTTPException, discord.NotFound):
        try:
            await message.channel.send(
                notice, allowed_mentions=discord.AllowedMentions.none()
            )
        except (discord.Forbidden, discord.HTTPException):
            pass
    await _safe_delete(message)
    await audit.log_audit(
        bot, message.guild, "Auto-Mod", "Auto-Mod: Blocked link",
        [
            ("Member", _member_field(message.author)),
            ("Channel", getattr(message.channel, "mention", str(message.channel.id))),
            ("Blocked domain", ", ".join(f"`{d}`" for d in domains)),
            ("Message", message.content or "(no text)"),
            ("Jump", getattr(message, "jump_url", "")),
        ],
        color=discord.Color.orange(),
    )


async def handle_message(bot, message) -> bool:
    """Check one guild message. Return True when Auto-Mod handled it."""
    guild = getattr(message, "guild", None)
    if guild is None:
        return False
    config = get_config(guild.id)
    if not config["enabled"] or is_exempt(message, config):
        return False

    reason = detect_spam(message, config)
    if reason:
        await _handle_spam(bot, message, reason, config)
        return True

    domains = find_blocked_domains(message.content, config["extra_domains"])
    if domains:
        await _handle_bad_link(bot, message, domains)
        return True
    return False


# ========== DISPLAY ==========
def _format_list(items, formatter, limit=20) -> str:
    items = list(items)
    if not items:
        return "None"
    shown = ", ".join(formatter(item) for item in items[:limit])
    if len(items) > limit:
        shown += f" (+{len(items) - limit} more)"
    return shown


def describe_config(config: dict) -> str:
    excluded_channels = _format_list(
        config["excluded_channels"], lambda cid: f"<#{cid}>", limit=15
    )
    excluded_roles = _format_list(
        config["excluded_roles"], lambda rid: f"<@&{rid}>", limit=15
    )
    extra_domains = _format_list(
        config["extra_domains"], lambda d: f"`{d}`", limit=25
    )
    return (
        f"**Status:** {'On' if config['enabled'] else 'Off'}\n"
        f"**Flood limit:** {config['flood_limit']} messages / "
        f"{FLOOD_WINDOW_SECONDS} seconds\n"
        f"**Timeout:** {config['timeout_minutes']} minute(s)\n"
        f"**Duplicate messages:** {DUPLICATE_LIMIT} same messages / "
        f"{DUPLICATE_WINDOW_SECONDS} seconds\n"
        f"**Mass mention:** {MENTION_LIMIT} mentions, @everyone or @here\n"
        f"**Excluded channels:** {excluded_channels}\n"
        f"**Excluded roles:** {excluded_roles}\n"
        f"**Extra blocked domains:** {extra_domains}"
    )
