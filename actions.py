"""Natural-language moderator actions.

When a moderator talks to the bot, they can ask it to do tasks such as:
    RaDS, say "What do you mean" in #general
    RaDS, embed "Server update" title "News" in #announcements

An attached image, an image on the replied-to message, or `image <url>` in the
text is sent with the message. In an embed, the image shows inside the card.

Only members with Manage Messages can use these actions, plus any member
a moderator adds with /bot_actions_access.

Moderators can also ask the bot to make categories and channels, for example:
    RaDS, create a category called Events and a channel called lineup in it
    RaDS, buat kategori Event dan channel pengumuman
    RaDS, buat channel #info di kategori Event
Creating channels needs the Manage Channels permission (or the allowed list).
"""
import io
import json
import os
import re
import sqlite3
import time
from urllib.parse import unquote, urlparse

import aiohttp
import discord

from market import DB_NAME

_ALLOW_KEY = "bot_actions_users:{}"

# Short-lived memory of the last channel a moderator created or edited.
# Follow-ups like "make it private" then apply to that channel. Kept in memory
# only, per server and per user, and dropped after the TTL.
_RECENT_CONTEXT_TTL = 600
try:
    _RECENT_CONTEXT_TTL = max(1, int(os.getenv("CHANNEL_CONTEXT_TTL", "600")))
except (TypeError, ValueError):
    _RECENT_CONTEXT_TTL = 600
_RECENT_CONTEXT_MAX = 5000
_recent_channels: dict[tuple[int, int], tuple[float, int]] = {}
_recent_categories: dict[tuple[int, int], tuple[float, int]] = {}


def _remember_channel(message: discord.Message, channel) -> None:
    """Remember the channel this moderator just touched, for a short time."""
    if getattr(message, "guild", None) is None or channel is None:
        return
    key = (message.guild.id, message.author.id)
    now = time.monotonic()
    _recent_channels[key] = (now, channel.id)
    if len(_recent_channels) > _RECENT_CONTEXT_MAX:
        cutoff = now - _RECENT_CONTEXT_TTL
        for k in [k for k, v in _recent_channels.items() if v[0] < cutoff]:
            _recent_channels.pop(k, None)


def _recall_channel(message: discord.Message):
    """Return the moderator's recent channel, or None when missing or expired."""
    if getattr(message, "guild", None) is None:
        return None
    key = (message.guild.id, message.author.id)
    entry = _recent_channels.get(key)
    if entry is None:
        return None
    ts, channel_id = entry
    if time.monotonic() - ts > _RECENT_CONTEXT_TTL:
        _recent_channels.pop(key, None)
        return None
    channel = message.guild.get_channel_or_thread(channel_id)
    if channel is None:
        _recent_channels.pop(key, None)
        return None
    return channel


def _remember_category(message: discord.Message, category) -> None:
    """Remember the category this moderator just touched, for a short time."""
    if getattr(message, "guild", None) is None or category is None:
        return
    key = (message.guild.id, message.author.id)
    now = time.monotonic()
    _recent_categories[key] = (now, category.id)
    if len(_recent_categories) > _RECENT_CONTEXT_MAX:
        cutoff = now - _RECENT_CONTEXT_TTL
        for k in [k for k, v in _recent_categories.items() if v[0] < cutoff]:
            _recent_categories.pop(k, None)


def _recall_category(message: discord.Message):
    """Return the moderator's recent category, or None when missing or expired."""
    if getattr(message, "guild", None) is None:
        return None
    key = (message.guild.id, message.author.id)
    entry = _recent_categories.get(key)
    if entry is None:
        return None
    ts, category_id = entry
    if time.monotonic() - ts > _RECENT_CONTEXT_TTL:
        _recent_categories.pop(key, None)
        return None
    category = message.guild.get_channel(category_id)
    if not isinstance(category, discord.CategoryChannel):
        _recent_categories.pop(key, None)
        return None
    return category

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

# Phrases that show the user is describing a goal, not a literal name.
_GOAL_HINT_RE = re.compile(
    r"\b(?:agar|supaya|sehingga|untuk|bisa|dapat|ingin|mau|harus|perlu|"
    r"so\s+that|so\s+members|so\s+people|to\s+let|to\s+allow|"
    r"can\s+chat|can\s+talk|can\s+share|able\s+to)\b", re.I)
_TARGET_RE = re.compile(r"\s+(?:in|to|ke|di)\s+(?=(?:<#\d+>|#[\w-]+))", re.I)
_TITLE_RE = re.compile(r"\btitle\s+([\"\u201c'\u2018])(.+?)\1", re.I)
_IMAGE_URL_RE = re.compile(r"\b(?:image|img|gambar)\s+(https?://\S+)", re.I)
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024


# ========== IMAGES ==========

def _sniff_image_ext(raw: bytes) -> str | None:
    """Return the file extension when the bytes are a PNG, JPEG, GIF or WebP image."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if raw.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if raw.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return ".webp"
    return None


def make_image_filename(raw: bytes, preferred: str = "") -> str | None:
    """Return a safe filename for image bytes, or None when the bytes are not an image."""
    ext = _sniff_image_ext(raw)
    if ext is None:
        return None
    name = os.path.basename(preferred or "")
    if name.lower().endswith(_IMAGE_EXTS):
        return name
    return "image" + ext


async def fetch_image(url: str, filename: str = ""):
    """Download an image URL. Return (bytes, filename), or None if it is not a usable image."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return None
                raw = await resp.read()
    except Exception as e:
        print(f"Image download failed: {e}")
        return None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        return None
    if not filename:
        filename = os.path.basename(unquote(urlparse(url).path))
    name = make_image_filename(raw, filename)
    if name is None:
        return None
    return raw, name


async def message_images(message: discord.Message) -> list[tuple[str, str]]:
    """Return (url, filename) for image attachments on a message and on the message it replies to."""
    import chat
    sources = [message]
    ref = getattr(message, "reference", None)
    if ref is not None and getattr(ref, "message_id", None):
        resolved = getattr(ref, "resolved", None)
        if resolved is None:
            try:
                resolved = await message.channel.fetch_message(ref.message_id)
            except Exception:
                resolved = None
        if resolved is not None:
            sources.append(resolved)
    out = []
    for src in sources:
        for att in chat.image_attachments(src):
            out.append((att.url, att.filename))
    return out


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


def can_manage_channels(member: discord.abc.User) -> bool:
    """Manage Channels is enough. Extra members can be added by a moderator."""
    if not isinstance(member, discord.Member):
        return False
    perms = member.guild_permissions
    if perms.administrator or perms.manage_channels:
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


# ========== CHANNEL & CATEGORY SETUP ==========

_POLITE_PREFIX_RE = re.compile(
    r"^\s*(?:(?:please|pls|plz|tolong|coba|mohon|bisa|bisakah|can you|could you|would you|"
    r"will you|help me|bantu(?:kan)?)\s+)+",
    re.I,
)
_TRAILING_POLITE_RE = re.compile(r"\s+(?:please|pls|plz|tolong|dong|ya|yah|deh|sih)\s*[.!?]*\s*$", re.I)
_NAME_INTRO_RE = re.compile(
    r"^(?:(?:named|called|titled|the\s+name\s+is|with\s+name|bernama|namanya|yang\s+bernama|"
    r"yang\s+namanya|dengan\s+nama|nama(?:nya)?|:)\s*)+",
    re.I,
)
_CHANNEL_MARKER_RE = re.compile(
    r"\b(?:with|containing|plus|dan|and|terus|lalu|then|sama|beserta|isinya)\b\s*"
    r"(?:(?:create|make|add|buat|bikin|buatkan|bikinkan)\s+)?"
    r"(?:(?:a|an|the|new|baru|some|beberapa)\s+)?"
    r"(?:(?:text|teks|voice|suara)\s+)?"
    r"(?:channels?|saluran|kanal)\b",
    re.I,
)
_CATEGORY_TARGET_RE = re.compile(
    r"\b(?:in|into|inside|under|within|to|di\s+dalam|didalam|di|dalam|ke|masuk\s+ke)\s+"
    r"(?:(?:the|a|an|new|baru)\s+)?(?:category|kategori)\b\s*(.*)$",
    re.I | re.S,
)
_CATEGORY_ID_RE = re.compile(
    r"\b(?:in|into|inside|under|within|to|di\s+dalam|didalam|di|dalam|ke|masuk\s+ke)\s+"
    r"(?:(?:category|kategori)\s+)?(?:<#(\d+)>|(\d{15,25})\b)",
    re.I,
)
_LEADING_CATEGORY_ID_RE = re.compile(
    r"^(?:in|into|inside|under|within|di\s+dalam|didalam|di|dalam|ke|masuk\s+ke)\s+"
    r"(?:(?:category|kategori)\s+)?(?:<#(\d+)>|(\d{15,25})\b)[,:]?\s*(.+)$",
    re.I | re.S,
)
_CATEGORY_AFTER_RE = re.compile(
    r"\b(?:in|inside|under|di\s+dalam|didalam|di|dalam)\s+(?:(?:the|a|an)\s+)?(.+?)\s+"
    r"(?:category|kategori)\b",
    re.I,
)
_INSIDE_IT_RE = re.compile(
    r"\b(?:in|inside|under|into|to|di|ke)\s+(?:it|this|that|dalamnya|sana|situ|kategori\s+ini|"
    r"category\s+ini)\b|\b(?:di\s+dalamnya|didalamnya|in\s+it|inside\s+it)\b",
    re.I,
)


def _clean_name(raw: str) -> str:
    """Turn a captured name into a plain string: no quotes, no # prefix, no edge punctuation."""
    s = re.sub(r"<#\d+>", " ", raw or "")
    s = s.strip().strip("\"'\u201c\u201d\u2018\u2019").strip()
    s = s.strip(" .,!?:;").strip()
    s = re.sub(r"^#+", "", s).strip()
    s = s.strip(" .,!?:;").strip()
    # Drop a leftover connector word from a removed clause, e.g. "news with".
    prev = None
    while prev != s:
        prev = s
        s = re.sub(r"\s+\b(?:with|dengan|and|dan|then|lalu|terus|make|set|so|yang|that|where|agar|supaya)\b\s*$",
                   "", s, flags=re.I).strip()
    return s


_COMMON_CHANNEL_WORDS = (
    "general", "media", "share", "chat", "voice", "announcement", "help",
    "showcase", "music", "gaming", "art", "dev", "staff", "welcome", "rules",
    "news", "info", "lounge", "meeting", "support",
)


def _normalize_channel_name(name: str) -> str:
    """Discord style text channel name: lowercase words joined with hyphens.

    Common typos in a single word are corrected to the nearest known word.
    """
    import difflib
    n = (name or "").strip().lower()
    n = re.sub(r"\s+", "-", n)
    parts = [p for p in n.split("-") if p]
    fixed = []
    for part in parts:
        if part in _COMMON_CHANNEL_WORDS:
            fixed.append(part)
            continue
        if len(part) < 4 or any(c.isdigit() for c in part):
            fixed.append(part)
            continue
        match = difflib.get_close_matches(part, _COMMON_CHANNEL_WORDS, n=1, cutoff=0.85)
        fixed.append(match[0] if match else part)
    n = "-".join(fixed)
    n = re.sub(r"-+", "-", n).strip("-")
    return n[:100] or "channel"


def _split_channel_names(text: str) -> list[str]:
    t = _INSIDE_IT_RE.sub(" ", text or "")
    parts = re.split(r"\s*(?:,|;|&|\+|\band\b|\bdan\b|\bserta\b|\bplus\b)\s*", t, flags=re.I)
    out = []
    for part in parts:
        p = _NAME_INTRO_RE.sub("", part.strip()).strip()
        p = _clean_name(p)
        if p:
            out.append(p)
    return out


_CHANNEL_EMOJI_HINTS = {
    "announcement": "📢", "pengumuman": "📢", "news": "📢", "berita": "📢",
    "help": "❓", "bantuan": "❓", "support": "❓",
    "voice": "🔊", "suara": "🔊", "vc": "🔊",
    "general": "💬", "umum": "💬", "chat": "💬", "obrolan": "💬",
}


def _pick_channel_emoji(name: str) -> str:
    """Choose a sensible emoji for a channel name."""
    low = (name or "").lower()
    for key, emoji in _CHANNEL_EMOJI_HINTS.items():
        if key in low:
            return emoji
    return "📌"


def _apply_name_format(name: str, fmt: str) -> str:
    """Apply a name format template to a base channel name."""
    if not fmt:
        return name
    base = _clean_name(name) or (name or "").strip()
    emoji = _pick_channel_emoji(base)
    out = fmt

    def repl(m):
        key = m.group(1).lower().replace(" ", "").replace("-", "")
        if any(k in key for k in ("emoji", "emot", "icon", "emo")):
            return emoji
        if any(k in key for k in ("name", "nama", "channel")):
            return base
        return m.group(0)

    out = re.sub(r"[\[{]([^\]}]+)[\]}]", repl, out, flags=re.I)
    # If no placeholder was present, append the base name to the literal format.
    if out.strip() == fmt.strip() and base:
        out = f"{fmt.strip()} {base}".strip()
    return out.strip()


def _extract_format(text: str):
    """Find and remove a 'format ...' clause. Return (format, spans)."""
    m = re.search(
        r"(?:\b(?:dengan|with|ikuti|follow|sesuai|pakai|menggunakan)\s+)?"
        r"\bformat\b\s*(?::|=)?\s*"
        r"(?P<fmt>.+?)(?=\s+(?:private|public|privat|publik|topic|topik|slowmode|nsfw|"
        r"read|only|lock|kunci|allow|deny|hide|move|pindah|rename|ganti|ubah)\b|$)",
        text or "", re.I)
    if not m:
        return None, []
    fmt = m.group("fmt").strip().rstrip(".,;:!?")
    fmt = re.sub(r"^(?:seperti\s+ini|seperti|like\s+this|this|ini)\s*", "", fmt, flags=re.I).strip()
    if not fmt:
        return None, []
    return fmt, [(m.start(), m.end())]


# ---------- permission & channel setting phrases ----------

_ROLE_TOKEN = r"(?:<@&\d+>|@everyone|@here|@[\w\-.]+|\[[^\]]+\]|\"[^\"]+\"|'[^']+')"
_ROLES = rf"(?:{_ROLE_TOKEN})(?:\s*(?:,|/|&|\band\b|\bdan\b|\bserta\b)\s*(?:{_ROLE_TOKEN}))*"
_POLICY_PREFIX = (
    r"(?:[,;]\s*|\b(?:and|dan|then|terus|lalu|make|bikin|buat|set|ensure|pastikan|"
    r"agar|supaya|so\s+that|so|with|dengan|where|yang)\b\s*)*"
)
_WHAT = (
    r"(?:access(?:ing)?|see(?:ing)?|view(?:ing)?|read(?:ing)?|enter|join|send(?:\s+messages?)?|"
    r"talk|chat(?:ting)?|speak|type|post|write|react(?:ions?)?|attach(?:\s+files?)?|"
    r"upload(?:\s+files?)?|create\s+invites?|manage\s+(?:messages?|channels?)|"
    r"meng?akses|akses|lihat|melihat|baca|membaca|masuk|kirim(?:\s+pesan)?|ngobrol|"
    r"bicara|reaksi|menulis|join\s+voice|connect)"
)
_TARGET_SUFFIX = (
    r"(?:\s+(?:it|this|that|the\s+channel|this\s+channel|channel\s+ini|ke\s+channel\s+ini|"
    r"<#\d+>|#[\w-]+|sana|situ))?"
)
_CHANNEL_ANY = r"(?:it|this\s+channel|the\s+channel|that\s+channel|channel\s+ini|<#\d+>|#[\w-]+)"


def _split_roles(roles_str: str) -> list[str]:
    out = []
    for token in re.findall(_ROLE_TOKEN, roles_str or ""):
        token = token.strip()
        if token and token not in out:
            out.append(token)
    return out


def _map_perms(what: str, allow_mode: bool = True) -> list[str]:
    """Turn a permission phrase into Discord permission names."""
    w = (what or "").lower().strip()
    if re.search(r"\b(send|talk|chat|speak|type|post|write|kirim|ngobrol|bicara|chatting|menulis)\b", w):
        return ["send_messages"]
    if re.search(r"\b(react|reactions?|reaksi)\b", w):
        return ["add_reactions"]
    if re.search(r"\b(attach|upload|file|files|gambar|image|images)\b", w):
        return ["attach_files"]
    if re.search(r"\b(embed|embeds|link|links)\b", w):
        return ["embed_links"]
    if re.search(r"\b(history|riwayat)\b", w):
        return ["read_message_history"]
    if re.search(r"\b(manage|moderate|moderasi)\b", w):
        return ["manage_messages"]
    if re.search(r"\b(connect|join\s+voice)\b", w):
        return ["connect"]
    if re.search(r"\b(access|enter|join|masuk|akses)\b|meng?akses", w):
        return (["view_channel", "read_message_history", "send_messages"]
                if allow_mode else ["view_channel"])
    if re.search(r"\b(see|view|look|lihat|melihat)\b", w):
        return ["view_channel"]
    if re.search(r"\b(read|baca|membaca)\b", w):
        return (["view_channel", "read_message_history"]
                if allow_mode else ["view_channel"])
    return None


def _empty_policy() -> dict:
    return {"secure": [], "send_only": [], "read_only": False, "private": False,
            "public": False, "allow": {}, "deny": {}}


def _policy_has_changes(policy: dict) -> bool:
    return bool(
        policy.get("secure") or policy.get("send_only") or policy.get("read_only")
        or policy.get("private") or policy.get("public")
        or policy.get("allow") or policy.get("deny")
    )


def _extract_policy(text: str) -> tuple[dict, list[tuple[int, int]]]:
    """Read role permission phrases from a sentence. Return (policy, matched spans)."""
    policy = _empty_policy()
    spans = []

    def free(m) -> bool:
        return not any(not (m.end() <= a or m.start() >= b) for a, b in spans)

    def add_role_list(key, roles_str):
        for token in _split_roles(roles_str):
            if token not in policy[key]:
                policy[key].append(token)

    def add_map(kind, roles_str, perms):
        if not perms:
            return
        for token in _split_roles(roles_str):
            policy[kind].setdefault(token, set()).update(perms)

    # 1. Hide from a role: "hide from @Role" / "sembunyikan dari @Role".
    hide_re = re.compile(
        rf"{_POLICY_PREFIX}(?:hide(?:\s+{_CHANNEL_ANY})?\s+from|"
        rf"sembunyikan(?:\s+{_CHANNEL_ANY})?\s+dari|blokir|block)\s+(?P<roles>{_ROLES})", re.I)
    for m in hide_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        add_map("deny", m.group("roles"), ["view_channel"])

    # 2. Only some roles can do something: "only @Role can access it".
    only_re = re.compile(
        rf"{_POLICY_PREFIX}(?:only|just|hanya|khusus(?:\s+(?:untuk|buat))?)\s+"
        rf"(?P<roles>{_ROLES})\s*"
        rf"(?:(?:yang\s+)?(?:can|may|could|(?:is|are)\s+allowed\s+to|bisa|dapat)\s+)?"
        rf"(?P<what>{_WHAT}){_TARGET_SUFFIX}", re.I)
    for m in only_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        perms = _map_perms(m.group("what"), allow_mode=True)
        if not perms:
            continue
        if "send_messages" in perms and perms == ["send_messages"]:
            add_role_list("send_only", m.group("roles"))
        elif "view_channel" in perms:
            add_role_list("secure", m.group("roles"))
        else:
            add_map("allow", m.group("roles"), perms)

    # 3. "only for @Role" / "khusus @Role" means access is limited to that role.
    only_for_re = re.compile(
        rf"{_POLICY_PREFIX}(?:only\s+for|hanya\s+untuk|khusus(?:\s+(?:untuk|buat))?)\s+"
        rf"(?P<roles>{_ROLES}){_TARGET_SUFFIX}", re.I)
    for m in only_for_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        add_role_list("secure", m.group("roles"))

    # 4. A role cannot do something.
    cannot_re = re.compile(
        rf"{_POLICY_PREFIX}(?P<roles>{_ROLES})\s+"
        rf"(?:can(?:'t|\s+not)|cannot|may\s+not|(?:is|are)\s+not\s+allowed\s+to|"
        rf"tidak\s+bisa|tak\s+bisa|gak\s+bisa|nggak\s+bisa|ngga\s+bisa|ga\s+bisa|jangan)\s+"
        rf"(?P<what>{_WHAT}){_TARGET_SUFFIX}", re.I)
    for m in cannot_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        add_map("deny", m.group("roles"), _map_perms(m.group("what"), allow_mode=False))

    # 5. Allow or deny a role: "allow @Role to send" / "deny @Role send".
    allow_re = re.compile(
        rf"{_POLICY_PREFIX}(?P<verb>allow|enable|let|give|grant|beri|berikan|izinkan|bolehkan|deny|block|larang)\s+"
        rf"(?P<roles>{_ROLES})\s*(?:to\s+|for\s+|untuk\s+|agar\s+(?:bisa\s+)?|supaya\s+(?:bisa\s+)?)?"
        rf"(?P<what>{_WHAT}){_TARGET_SUFFIX}", re.I)
    for m in allow_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        kind = "deny" if m.group("verb").lower() in ("deny", "block", "larang") else "allow"
        add_map(kind, m.group("roles"), _map_perms(m.group("what"), allow_mode=(kind == "allow")))

    # 6. Read-only and lock.
    read_only_re = re.compile(
        rf"{_POLICY_PREFIX}(?:(?:make|set|ubah|jadikan|turn)\s+(?:{_CHANNEL_ANY}\s+)*?"
        rf"(?:into\s+|to\s+|jadi\s+|menjadi\s+)?(?:a\s+)?)?(?:read[- ]?only|hanya\s+baca|mode\s+baca)\b",
        re.I)
    for m in read_only_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        policy["read_only"] = True

    lock_re = re.compile(
        rf"{_POLICY_PREFIX}\b(?:lock|kunci)(?:\s+{_CHANNEL_ANY})?\b", re.I)
    for m in lock_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        policy["read_only"] = True

    unlock_re = re.compile(
        rf"{_POLICY_PREFIX}\b(?:unlock|buka\s+kunci)(?:\s+{_CHANNEL_ANY})?\b", re.I)
    for m in unlock_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(), m.end()))
        policy["allow"].setdefault("@everyone", set()).add("send_messages")

    # 7. Private and public.
    # In "make a private category" the adjective describes the new channel or
    # category, so only remove the adjective and keep the create verb.
    channel_noun = r"(?:(?:text|teks|voice|suara)\s+)?(?:channels?|categories|category|kategori|saluran|kanal)\b"
    private_re = re.compile(
        rf"\b(?:private|privat|tertutup)\b(?=\s+{channel_noun})|"
        rf"{_POLICY_PREFIX}(?:(?:make|set|ubah|jadikan|turn|bikin|buat)(?:\s+{_CHANNEL_ANY})*\s+"
        rf"(?:into\s+|to\s+|as\s+|jadi\s+|menjadi\s+)?(?:a\s+|an\s+)?(?:private|privat|tertutup)\b"
        rf"(?!\s+{channel_noun})|"
        rf"(?:private|privat)\s+channel\b|"
        rf"\b(?:kategori|channels?|kanal|saluran)\s+(private|privat|tertutup)\b)", re.I)
    for m in private_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(1), m.end(1)) if m.group(1) else (m.start(), m.end()))
        policy["private"] = True

    public_re = re.compile(
        rf"\b(?:public|publik|terbuka)\b(?=\s+{channel_noun})|"
        rf"{_POLICY_PREFIX}(?:(?:make|set|ubah|jadikan|turn|bikin|buat)(?:\s+{_CHANNEL_ANY})*\s+"
        rf"(?:into\s+|to\s+|as\s+|jadi\s+|menjadi\s+)?(?:a\s+|an\s+)?(?:public|publik|terbuka)\b"
        rf"(?!\s+{channel_noun})|"
        rf"(?:public|publik)\s+channel\b|"
        rf"\b(?:kategori|channels?|kanal|saluran)\s+(public|publik|terbuka)\b)", re.I)
    for m in public_re.finditer(text):
        if not free(m):
            continue
        spans.append((m.start(1), m.end(1)) if m.group(1) else (m.start(), m.end()))
        policy["public"] = True

    return policy, spans


def _extract_settings(text: str) -> tuple[dict, list[tuple[int, int]]]:
    """Read channel setting changes (topic, slowmode, nsfw, rename, move)."""
    settings = {}
    spans = []
    ch = r"(?:<#\d+>|#[\w-]+)"

    # Topic.
    m = re.search(
        rf"\b(?:topic|topik)\b(?:\s+(?:(?:of|untuk|dari)\s+)?(?:{ch}|it|this|that))?\s*"
        rf"(?:to|jadi|menjadi|ke|=|:)\s*(?P<topic>.+)$", text, re.I | re.S)
    if not m:
        m = re.search(
            rf"\b(?:set|ganti|ubah|change)\s+(?:the\s+)?(?:channel\s+)?(?:{ch}|it|this|that)?\s*"
            rf"(?:topic|topik)\s*(?:to|jadi|menjadi|ke|=|:)\s*(?P<topic>.+)$", text, re.I | re.S)
    if not m:
        m = re.search(
            rf"\b(?:with\s+)?(?:topic|topik)\b(?:\s+(?:(?:of|untuk|dari)\s+)?{ch})?\s*"
            rf"[\"\u201c'](?P<topic>[^\"\u201d']+)[\"\u201d']", text, re.I | re.S)
    if not m:
        m = re.search(
            rf"\b(?:with\s+(?:the\s+)?|set\s+(?:the\s+)?|change\s+(?:the\s+)?)"
            rf"(?:topic|topik)\b(?:\s+(?:(?:of|untuk|dari)\s+)?{ch})?\s+"
            rf"(?P<topic>.+?)(?=\s+(?:and|dan)\s+(?:slowmode|nsfw|read|only|make|set|hide|"
            rf"allow|private|public|rename)\b|$)", text, re.I | re.S)
    if m:
        topic = m.group("topic").strip().strip("\"'\u201c\u201d\u2018\u2019").strip().rstrip(".")
        if topic:
            settings["topic"] = topic[:1024]
            spans.append((m.start(), m.end()))

    # Slowmode.
    m = re.search(
        rf"\bslow\s?mode\b(?:\s+(?:(?:of|untuk|dari|on|di)\s+)?{ch})?\s*"
        rf"(?:to|jadi|menjadi|ke|at|=|:)?\s*(?P<num>\d+)\s*"
        rf"(?P<unit>s|secs?|seconds?|detik|m|mins?|minutes?|menit|h|hours?|jam)?\b",
        text, re.I)
    if m:
        num = int(m.group("num"))
        unit = (m.group("unit") or "s").lower()
        if unit.startswith(("m", "menit")):
            num *= 60
        elif unit.startswith(("h", "jam")):
            num *= 3600
        settings["slowmode"] = max(0, min(num, 21600))
        spans.append((m.start(), m.end()))

    # NSFW.
    neg = re.search(
        r"\b(?:not|no\s+longer|remove|disable|unmark|without|tanpa|matikan|hapus)\s*"
        r"(?:the\s+)?(?:nsfw|age[-\s]?restricted)\b|"
        r"\b(?:make|set|mark|jadikan|turn)\s+(?:it\s+)?(?:sfw|safe\s+for\s+work)\b|"
        r"\bsfw\b", text, re.I)
    pos = re.search(r"\b(?:nsfw|age[-\s]?restricted)\b", text, re.I)
    if pos and not neg:
        settings["nsfw"] = True
        spans.append((pos.start(), pos.end()))
    elif neg and (pos or re.search(r"\bsfw\b", neg.group(0), re.I)):
        settings["nsfw"] = False
        spans.append((neg.start(), neg.end()))

    # Rename.
    m = re.search(
        rf"\b(?:rename|ganti\s+nama|ubah\s+nama)\b\s*(?:(?:the\s+)?(?:channel|kanal|saluran)\s+)?"
        rf"(?:{ch}\s*)?(?:(?:to|jadi|menjadi|ke)\s+)?(?P<name>.+)$", text, re.I | re.S)
    if not m:
        m = re.search(
            rf"\bchange\s+(?:the\s+)?(?:channel\s+)?name\b\s*(?:of\s+)?(?:{ch}\s*)?"
            rf"to\s+(?P<name>.+)$", text, re.I | re.S)
    if m:
        name = _clean_name(m.group("name"))
        if name:
            settings["name"] = _normalize_channel_name(name)
            spans.append((m.start(), m.end()))

    # Move to a category.
    m = re.search(
        rf"\b(?:move|pindah(?:kan)?|masuk(?:kan)?)\s+(?:(?:the\s+)?(?:channel|kanal|saluran)\s+)?"
        rf"{ch}\s+(?:to|into|ke)\s+(?:the\s+)?(?:category|kategori)\s*(?P<cat>.+)$",
        text, re.I | re.S)
    if m:
        cat = _clean_name(m.group("cat"))
        if cat:
            settings["category"] = cat[:100]
            spans.append((m.start(), m.end()))

    return settings, spans


def _remove_spans(text: str, spans) -> str:
    if not spans:
        return text
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out = []
    pos = 0
    for a, b in merged:
        if a > pos:
            out.append(text[pos:a])
        out.append(" ")
        pos = max(pos, b)
    out.append(text[pos:])
    return "".join(out)


def parse_channel_setup(text: str):
    """Detect a request to create a category and/or channels. Return a dict or None."""
    t = (text or "").strip()
    t = _POLITE_PREFIX_RE.sub("", t).strip()
    t = _TRAILING_POLITE_RE.sub("", t).strip()
    t = _INSIDE_IT_RE.sub(" ", t)
    # A vague goal ("so members can chat and share work") is not a literal name.
    # Let the AI planner handle it instead of creating a badly named category.
    if _GOAL_HINT_RE.search(t):
        return None
    # A requested format is handled by the AI planner for best results.
    fmt, fmt_spans = _extract_format(t)
    if fmt_spans:
        t = _remove_spans(t, fmt_spans).strip()
    if _GOAL_HINT_RE.search(t):
        return None
    # "in <category id> create a channel #x" -> "create a channel #x in category <#id>".
    lead = _LEADING_CATEGORY_ID_RE.match(t)
    if lead:
        lcid = lead.group(1) or lead.group(2)
        t = lead.group(3).strip() + f" in category <#{lcid}>"
    if not re.match(
        r"^(?:create|make|add|new|buat|bikin|buatkan|bikinkan|tambah|tambahkan)\b\s*.+$",
        t, re.I | re.S,
    ):
        return None

    settings, setting_spans = _extract_settings(t)
    policy, policy_spans = _extract_policy(t)
    # Rename only makes sense for existing channels.
    settings.pop("name", None)
    t = _remove_spans(t, setting_spans + policy_spans).strip()
    m = re.match(
        r"^(?:create|make|add|new|buat|bikin|buatkan|bikinkan|tambah|tambahkan)\b\s*(.+)$",
        t, re.I | re.S,
    )
    if not m:
        return None
    rest = m.group(1).strip()

    # Category: "create category Events" or "create category Events with channels a, b".
    cm = re.match(r"^(?:(?:a|an|the|new|baru)\s+)*(?:categories|category|kategori)\b\s*(.*)$",
                  rest, re.I | re.S)
    if cm:
        tail = re.sub(r"^(?:baru|new)(?:\s+|$)", "", cm.group(1).strip(), flags=re.I).strip()
        tail = _NAME_INTRO_RE.sub("", tail).strip()
        split = _CHANNEL_MARKER_RE.search(tail)
        if split:
            cat_name = _clean_name(tail[:split.start()])
            ch_part = tail[split.end():]
        else:
            cat_name = _clean_name(tail)
            ch_part = ""
        if not cat_name:
            return None
        channels = []
        for name in _split_channel_names(ch_part):
            channels.append({"name": _normalize_channel_name(name), "raw": name,
                             "type": "voice" if re.search(r"\b(voice|suara)\b", ch_part, re.I) else "text"})
        return {"action": "both" if channels else "category",
                "category": cat_name[:100], "channels": channels,
                "policy": policy, "settings": settings, "format": fmt}

    # Channel: "create channel #info in category Events".
    chm = re.match(
        r"^(?:(?:a|an|the|new|baru|some|beberapa)\s+)*"
        r"(?:(text|teks|voice|suara)\s+)?(?:channels?|saluran|kanal)\b\s*(.*)$",
        rest, re.I | re.S,
    )
    if not chm:
        return None
    ctype = "voice" if (chm.group(1) or "").lower() in ("voice", "suara") else "text"
    tail = re.sub(r"^(?:baru|new)(?:\s+|$)", "", chm.group(2).strip(), flags=re.I).strip()
    cat_name = None
    id_m = _CATEGORY_ID_RE.search(tail)
    if id_m:
        cat_name = id_m.group(1) or id_m.group(2)
        tail = tail[:id_m.start()]
    else:
        cat_m = _CATEGORY_TARGET_RE.search(tail)
        if cat_m:
            raw_cat = cat_m.group(1).strip()
            ref = re.match(r"^(?:<#(\d+)>|(\d{15,25}))\b", raw_cat)
            if ref:
                cat_name = ref.group(1) or ref.group(2)
            else:
                cat_name = _clean_name(raw_cat)
            tail = tail[:cat_m.start()]
        else:
            cat_m = _CATEGORY_AFTER_RE.search(tail)
            if cat_m:
                cat_name = _clean_name(cat_m.group(1))
                tail = tail[:cat_m.start()]
    name_part = _NAME_INTRO_RE.sub("", tail.strip()).strip()
    channels = []
    for name in _split_channel_names(name_part):
        channels.append({"name": _normalize_channel_name(name), "raw": name, "type": ctype})
    if not channels and not cat_name:
        return None
    return {"action": "channel", "category": (cat_name[:100] if cat_name else None),
            "channels": channels, "policy": policy, "settings": settings, "format": fmt}


_IMPLICIT_CATEGORY_RE = re.compile(
    r"\b(?:in|into|inside|under|to|di\s+dalam|didalam|di|ke|dalam)\s+"
    r"(?:it|there|sana|situ|kategori\s+(?:itu|tersebut|tadi|baru\s+itu))\b"
    r"|\b(?:in|into|inside|under|to)\s+"
    r"(?:that\s+category|the\s+new\s+category|the\s+category|this\s+category)(?!\s+[A-Za-z])"
    r"|\b(?:di\s+dalamnya|didalamnya|di\s+sana|di\s+situ)\b",
    re.I,
)


def parse_category_followup(text: str):
    """Detect "make #general in it": create a channel in the recent category. Return dict or None."""
    t = (text or "").strip()
    t = _POLITE_PREFIX_RE.sub("", t).strip()
    t = _TRAILING_POLITE_RE.sub("", t).strip()
    if not t:
        return None
    if _GOAL_HINT_RE.search(t):
        return None
    implicit = _IMPLICIT_CATEGORY_RE.search(t)
    if not implicit:
        return None

    settings, setting_spans = _extract_settings(t)
    policy, policy_spans = _extract_policy(t)
    settings.pop("name", None)
    cleaned = _remove_spans(
        t, setting_spans + policy_spans + [(implicit.start(), implicit.end())]
    ).strip()
    m = re.match(
        r"^(?:(?:create|make|add|put|new|buat|bikin|buatkan|bikinkan|tambah|tambahkan)\b\s*)?(.+)$",
        cleaned, re.I | re.S,
    )
    if not m:
        return None
    rest = m.group(1).strip()
    if not rest:
        return None

    ctype = "text"
    chm = re.match(
        r"^(?:(?:a|an|the|new|baru|some|beberapa)\s+)*"
        r"(?:(text|teks|voice|suara)\s+)?(?:channels?|saluran|kanal)\b\s*(.*)$",
        rest, re.I | re.S,
    )
    if chm:
        ctype = "voice" if (chm.group(1) or "").lower() in ("voice", "suara") else "text"
        tail = re.sub(r"^(?:baru|new)(?:\s+|$)", "", chm.group(2).strip(), flags=re.I).strip()
        # Indonesian puts the type after the word channel: "channel suara #meeting".
        post = re.match(r"^(text|teks|voice|suara)\b\s*", tail, re.I)
        if post:
            ctype = "voice" if post.group(1).lower() in ("voice", "suara") else "text"
            tail = tail[post.end():].strip()
        tail = _NAME_INTRO_RE.sub("", tail).strip()
    else:
        # Without the word channel, require a #name so normal chat is not caught.
        if not re.match(r"^(?:named\s+|called\s+|bernama\s+|namanya\s+)?#[\w-]+", rest, re.I):
            return None
        tail = _NAME_INTRO_RE.sub("", rest).strip()

    channels = []
    for name in _split_channel_names(tail):
        nm = _clean_name(name)
        if nm:
            channels.append({"name": _normalize_channel_name(nm), "raw": nm, "type": ctype})
    if not channels:
        return None
    if re.search(r"\b(?:voice|suara)\b", rest, re.I):
        for ch in channels:
            ch["type"] = "voice"
    return {"action": "channel", "category": None, "channels": channels,
            "policy": policy, "settings": settings}


def parse_channel_edit(text: str):
    """Detect a request to change an existing channel. Return a dict or None."""
    t = (text or "").strip()
    t = _POLITE_PREFIX_RE.sub("", t).strip()
    t = _TRAILING_POLITE_RE.sub("", t).strip()
    if not t:
        return None
    # A request that starts with a create verb and names a category/channel is creation.
    if re.match(
        r"^(?:create|make|add|new|buat|bikin|buatkan|bikinkan|tambah|tambahkan)\s+"
        r"(?:(?:a|an|the|new|baru|some|beberapa)\s+)*(?:(?:text|teks|voice|suara)\s+)?"
        r"(?:channels?|saluran|kanal|categories|category|kategori)\b",
        t, re.I,
    ):
        return None

    settings, _ = _extract_settings(t)
    policy, _ = _extract_policy(t)
    if not settings and not _policy_has_changes(policy):
        return None

    target = None
    m = re.search(r"<#(\d+)>", t)
    if m:
        target = ("id", m.group(1))
    else:
        m = re.search(r"#([A-Za-z0-9_\-]+)", t)
        if m:
            target = ("name", m.group(1))
        elif re.search(r"\b(?:this\s+channel|channel\s+ini|here|disini|di\s+sini)\b", t, re.I):
            target = ("here", None)
    if target is None:
        # A follow-up such as "make it private" or "set the topic to X"
        # uses the channel from the recent channel context.
        target = ("last", None)
    return {"target": target, "policy": policy, "settings": settings}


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

    image_url = None
    im = _IMAGE_URL_RE.search(tail)
    if im:
        image_url = im.group(1).rstrip(".,)")
        tail = (tail[:im.start()] + " " + tail[im.end():]).strip()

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
        "image_url": image_url,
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


def _resolve_role(guild: discord.Guild, token: str):
    """Find a guild role from a mention, @name or plain name."""
    t = (token or "").strip()
    if t.lower() in ("@everyone", "@here", "everyone", "semua"):
        return guild.default_role
    m = re.fullmatch(r"<@&(\d+)>", t)
    if m:
        return guild.get_role(int(m.group(1)))
    t = t.strip("@").strip()
    if t.startswith("[") and t.endswith("]"):
        t = t[1:-1].strip()
    t = t.strip("\"'\u201c\u201d\u2018\u2019").strip()
    if not t:
        return None
    low = t.lower()
    for role in guild.roles:
        if role.name.lower() == low:
            return role

    def norm(s: str) -> str:
        return re.sub(r"[\s_\-]+", "", s.lower())

    for role in guild.roles:
        if norm(role.name) == norm(t):
            return role
    return None


def _compile_overwrites(policy: dict) -> dict:
    """Turn a parsed policy into {role token: {allow, deny}} permission sets."""
    out = {}

    def add(token, allow=(), deny=()):
        entry = out.setdefault(token, {"allow": set(), "deny": set()})
        entry["allow"].update(allow)
        entry["deny"].update(deny)

    everyone = "@everyone"
    if policy.get("private"):
        add(everyone, deny=["view_channel"])
    if policy.get("public"):
        add(everyone, allow=["view_channel"])
        out[everyone]["deny"].discard("view_channel")
    if policy.get("read_only"):
        add(everyone, deny=["send_messages"])
    if policy.get("secure"):
        add(everyone, deny=["view_channel"])
        for token in policy["secure"]:
            perms = ["view_channel", "read_message_history"]
            if not policy.get("read_only"):
                perms.append("send_messages")
            add(token, allow=perms)
    if policy.get("send_only"):
        add(everyone, deny=["send_messages"])
        for token in policy["send_only"]:
            add(token, allow=["view_channel", "read_message_history", "send_messages"])
    for token, perms in (policy.get("allow") or {}).items():
        add(token, allow=perms)
    for token, perms in (policy.get("deny") or {}).items():
        add(token, deny=perms)
    return out


async def _apply_policy(channel, guild: discord.Guild, policy: dict, author) -> tuple[list[str], list[str]]:
    """Set role overwrites on a channel from a parsed policy. Return (applied, failed)."""
    applied = []
    failed = []
    if not _policy_has_changes(policy or {}):
        return applied, failed
    for token, perms in _compile_overwrites(policy).items():
        role = _resolve_role(guild, token)
        if role is None:
            failed.append(f"role `{token}` not found")
            continue
        try:
            overwrite = channel.overwrites_for(role)
            for perm in perms["allow"]:
                setattr(overwrite, perm, True)
            for perm in perms["deny"]:
                setattr(overwrite, perm, False)
            await channel.set_permissions(role, overwrite=overwrite, reason=f"Requested by {author}")
            applied.append(role.mention)
        except discord.Forbidden:
            failed.append(f"{role.name} (no permission)")
        except discord.HTTPException as e:
            failed.append(f"{role.name} (`{e}`)")
    return applied, failed


async def _apply_settings(channel, guild: discord.Guild, settings: dict, author) -> tuple[list[str], list[str]]:
    """Edit channel settings (topic, slowmode, nsfw, name, category). Return (notes, failed)."""
    notes = []
    failed = []
    if not settings:
        return notes, failed
    edit_kwargs = {}
    if "name" in settings:
        edit_kwargs["name"] = _normalize_channel_name(settings["name"])
    if "topic" in settings:
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            edit_kwargs["topic"] = settings["topic"][:1024]
        else:
            failed.append("topic (not a text channel)")
    if "slowmode" in settings:
        if isinstance(channel, discord.TextChannel):
            edit_kwargs["slowmode"] = settings["slowmode"]
        else:
            failed.append("slowmode (not a text channel)")
    if "nsfw" in settings:
        if isinstance(channel, discord.TextChannel):
            edit_kwargs["nsfw"] = settings["nsfw"]
        else:
            failed.append("nsfw (not a text channel)")
    if settings.get("category"):
        cat_name = settings["category"]
        cat = discord.utils.find(
            lambda c: isinstance(c, discord.CategoryChannel) and c.name.lower() == cat_name.lower(),
            guild.categories,
        )
        if cat is None:
            try:
                cat = await guild.create_category(cat_name, reason=f"Requested by {author}")
                notes.append(f"Created category **{cat.name}**.")
            except discord.Forbidden:
                failed.append(f"category **{cat_name}** (no permission)")
            except discord.HTTPException as e:
                failed.append(f"category **{cat_name}** (`{e}`)")
        if cat is not None:
            edit_kwargs["category"] = cat
    if edit_kwargs:
        try:
            await channel.edit(reason=f"Requested by {author}", **edit_kwargs)
            if "name" in edit_kwargs:
                notes.append(f"Renamed the channel to **{edit_kwargs['name']}**.")
            if "topic" in edit_kwargs:
                notes.append(f"Set the topic to {settings['topic']!r}.")
            if "slowmode" in edit_kwargs:
                notes.append(f"Set slowmode to **{edit_kwargs['slowmode']}s**.")
            if "nsfw" in edit_kwargs:
                notes.append("Marked the channel as NSFW." if edit_kwargs["nsfw"]
                             else "Removed the NSFW mark.")
            if "category" in edit_kwargs:
                notes.append(f"Moved the channel to category **{edit_kwargs['category'].name}**.")
        except discord.Forbidden:
            failed.append("channel settings (no permission)")
        except discord.HTTPException as e:
            failed.append(f"channel settings (`{e}`)")
    return notes, failed


async def _handle_channel_setup(message: discord.Message, parsed: dict, preset_category=None) -> bool:
    """Create a category and/or channels as the moderator asked in plain language."""
    guild = message.guild

    def reply(text: str):
        return message.reply(text, allowed_mentions=discord.AllowedMentions.none())

    me = guild.me
    if me is None or not me.guild_permissions.manage_channels:
        await reply("I need the Manage Channels permission to make categories and channels.")
        return True

    notes = []
    failed = []
    category = preset_category
    cat_created = False
    cat_name = parsed.get("category") if category is None else None
    if cat_name:
        existing = None
        if cat_name.isdigit():
            found = guild.get_channel(int(cat_name))
            if isinstance(found, discord.CategoryChannel):
                existing = found
        if existing is None:
            existing = discord.utils.find(
                lambda c: isinstance(c, discord.CategoryChannel) and c.name.lower() == cat_name.lower(),
                guild.categories,
            )
        if existing:
            category = existing
            notes.append(f"Category **{existing.name}** already exists, so I used it.")
        else:
            try:
                category = await guild.create_category(
                    cat_name, reason=f"Requested by {message.author}")
                cat_created = True
                notes.append(f"Created category **{category.name}**.")
            except discord.Forbidden:
                await reply("I could not create the category: missing permission.")
                return True
            except discord.HTTPException as e:
                await reply(f"I could not create the category: `{e}`")
                return True
    if category is not None:
        _remember_category(message, category)
        # "make a private category" sets permissions on the category itself.
        # For "create a private channel in <category>" the policy is for the channel.
        if parsed.get("action") == "category" or cat_created:
            cat_applied, cat_failed = await _apply_policy(
                category, guild, parsed.get("policy") or {}, message.author)
            if cat_applied:
                notes.append(f"Updated permissions in **{category.name}** for {', '.join(cat_applied)}.")
            failed.extend(cat_failed)

    made = []
    fmt = parsed.get("format")
    for ch in parsed.get("channels") or []:
        base_name = ch.get("raw") or ch["name"]
        name = ch["name"]
        # Apply a requested name format, unless the name is already formatted.
        if fmt and "┃" not in str(base_name) and "[" not in str(base_name):
            name = _apply_name_format(base_name, fmt)
        name = _normalize_channel_name(name)
        ch_type = ch.get("type", "text")
        existing = discord.utils.find(
            lambda c: getattr(c, "name", "").lower() == name.lower()
            and getattr(c, "category_id", None) == (category.id if category else None),
            guild.channels,
        )
        if existing is not None:
            notes.append(f"Channel {existing.mention} already exists there.")
            continue
        kwargs = {"category": category, "reason": f"Requested by {message.author}"}
        try:
            if ch_type == "voice":
                created = await guild.create_voice_channel(name, **kwargs)
            else:
                created = await guild.create_text_channel(name, **kwargs)
            made.append(created)
        except discord.Forbidden:
            failed.append(f"{name} (no permission)")
        except discord.HTTPException as e:
            failed.append(f"{name} (`{e}`)")

    if made:
        where = f" in **{category.name}**" if category else ""
        notes.append(f"Created {', '.join(c.mention for c in made)}{where}.")
        policy = parsed.get("policy") or {}
        settings = parsed.get("settings") or {}
        for created in made:
            applied, perm_failed = await _apply_policy(created, guild, policy, message.author)
            if applied:
                notes.append(f"Set permissions on {created.mention} for {', '.join(applied)}.")
            failed.extend(perm_failed)
            if settings:
                s_notes, s_failed = await _apply_settings(created, guild, settings, message.author)
                notes.extend(s_notes)
                failed.extend(s_failed)
            _remember_channel(message, created)
    if failed:
        notes.append("Failed: " + "; ".join(failed))
    await reply("\n".join(notes) or "Nothing was created.")
    return True


async def _resolve_edit_target(message: discord.Message, target):
    kind, value = target
    guild = message.guild
    if kind == "here":
        return message.channel
    if kind == "id":
        channel = guild.get_channel_or_thread(int(value))
        if channel is None:
            try:
                channel = await guild.fetch_channel(int(value))
            except Exception:
                channel = None
        return channel
    low = value.lower()
    for channel in list(guild.channels):
        if getattr(channel, "name", "").lower() == low:
            return channel
    return None


async def _handle_channel_edit(message: discord.Message, parsed: dict, preset_channel=None) -> bool:
    """Change permissions or settings on an existing channel."""
    guild = message.guild

    def reply(text: str):
        return message.reply(text, allowed_mentions=discord.AllowedMentions.none())

    me = guild.me
    if me is None or not me.guild_permissions.manage_channels:
        await reply("I need the Manage Channels permission to edit channels.")
        return True

    channel = preset_channel
    if channel is None:
        channel = await _resolve_edit_target(message, parsed["target"])
    if channel is None:
        await reply("I could not find that channel.")
        return True

    notes = []
    failed = []
    applied, perm_failed = await _apply_policy(channel, guild, parsed.get("policy") or {},
                                                  message.author)
    if applied:
        notes.append(f"Updated permissions in {channel.mention} for {', '.join(applied)}.")
    failed.extend(perm_failed)
    is_category = isinstance(channel, discord.CategoryChannel)
    if is_category:
        # Categories only support permissions; report settings that do not apply.
        settings = parsed.get("settings") or {}
        ignored = [k for k in settings if k != "name"]
        if ignored:
            failed.append("settings (only channels support topic, slowmode and nsfw)")
    else:
        setting_notes, setting_failed = await _apply_settings(channel, guild,
                                                               parsed.get("settings") or {},
                                                               message.author)
        notes.extend(setting_notes)
        failed.extend(setting_failed)
        if applied or setting_notes:
            _remember_channel(message, channel)
    if is_category and applied:
        _remember_category(message, channel)
    if failed:
        notes.append("Failed: " + "; ".join(failed))
    await reply("\n".join(notes) or "Nothing was changed.")
    return True


def _is_channel_intent(text: str) -> bool:
    """True when a message is about making or changing categories/channels."""
    low = (text or "").lower()
    if not re.search(r"\b(channels?|saluran|kanal|categories?|kategori)\b", low):
        return False
    if re.search(
        r"\b(create|make|add|new|buat|bikin|tambah|edit|ubah|atur|set|private|public|"
        r"privat|publik|voice|suara|text|teks|format|berapa)\b", low):
        return True
    if _GOAL_HINT_RE.search(low):
        return True
    return False


def _extract_json_object(text: str):
    """Pull the first JSON object out of an AI reply."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except (json.JSONDecodeError, ValueError):
        return None


async def _plan_channel_actions(text: str, guild: discord.Guild):
    """Ask the AI to turn a vague goal into a list of channel/category actions.

    Returns (thought, operations) or None. Each operation is
    {"kind": "setup"|"edit", "parsed": {...}}.
    """
    try:
        import chat
    except Exception:
        return None
    if not getattr(chat, "AI_ENABLED", False):
        return None

    cats = ", ".join(c.name for c in getattr(guild, "categories", [])[:20])
    chs = ", ".join(f"#{c.name}" for c in getattr(guild, "text_channels", [])[:30])
    system = (
        "You are a planner for a Discord server bot. Turn a moderator's "
        "natural-language goal into a JSON plan for creating or editing "
        "categories and channels. Understand the meaning; do not copy the "
        "request word for word.\n\n"
        "Available operations:\n"
        "1. setup: create a category and/or channels. parsed fields: "
        'action ("category", "channel", or "both"), category (name, id, or null), '
        'channels (list of {"name": "final Discord name (may include emoji and ┃)", '
        '"raw": "base name without format", "type": "text" or "voice"}), '
        'policy ({"private": bool, "public": bool, "roles": [role names or "@everyone"], '
        '"allow": bool, "secure": [role names], "deny": {}}), settings ({}), '
        'format (template string or null).\n'
        "2. edit: change an existing channel or category. parsed fields: "
        'target (["last", null] or ["here", null] or ["id", "123"] or ["name", "channel"]), '
        "policy, settings.\n\n"
        "Rules:\n"
        "- Infer sensible names. A request about members chatting and sharing work "
        'usually becomes a public category named "General" with #general and #showcase.\n'
        "- Add a voice channel only when the request clearly asks for voice or calls.\n"
        "- Reuse an existing category or channel when it fits; otherwise create new.\n"
        "- Discord names use lowercase letters, numbers, hyphens, emoji and ┃.\n"
        "- If the request asks for a format such as [emoji]┃[name], apply it to every "
        "channel name, choosing a fitting emoji for [emoji].\n"
        "- If the request asks for many channels, create all of them (up to 20).\n"
        "- If only a count is given, generate clear themed or numbered channel names.\n"
        "- Keep the plan focused: at most one category and up to 20 channels.\n"
        "- Output ONLY valid JSON, no markdown: "
        '{"thought": "short plan in the user\'s language", "operations": [{"kind": "setup", "parsed": {...}}]}.\n'
        "- If the request is not about categories or channels, return "
        '{"thought": "not applicable", "operations": []}.'
    )
    user_prompt = (
        f"Existing categories: {cats or '(none)'}\n"
        f"Existing channels: {chs or '(none)'}\n"
        f"Request: {text}"
    )
    try:
        reply = await chat._ai_request(system, [{"role": "user", "content": user_prompt}])
    except Exception as e:
        print(f"Channel planner AI failed: {e}")
        return None
    data = _extract_json_object(reply or "")
    if not isinstance(data, dict):
        return None
    ops_raw = data.get("operations")
    if not isinstance(ops_raw, list):
        return None
    ops = []
    for item in ops_raw:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        parsed = item.get("parsed")
        if kind == "setup" and isinstance(parsed, dict):
            parsed.setdefault("action", "both" if parsed.get("channels") else "category")
            if parsed.get("action") not in ("category", "channel", "both"):
                parsed["action"] = "both" if parsed.get("channels") else "category"
            if not isinstance(parsed.get("channels"), list):
                parsed["channels"] = []
            norm_channels = []
            for ch in parsed["channels"]:
                if not isinstance(ch, dict):
                    continue
                name = ch.get("name")
                if not isinstance(name, str) or not name.strip():
                    continue
                ctype = str(ch.get("type") or "text").lower()
                if ctype not in ("text", "voice"):
                    ctype = "text"
                raw = ch.get("raw")
                if not isinstance(raw, str) or not raw.strip():
                    raw = name
                norm_channels.append({"name": name.strip(), "raw": raw.strip(), "type": ctype})
            parsed["channels"] = norm_channels[:20]
            if not isinstance(parsed.get("policy"), dict):
                parsed["policy"] = {}
            if not isinstance(parsed.get("settings"), dict):
                parsed["settings"] = {}
            if parsed.get("category") is not None and not isinstance(parsed.get("category"), str):
                parsed["category"] = str(parsed.get("category"))
            if parsed.get("format") is not None and not isinstance(parsed.get("format"), str):
                parsed["format"] = str(parsed.get("format"))
            ops.append({"kind": "setup", "parsed": parsed})
        elif kind == "edit" and isinstance(parsed, dict):
            target = parsed.get("target")
            if isinstance(target, list) and len(target) == 2:
                parsed["target"] = (target[0], target[1])
            elif not isinstance(target, tuple):
                parsed["target"] = ("last", None)
            if not isinstance(parsed.get("policy"), dict):
                parsed["policy"] = {}
            if not isinstance(parsed.get("settings"), dict):
                parsed["settings"] = {}
            ops.append({"kind": "edit", "parsed": parsed})
    if not ops:
        return None
    thought = str(data.get("thought") or "").strip()
    return thought, ops


def _format_fallback_setup(text: str, fmt: str) -> dict | None:
    """Build a small offline plan for a format-only channel request."""
    if not fmt:
        return None
    count = 1
    m = re.search(r"\b(\d+)\s*(?:channels?|saluran|kanal)\b", text or "", re.I)
    if m:
        try:
            count = max(1, min(int(m.group(1)), 20))
        except ValueError:
            count = 1
    ctype = "voice" if re.search(r"\b(voice|suara)\b", text or "", re.I) else "text"
    if count == 1:
        bases = ["general"]
    else:
        bases = [f"channel-{i}" for i in range(1, count + 1)]
    channels = [{"name": base, "raw": base, "type": ctype} for base in bases]
    return {"action": "channel", "category": None, "channels": channels,
            "policy": {}, "settings": {}, "format": fmt}


async def try_handle_action(message: discord.Message, text: str) -> bool:
    """Run a natural-language moderator task. Return True if the message was handled."""
    # Create a channel in the recent category: "make a channel named #staff in it".
    # Checked before setup so the channel lands in the recent category, not at the top level.
    followup = parse_category_followup(text)
    if followup is not None:
        recalled_category = _recall_category(message)
        if recalled_category is None:
            return False
        if not can_manage_channels(message.author):
            await message.reply(
                "Only moderators with the Manage Channels permission can ask me to do that.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        return await _handle_channel_setup(message, followup, preset_category=recalled_category)

    # Create a category and/or channels.
    setup = parse_channel_setup(text)
    if setup is not None:
        if not can_manage_channels(message.author):
            await message.reply(
                "Only moderators with the Manage Channels permission can ask me to do that.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        return await _handle_channel_setup(message, setup)

    # Edit an existing channel (or category): permissions and settings.
    edit = parse_channel_edit(text)
    if edit is not None:
        recalled = None
        if edit["target"][0] == "last":
            # Follow-up: use the moderator's recent channel, then recent category.
            recalled = _recall_channel(message) or _recall_category(message)
            if recalled is None:
                return False
        if not can_manage_channels(message.author):
            await message.reply(
                "Only moderators with the Manage Channels permission can ask me to do that.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        return await _handle_channel_edit(message, edit, preset_channel=recalled)

    # Understand a vague goal about categories/channels with an AI planner.
    if _is_channel_intent(text):
        if not can_manage_channels(message.author):
            await message.reply(
                "Only moderators with the Manage Channels permission can ask me to do that.",
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return True
        planned = await _plan_channel_actions(text, message.guild)
        if planned is not None:
            thought, ops = planned
            if thought:
                await message.reply(
                    f"Rencana saya: {thought}",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            for op in ops:
                parsed = op["parsed"]
                if op["kind"] == "setup":
                    await _handle_channel_setup(message, parsed)
                elif op["kind"] == "edit":
                    recalled = None
                    target = parsed.get("target", ("last", None))
                    if isinstance(target, tuple) and target and target[0] == "last":
                        recalled = _recall_channel(message) or _recall_category(message)
                    await _handle_channel_edit(message, parsed, preset_channel=recalled)
            return True
        # Offline fallback for format-only prompts when AI is unavailable.
        fmt, _ = _extract_format(text)
        if fmt is not None:
            fallback = _format_fallback_setup(text, fmt)
            if fallback is not None:
                await message.reply(
                    "AI tidak tersedia, jadi saya membuat channel dengan format yang diminta.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return await _handle_channel_setup(message, fallback)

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

    sources = [(action["image_url"], "")] if action["image_url"] else await message_images(message)
    image_data = []
    for url, filename in sources[:MAX_IMAGES]:
        got = await fetch_image(url, filename)
        if got:
            image_data.append(got)
    image_failed = bool(sources) and not image_data

    sent = []
    failed = []
    for channel in channels:
        files = [discord.File(io.BytesIO(raw), filename=name) for raw, name in image_data]
        try:
            if action["kind"] == "embed":
                embed = discord.Embed(
                    title=action["title"],
                    description=action["content"],
                    color=0x5865F2,
                )
                if files:
                    embed.set_image(url=f"attachment://{files[0].filename}")
                await channel.send(embed=embed, files=files)
            else:
                parts = _split_text(action["content"])
                for i, part in enumerate(parts):
                    if i == 0 and files:
                        await channel.send(part, files=files, allowed_mentions=discord.AllowedMentions.none())
                    else:
                        await channel.send(part, allowed_mentions=discord.AllowedMentions.none())
            sent.append(channel.mention)
        except discord.Forbidden:
            failed.append(f"{channel.mention} (no permission)")
        except discord.HTTPException as e:
            failed.append(f"{channel.mention} (`{e}`)")

    notes = []
    if sent:
        kind = "embed" if action["kind"] == "embed" else "message"
        if image_data:
            kind += " with image"
        notes.append(f"Sent the {kind} to {', '.join(sent)}.")
    if image_failed:
        notes.append("The image could not be loaded. Use a PNG, JPEG, GIF or WebP image.")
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
