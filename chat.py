"""Conversational layer for the bot.

Semantics:
- Understands English and Indonesian input. The AI chat replies in the member's language.
- Typo tolerant (fuzzy keyword matching for common misspellings).
- Remembers short-lived context (rock-paper-scissors, truth-or-dare turns).
- Only mentions member-safe features. Staff commands are never listed.
"""
import ast
import base64
import json
import operator
import os
import re
import html as _htmlmod
import asyncio
import random
import shutil
import sqlite3
import tempfile
import time
import uuid as _uuid
import string
import secrets
from urllib.parse import unquote
import aiohttp
import discord

from emojis import GREETINGS_EMOJI, SLEEPY_EMOJI, SHOCKED_EMOJI
from market import DB_NAME
import training_data
from actions import try_handle_action

BOT_NAME = "RaDS"
COOLDOWN_SECONDS = 3
AI_AUTO_REPLY = os.getenv("AI_AUTO_REPLY", "0").strip().lower() in ("1", "true", "yes", "on")


def _env_number(name: str, default, cast):
    try:
        return cast(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


# Auto-reply only replies to some messages, not all of them.
AI_AUTO_REPLY_COOLDOWN = max(0, _env_number("AI_AUTO_REPLY_COOLDOWN", 60, int))
AI_AUTO_REPLY_CHANCE = max(0.0, min(1.0, _env_number("AI_AUTO_REPLY_CHANCE", 0.25, float)))
AI_AUTO_REPLY_CHAT_WINDOW = max(0, _env_number("AI_AUTO_REPLY_CHAT_WINDOW", 20, int))
GIPHY_API_KEY = os.getenv("GIPHY_API_KEY", "").strip()
GIPHY_ENABLED = bool(GIPHY_API_KEY)
_GIF_CACHE_TTL_SECONDS = 3600
_GIF_CACHE_MAX = 500
_HISTORY_TTL_SECONDS = 1800
_MAX_TRACK_KEYS = 5000
_MAX_CHANNEL_ACTIVITY = 50
_PRUNE_INTERVAL = 60.0
_last_prune = 0.0
_last_reply: dict[int, float] = {}
_auto_reply_at: dict[int, int | float] = {}
_channel_activity: dict[int, list[tuple[int, float]]] = {}
_gif_cache: dict[str, tuple[str | None, float]] = {}
# Recent images per (channel, user) so a follow-up like "how do I fix it?" still has the
# picture. Kept in memory only. Worst case about 3 MB per entry, so the map stays small.
_IMAGE_CACHE_TTL_SECONDS = 900
_IMAGE_CACHE_MAX = 20
_image_cache: dict[tuple[int, int], tuple[float, list]] = {}


def _prune_chat_state(now: float | None = None):
    """Drop stale cooldowns, channel activity and chat history; cap all maps."""
    global _last_prune
    mono = time.monotonic() if now is None else now
    if (
        mono - _last_prune < _PRUNE_INTERVAL
        and max(
            len(_last_reply), len(_auto_reply_at), len(_channel_activity),
            len(_history), len(_gif_cache),
        ) <= _MAX_TRACK_KEYS
    ):
        return
    _last_prune = mono
    ttl = max(3600, AI_AUTO_REPLY_COOLDOWN, COOLDOWN_SECONDS, AI_COOLDOWN_SECONDS)
    for table in (_last_reply, _auto_reply_at, _ai_last):
        cutoff = mono - ttl
        for key in [k for k, v in table.items() if v < cutoff]:
            table.pop(key, None)
        if len(table) > _MAX_TRACK_KEYS:
            for key, _ in sorted(table.items(), key=lambda item: item[1])[:len(table) - _MAX_TRACK_KEYS]:
                table.pop(key, None)
    cutoff = mono - AI_AUTO_REPLY_CHAT_WINDOW
    for cid in list(_channel_activity):
        entries = [(uid, ts) for uid, ts in _channel_activity[cid] if ts >= cutoff]
        if entries:
            _channel_activity[cid] = entries[-_MAX_CHANNEL_ACTIVITY:]
        else:
            _channel_activity.pop(cid, None)
    if len(_channel_activity) > _MAX_TRACK_KEYS:
        newest = sorted(_channel_activity.items(), key=lambda item: item[1][-1][1] if item[1] else 0)
        for cid, _ in newest[:len(_channel_activity) - _MAX_TRACK_KEYS]:
            _channel_activity.pop(cid, None)
    wall_cutoff = time.time() - _HISTORY_TTL_SECONDS
    for key in list(_history):
        entries = [e for e in _history[key] if e[2] >= wall_cutoff][-12:]
        if entries:
            _history[key] = entries
        else:
            _history.pop(key, None)
    if len(_history) > _MAX_TRACK_KEYS:
        newest = sorted(_history.items(), key=lambda item: item[1][-1][2] if item[1] else 0)
        for key, _ in newest[:len(_history) - _MAX_TRACK_KEYS]:
            _history.pop(key, None)
    wall_now = time.time()
    for ikey in [k for k, v in _image_cache.items() if wall_now - v[0] > _IMAGE_CACHE_TTL_SECONDS]:
        _image_cache.pop(ikey, None)
    if len(_image_cache) > _IMAGE_CACHE_MAX:
        for ikey, _ in sorted(_image_cache.items(), key=lambda item: item[1][0])[:len(_image_cache) - _IMAGE_CACHE_MAX]:
            _image_cache.pop(ikey, None)
    for query in list(_gif_cache):
        if wall_now - _gif_cache[query][1] > _GIF_CACHE_TTL_SECONDS:
            _gif_cache.pop(query, None)
    if len(_gif_cache) > _GIF_CACHE_MAX:
        oldest = sorted(_gif_cache.items(), key=lambda item: item[1][1])
        for query, _ in oldest[:len(_gif_cache) - _GIF_CACHE_MAX]:
            _gif_cache.pop(query, None)


def auto_reply_enabled(guild_id: int | None) -> bool:
    """Per-server auto-reply switch. Unset means the AI_AUTO_REPLY env default."""
    if guild_id is not None:
        try:
            stored = get_text_setting(f"AI_AUTO_REPLY_{guild_id}", "")
        except Exception:
            stored = ""
        if stored in ("on", "off"):
            return stored == "on"
    return AI_AUTO_REPLY


def set_auto_reply_enabled(guild_id: int | None, enabled: bool):
    if guild_id is None:
        return
    set_text_setting(f"AI_AUTO_REPLY_{guild_id}", "on" if enabled else "off")


# ========== TEXT SETTINGS ==========

_CONFIG_TABLE_READY = False


def _ensure_config_table(conn):
    global _CONFIG_TABLE_READY
    if _CONFIG_TABLE_READY:
        return
    conn.execute("CREATE TABLE IF NOT EXISTS config_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    _CONFIG_TABLE_READY = True


def get_text_setting(key: str, default: str = "") -> str:
    with sqlite3.connect(DB_NAME) as conn:
        _ensure_config_table(conn)
        row = conn.execute("SELECT value FROM config_settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_text_setting(key: str, value: str):
    with sqlite3.connect(DB_NAME) as conn:
        _ensure_config_table(conn)
        conn.execute(
            "INSERT INTO config_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()


# ========== LANGUAGE ==========
# English-only mode. The bot still *understands* Indonesian input
# (see the bilingual regexes in _INTENT_DEFS), but it always replies in English.
def detect_lang(text: str) -> str:
    return "en"


def L(lang: str, en: str, id_: str) -> str:
    return id_ if lang == "id" else en


def pick(lang: str, en: list[str], id_: list[str]) -> str:
    return random.choice(id_ if lang == "id" else en)


# ========== FUZZY KEYWORD HELPERS ==========
# Common misspellings -> canonical word. Applied before regex matching.
_TYPO_MAP = {
    "helo": "hello", "hallo": "hello", "hii": "hi", "heyy": "hey", "hiya": "hi",
    "waht": "what", "whta": "what", "wat": "what", "whst": "what",
    "thnaks": "thanks", "tahnks": "thanks", "thx": "thanks", "tysm": "thanks",
    "plss": "please", "pls": "please", "pleas": "please",
    "gmn": "gimana", "gmana": "gimana", "gmna": "gimana",
    "apa kabr": "apa kabar", "kbr": "kabar",
    "skrg": "sekarang", "skrng": "sekarang",
}


def _normalize_typos(text: str) -> str:
    def replace(m):
        w = m.group(0).lower()
        return _TYPO_MAP.get(w, m.group(0))
    return re.sub(r"\b[a-zA-Z]{2,12}\b", replace, text)


# ========== RESPONSE BUILDERS ==========

def build_server_text(guild: discord.Guild) -> str:
    if guild.description:
        return guild.description
    return ("RoSchool is a discord server for people to learn, show, or sell their skills. "
            "This server cover pretty much skills such as Animation, Art, Modeling, Game Builder, UI/UX, "
            "Scripting, VFX, and SFX. We always keep the server friendly as possible. There's also event "
            "challenges that hosted every months. Making the server active and fun!")


def build_help_embed(lang: str = "en") -> discord.Embed:
    """Short card that points to /help, the single source of bot information."""
    embed = discord.Embed(
        title="Help",
        description=(
            "Run **`/help`** to see every command, feature and panel.\n"
            "You can also mention me and ask questions, for example "
            "`what is this server?`, `tell me a joke` or `roll a d20`."
        ),
        color=discord.Color.blue(),
    )
    return embed


# ========== GAME CONTEXT MEMORY ==========
# (user_id, channel_id) -> dict with lightweight per-game state.
_game_ctx: dict[tuple[int, int], dict] = {}


def _ctx(message) -> dict:
    key = (message.author.id, message.channel.id)
    return _game_ctx.setdefault(key, {})


# ========== INTENT HANDLERS ==========

def _name(message: discord.Message) -> str:
    return discord.utils.escape_markdown(message.author.display_name)


def h_server_info(bot, message, lang, text=""):
    return build_server_text(message.guild), None


def h_who(bot, message, lang, text=""):
    g = message.guild.name
    return (
        f"I'm {BOT_NAME}, the bot of {g}. I can chat, roll dice, rate things, "
        "run the marketplace and more. Run `/help` to see everything."
    ), None


def h_help(bot, message, lang, text=""):
    return "Run `/help` to see every command, feature and panel.", None


def h_market(bot, message, lang, text=""):
    return L(
        lang,
        "RaDS Marketplace guide:\n\n"
        "How it works\n"
        "- The marketplace connects members who sell services with members who buy or hire. Posting is free.\n"
        "- Every listing is reviewed by staff before it goes live.\n\n"
        "Post a listing\n"
        "1. Find the marketplace panel in the server and click Open Request. The form opens in your DMs (enable DMs from server members).\n"
        "2. Step 1 of 3: pick Sell Services or Buy or Hire.\n"
        "3. Step 2 of 3: pick 1 to 3 skills (e.g. Animator, Artist, Builder, Scripting, UI/UX, VFX, Modeler).\n"
        "4. Step 3 of 3: click Fill Details Form and enter Title, Description, Budget or rate, and optional Portfolio or contact link, then submit.\n"
        "5. You get a post ID. Staff reviews it: Accept publishes it to the right channel and DMs you; Deny sends you the reason by DM.\n"
        "- To stop midway: click Cancel or type abort in the DM. A DM session expires after 15 minutes.\n\n"
        "Manage your listings\n"
        "- /market mine: view your pending and live listings; Edit (live only), Renew, or Close.\n"
        "- /market search [skill] [listing_type] [keyword]: search up to 8 live listings, newest first.\n"
        "- On a live listing, press Contact Poster to DM the poster privately (30-minute cooldown per poster).\n\n"
        "Limits (defaults; staff can change in /settings > Marketplace Limits)\n"
        "- Cooldown: 24 hours between listings.\n"
        "- Max pending + live listings: 3 per member.\n"
        "- Listing lifetime: 14 days, with a reminder DM 2 days before expiry. Renew from /market mine.",
        "Panduan RaDS Marketplace:\n\n"
        "Cara kerja\n"
        "- Marketplace menghubungkan member yang menjual jasa dengan member yang membeli atau merekrut. Posting gratis.\n"
        "- Setiap listing direview staff sebelum tayang.\n\n"
        "Cara posting\n"
        "1. Cari panel marketplace di server lalu klik Open Request. Formulir terbuka di DM (aktifkan DM dari anggota server).\n"
        "2. Langkah 1 dari 3: pilih Sell Services atau Buy or Hire.\n"
        "3. Langkah 2 dari 3: pilih 1 sampai 3 skill (mis. Animator, Artist, Builder, Scripting, UI/UX, VFX, Modeler).\n"
        "4. Langkah 3 dari 3: klik Fill Details Form lalu isi Judul, Deskripsi, Budget atau rate, dan link Portfolio atau kontak (opsional), lalu submit.\n"
        "5. Kamu dapat ID posting. Staff mereview: Accept menerbitkan ke channel yang tepat dan DM kamu; Deny mengirim alasan lewat DM.\n"
        "- Berubah pikiran? Klik Cancel atau ketik abort di DM. Sesi DM kedaluwarsa setelah 15 menit.\n\n"
        "Kelola listing-mu\n"
        "- /market mine: lihat listing pending dan live; Edit (hanya yang live), Renew, atau Close.\n"
        "- /market search [skill] [listing_type] [keyword]: cari hingga 8 listing live, terbaru dulu.\n"
        "- Di listing live, tekan Contact Poster untuk DM poster secara privat (cooldown 30 menit per poster).\n\n"
        "Batasan (default; staff bisa ubah di /settings > Marketplace Limits)\n"
        "- Cooldown: 24 jam antar listing.\n"
        "- Maks pending + live listing: 3 per member.\n"
        "- Masa tayang listing: 14 hari, dengan pengingat DM 2 hari sebelum kedaluwarsa. Perpanjang dari /market mine.",
    ), None

def h_roles(bot, message, lang, text=""):
    return L(
        lang,
        "Look for the role picker panel in the server; it has a dropdown where you can choose (or remove) roles.",
        "Cari panel role picker di server; ada dropdown untuk memilih (atau melepas) role.",
    ), None


def h_members(bot, message, lang, text=""):
    n = message.guild.member_count
    return L(lang, f"We have {n:,} members here.", f"Kita punya {n:,} member di sini."), None


def h_owner(bot, message, lang, text=""):
    oid = message.guild.owner_id
    return L(lang, f"This server is owned by <@{oid}>.", f"Server ini dimiliki oleh <@{oid}>."), None


def h_ping(bot, message, lang, text=""):
    return f"Pong. Latency: {round(bot.latency * 1000)}ms", None


JOKES_EN = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "Why did the golfer wear two pairs of pants? Just in case he got a hole in one.",
    "Why did the game dev go broke? He lost all his cache.",
    "Why was the computer cold? It left its Windows open.",
    "Why did the bicycle fall over? Because it was two-tired.",
    "Why was the math book sad? It had too many problems.",
    "I told my computer I needed a break. It said: no problem, I'll go to sleep.",
]
JOKES_ID = [
    "Kenapa programmer susah move on? Soalnya masih ada bug di hatinya.",
    "Kenapa game dev jarang tidur? Karena lagi ngejar deadline sama bug yang nggak mau kalah.",
    "Apa bedanya kamu sama WiFi? WiFi bikin aku terhubung, kamu bikin aku buffering.",
    "Ada 10 jenis orang: yang ngerti biner, dan yang nggak.",
    "Kenapa matematikawan takut sama hutan? Karena banyak akar kuadrat.",
]


def h_joke(bot, message, lang, text=""):
    return pick(lang, JOKES_EN, JOKES_ID), None


def h_how_are_you(bot, message, lang, text=""):
    return pick(
        lang,
        ["I'm doing great, thanks for asking. How about you?", "All systems running smoothly. How are you?"],
        ["Baik banget, makasih udah nanya. Kamu gimana?", "Semua sistem aman. Kamu sendiri gimana?"],
    ), None


def h_thanks(bot, message, lang, text=""):
    return pick(
        lang,
        ["You're welcome.", "Anytime.", "Happy to help."],
        ["Sama-sama.", "Kapan aja.", "Senang bisa bantu."],
    ), None


def h_compliment(bot, message, lang, text=""):
    return pick(lang, ["Thank you.", "You're too kind."], ["Makasih banyak.", "Aduh, jadi malu."]), None


def h_bye(bot, message, lang, text=""):
    if re.search(r"\b(good\s*night|goodnight|night night|sleep well|selamat tidur|tidur dulu)\b", text.lower()):
        return pick(
            lang,
            [f"Good night. Sleep well. {SLEEPY_EMOJI}",
             f"Good night. Rest up. {SLEEPY_EMOJI}"],
            [f"Selamat tidur. Istirahat yang cukup. {SLEEPY_EMOJI}",
             f"Selamat tidur. Semoga mimpi indah. {SLEEPY_EMOJI}"],
        ), None
    return pick(
        lang,
        ["See you around.", "Bye. Take care."],
        ["Sampai jumpa.", "Dadah, hati-hati ya."],
    ), None


def _greeting_line(main: str, tail: str) -> str:
    """Put the greeting emoji at the start, middle, or end of the greeting."""
    e = GREETINGS_EMOJI
    return random.choice([
        f"{e} {main} {tail}",
        f"{main} {e} {tail}",
        f"{main} {tail} {e}",
    ])


def h_greeting(bot, message, lang, text=""):
    n = _name(message)
    t = text.lower()
    if re.search(r"\b(morning|pagi)\b", t):
        return L(
            lang,
            _greeting_line(f"Good morning, {n}.", "I hope your day goes well."),
            _greeting_line(f"Selamat pagi, {n}.", "Semoga harimu menyenangkan."),
        ), None
    if re.search(r"\b(afternoon|siang)\b", t):
        return L(
            lang,
            _greeting_line(f"Good afternoon, {n}.", "I hope your afternoon is going well."),
            _greeting_line(f"Selamat siang, {n}.", "Semoga siangmu menyenangkan."),
        ), None
    if re.search(r"\b(evening|sore)\b", t):
        return L(
            lang,
            _greeting_line(f"Good evening, {n}.", "I hope you are doing well."),
            _greeting_line(f"Selamat sore, {n}.", "Semoga kabarmu baik."),
        ), None
    if re.search(r"\bmalam\b", t):
        return L(
            lang,
            _greeting_line(f"Good evening, {n}.", "I hope you are doing well."),
            _greeting_line(f"Selamat malam, {n}.", "Semoga kabarmu baik."),
        ), None
    main, tail = pick(
        lang,
        [(f"Hello {n}.", "Is there anything I can help with?"),
         (f"Hi {n}.", "Nice to meet you."),
         (f"Hey, {BOT_NAME} here.", "How can I help?")],
        [(f"Halo {n}.", "Ada yang bisa kubantu?"),
         (f"Hai {n}.", "Senang ketemu kamu."),
         (f"Yo, {BOT_NAME} di sini.", "Ada yang bisa kubantu?")],
    )
    return _greeting_line(main, tail), None


START_TIME = time.time()


def _fmt_duration(seconds: float) -> str:
    seconds = int(seconds)
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    return " ".join(parts)


def h_crisis(bot, message, lang, text=""):
    return L(
        lang,
        "I'm really sorry you're feeling this way, and I'm glad you said something. You matter.\n"
        "Please reach out to someone you trust right now, or contact your local emergency number or a crisis line in your country. "
        "If you're in immediate danger, please call emergency services.\n"
        "I'm happy to keep talking too, but you deserve real human support.",
        "Aku turut sedih kamu merasa seperti ini, dan aku senang kamu mau bilang. Kamu berarti.\n"
        "Tolong hubungi orang yang kamu percaya sekarang, atau layanan darurat / layanan krisis di negaramu. "
        "Kalau kamu dalam bahaya langsung, segera hubungi layanan darurat.\n"
        "Aku tetap di sini untuk ngobrol, tapi kamu pantas mendapat dukungan dari orang sungguhan.",
    ), None


# ---------- calculator ----------
_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.Mod: operator.mod, ast.Pow: operator.pow, ast.FloorDiv: operator.floordiv,
}


def _safe_eval(node):
    if isinstance(node, ast.Expression):
        return _safe_eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _safe_eval(node.operand)
        return v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _safe_eval(node.left), _safe_eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 100 or abs(a) > 1e6):
            raise ValueError("too big")
        return _OPS[type(node.op)](a, b)
    raise ValueError("bad expression")


def h_calc(bot, message, lang, text=""):
    candidates = [c.strip() for c in re.findall(r"[\d\.\(\)\s\+\-\*/x×÷\^%]{3,}", text) if re.search(r"\d", c)]
    fail = L(lang, "Hmm, I couldn't calculate that.", "Hmm, aku nggak bisa menghitung itu."), None
    if not candidates:
        return fail
    expr = max(candidates, key=len)
    py = expr.replace("×", "*").replace("÷", "/").replace("^", "**").replace("x", "*")
    try:
        result = _safe_eval(ast.parse(py, mode="eval"))
    except Exception:
        return fail
    if isinstance(result, float):
        result = int(result) if result.is_integer() else round(result, 6)
    if len(str(result)) > 40:
        return L(lang, "That number is too big for me.", "Angkanya kegedean buatku."), None
    return f"{expr} = **{result}**", None


# ---------- new small utilities ----------
def h_sum(bot, message, lang, text=""):
    nums = re.findall(r"-?\d+(?:\.\d+)?", text)
    nums = [float(n) for n in nums]
    if len(nums) < 2:
        return L(lang, "Give me at least two numbers, e.g. `sum 5 10 15`.", "Kasih aku minimal dua angka, misalnya `jumlahkan 5 10 15`."), None
    total = sum(nums)
    if total.is_integer():
        total = int(total)
    return f"Sum = **{total}**", None


def h_word_count(bot, message, lang, text=""):
    cleaned = re.sub(r"^\s*(?:count\s+)?(?:words?\s+(?:in|of)\s+)?", "", text, flags=re.IGNORECASE).strip()
    if not cleaned:
        return L(lang, "Give me a sentence to count.", "Kasih aku kalimat untuk dihitung."), None
    words = cleaned.split()
    chars = len(cleaned)
    return f"Words: **{len(words)}** | Characters: **{chars}**", None


def h_reverse(bot, message, lang, text=""):
    body = re.sub(r"^\s*reverse\b", "", text, flags=re.IGNORECASE).strip(" :")
    if not body:
        return L(lang, "Give me something to reverse.", "Kasih aku sesuatu untuk dibalik."), None
    return f"{body[::-1]}", None


def h_uppercase(bot, message, lang, text=""):
    body = re.sub(r"^\s*(?:uppercase|upper|lowercase|lower)\b", "", text, flags=re.IGNORECASE).strip(" :")
    if not body:
        return L(lang, "Give me some text.", "Kasih aku teks."), None
    mode = "upper" if re.search(r"\b(upper|uppercase)\b", text, re.IGNORECASE) else "lower"
    return body.upper() if mode == "upper" else body.lower(), None


def h_uuid(bot, message, lang, text=""):
    return f"`{_uuid.uuid4()}`", None


def h_password(bot, message, lang, text=""):
    m = re.search(r"\b(\d{1,3})\b", text)
    length = min(max(int(m.group(1)) if m else 16, 6), 128)
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*()-_=+"
    return f"`{''.join(secrets.choice(alphabet) for _ in range(length))}`", None


# ---------- games & randomness ----------
def h_coin(bot, message, lang, text=""):
    side = random.choice([("Heads", "Kepala"), ("Tails", "Ekor")])
    return L(lang, f"Flipped a coin: **{side[0]}**.", f"Aku lempar koin: **{side[1]}**."), None


def h_dice(bot, message, lang, text=""):
    m = re.search(r"\bd(\d{1,4})\b|\b(\d{1,4})[- ]sided\b|(\d{1,4})\s*sisi", text, re.IGNORECASE)
    sides = int(next(g for g in m.groups() if g)) if m else 6
    sides = max(2, sides)
    n = random.randint(1, sides)
    # Die faces, so a six sided roll shows the real die next to the dice emoji.
    faces = ("\u2680", "\u2681", "\u2682", "\u2683", "\u2684", "\u2685")
    face = f" {faces[n - 1]}" if sides == 6 else ""
    return L(
        lang,
        f"\U0001F3B2 You rolled **{n}** (1-{sides}).{face}",
        f"\U0001F3B2 Kamu dapat **{n}** (1-{sides}).{face}",
    ), None


def h_choose(bot, message, lang, text=""):
    body = re.split(r"\b(?:pick|choose|decide|pilih(?:in)?|milih)\b", text, maxsplit=1, flags=re.IGNORECASE)[-1]
    body = re.sub(r"\b(between|for me|please|pls|dong|ya|antara|buat(?:ku| aku)?|tolong)\b", " ", body, flags=re.IGNORECASE)
    opts = [o.strip(" ?!.\"'") for o in re.split(r",|\bor\b|\batau\b", body, flags=re.IGNORECASE)]
    opts = [o for o in opts if o]
    if len(opts) < 2:
        return L(lang, "Give me at least two options, like `pizza or burger`.", "Kasih aku minimal dua pilihan, misalnya `pizza atau burger`."), None
    return L(lang, f"I choose **{random.choice(opts)}**.", f"Aku pilih **{random.choice(opts)}**."), None


def h_rate(bot, message, lang, text=""):
    thing = re.sub(r"^\s*(?:(?:can you|could you|please|pls|tolong|coba)\s+)*(rate|nilai(?:in)?)\b", "", text,
                   flags=re.IGNORECASE).strip(" ?!.")
    if not thing:
        return L(lang, "Rate what? Try `rate pizza`.", "Nilai apa? Coba `rate pizza`."), None
    score = random.Random(thing.lower()).randint(0, 100)
    return L(lang, f"I rate **{thing}** a **{score}%**.", f"Aku kasih **{thing}** nilai **{score}%**."), None


_RATE_WORK_WORDS = (
    r"\b(my|mine|our|this|these|that|ini|punyaku|punya\s+(?:aku|gue|saya)|karya|karyaku|"
    r"animation|animasi|model|modeling|art|artwork|drawing|gambar|design|desain|ui|ux|logo|"
    r"sound|sfx|music|musik|song|lagu|vfx|effect|script|code|game|map|build|portfolio|work|"
    r"video|render|sprite|texture|icon|thumbnail|feedback|critique)\b"
)


def _rate_goes_to_ai(text: str, has_media: bool) -> bool:
    """The random-score rate intent is for jokes like `rate pizza`. A request to
    judge someone's own work, or any message with a file, needs a real answer."""
    if has_media:
        return True
    thing = re.sub(r"^\s*(?:(?:can you|could you|please|pls|tolong|coba)\s+)*(rate|nilai(?:in)?)\b", "",
                   text or "", flags=re.IGNORECASE).strip(" ?!.")
    if len(thing.split()) > 5:
        return True
    return bool(re.search(_RATE_WORK_WORDS, thing, re.IGNORECASE))


_RPS = {"rock": "rock", "batu": "rock", "paper": "paper", "kertas": "paper",
        "scissors": "scissors", "scissor": "scissors", "gunting": "scissors"}
_RPS_EMOJI = {"rock": "Rock", "paper": "Paper", "scissors": "Scissors"}
_RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


def h_rps(bot, message, lang, text=""):
    m = re.search(r"\b(rock|batu|paper|kertas|scissors?|gunting)\b", text, re.IGNORECASE)
    if not m:
        return L(lang, "Let's play. Say `rock`, `paper` or `scissors`.", "Ayo main. Bilang `batu`, `kertas` atau `gunting`."), None
    mine = _RPS[m.group(1).lower()]
    theirs = random.choice(list(_RPS_BEATS))
    if mine == theirs:
        result = L(lang, "It's a tie.", "Seri.")
    elif _RPS_BEATS[mine] == theirs:
        result = L(lang, "You win.", "Kamu menang.")
    else:
        result = L(lang, "I win.", "Aku menang.")
    _ctx(message)["rps_last"] = mine
    return f"{_RPS_EMOJI[mine]} vs {_RPS_EMOJI[theirs]}. {result}", None


def h_time(bot, message, lang, text=""):
    now = int(time.time())
    return L(lang, f"It's <t:{now}:F>; Discord shows that in your own time zone.",
             f"Sekarang <t:{now}:F>; Discord otomatis menyesuaikan dengan zona waktumu."), None


RIDDLES_EN = [
    ("What has keys but can't open locks?", "A keyboard"),
    ("What gets wetter the more it dries?", "A towel"),
    ("What has to be broken before you can use it?", "An egg"),
    ("I speak without a mouth and hear without ears. What am I?", "An echo"),
]
RIDDLES_ID = [
    ("Apa yang punya mata tapi tidak bisa melihat?", "Jarum"),
    ("Apa yang punya kaki tapi tidak bisa berjalan?", "Meja"),
    ("Apa yang makin diambil makin besar?", "Lubang"),
    ("Aku bicara tanpa mulut dan mendengar tanpa telinga. Apa aku?", "Gema"),
]


def h_riddle(bot, message, lang, text=""):
    q, a = random.choice(RIDDLES_ID if lang == "id" else RIDDLES_EN)
    return f"{q}\n" + L(lang, f"Answer (tap to reveal): ||{a}||", f"Jawaban (klik untuk lihat): ||{a}||"), None


WYR_EN = [
    "Would you rather have unlimited game ideas but no time to make them, or unlimited time but no ideas?",
    "Would you rather lose all your save files or all your music playlists?",
    "Would you rather play only retro games forever or only brand-new ones?",
    "Would you rather always have to speak in rhymes, or always have to sing instead of speak?",
]
WYR_ID = [
    "Pilih mana: punya ide game tak terbatas tapi nggak ada waktu bikin, atau punya waktu tak terbatas tapi nggak ada ide?",
    "Pilih mana: kehilangan semua save game atau semua playlist musikmu?",
    "Pilih mana: main game jadul selamanya atau game baru terus?",
    "Pilih mana: selalu bicara dalam pantun, atau selalu bernyanyi alih-alih bicara?",
]


def h_wyr(bot, message, lang, text=""):
    q = random.choice(WYR_ID if lang == "id" else WYR_EN)
    _ctx(message)["wyr_last"] = q
    return q, None


TRUTHS_EN = [
    "What's the most embarrassing thing that happened to you in a game?",
    "What's a hobby you secretly enjoy?",
    "What's the last thing you searched for on the internet?",
]
DARES_EN = [
    "Send the last emoji you used, no explanation.",
    "Describe your day using only three emojis.",
    "Type your next message in all caps.",
]
TRUTHS_ID = [
    "Apa momen paling memalukan yang pernah kamu alami saat main game?",
    "Hobi apa yang diam-diam kamu suka?",
    "Apa hal terakhir yang kamu cari di internet?",
]
DARES_ID = [
    "Kirim emoji terakhir yang kamu pakai, tanpa penjelasan.",
    "Ceritakan harimu hanya pakai tiga emoji.",
    "Ketik pesan berikutnya pakai huruf kapital semua.",
]


def h_truth_dare(bot, message, lang, text=""):
    ctx = _ctx(message)
    # Alternate between truth and dare for a natural flow
    last = ctx.get("td_last", "dare")
    nxt = "truth" if last == "dare" else "dare"
    ctx["td_last"] = nxt
    if nxt == "truth":
        if lang == "id":
            return f"Jujur: {random.choice(TRUTHS_ID)}", None
        return f"Truth: {random.choice(TRUTHS_EN)}", None
    if lang == "id":
        return f"Tantangan: {random.choice(DARES_ID)}", None
    return f"Dare: {random.choice(DARES_EN)}", None


FACTS_EN = [
    "Honey never spoils; archaeologists have found edible honey in ancient Egyptian tombs.",
    "Octopuses have three hearts and blue blood.",
    "The 1958 game 'Tennis for Two' ran on an oscilloscope.",
    "Bananas are berries, but strawberries aren't.",
    "A day on Venus is longer than a year on Venus.",
]
FACTS_ID = [
    "Madu nggak pernah basi; madu yang masih layak dimakan pernah ditemukan di makam Mesir kuno.",
    "Gurita punya tiga jantung dan darah berwarna biru.",
    "Game 'Tennis for Two' tahun 1958 dijalankan di osiloskop.",
    "Pisang termasuk buah beri, tapi stroberi bukan.",
    "Satu hari di Venus lebih lama daripada satu tahunnya.",
]


def h_fun_fact(bot, message, lang, text=""):
    return pick(lang, FACTS_EN, FACTS_ID), None


def h_motivate(bot, message, lang, text=""):
    return pick(
        lang,
        ["Progress beats perfection. Ship the small thing today.",
         "Every expert once had a terrible first draft. Keep going.",
         "Rest is part of the work too. Take a breath, then continue."],
        ["Progres lebih penting daripada sempurna. Selesaikan hal kecilnya hari ini.",
         "Semua ahli dulu juga punya draf pertama yang jelek. Terus lanjut.",
         "Istirahat juga bagian dari kerja. Tarik napas dulu, lalu lanjut."],
    ), None


def h_compliment_me(bot, message, lang, text=""):
    n = _name(message)
    return pick(
        lang,
        [f"{n}, you bring good energy to this server.", f"{n} is the kind of person who makes a community better.",
         f"Fun fact: {n} is awesome. I checked."],
        [f"{n}, kamu bawa energi bagus ke server ini.", f"{n} itu tipe orang yang bikin komunitas jadi lebih baik.",
         f"Fakta unik: {n} itu keren. Udah kucek."],
    ), None


def h_bored(bot, message, lang, text=""):
    return L(
        lang,
        "Bored? Try /play roll, /play coinflip, or ask me for a riddle, truth or dare, would you rather, a fun fact or a joke.",
        "Bosan? Coba /play roll, /play coinflip, atau minta aku teka-teki, jujur atau tantangan, pilih mana, fakta unik atau lawakan.",
    ), None


def h_sad(bot, message, lang, text=""):
    return pick(
        lang,
        ["That sounds rough. Want to talk about it? I'm listening. Maybe a short break or a chat with a friend could help too.",
         "I'm sorry you're feeling that way. You're not alone here. Take it one small step at a time."],
        ["Kedengarannya berat. Mau cerita? Aku dengerin. Istirahat sebentar atau ngobrol sama teman mungkin juga membantu.",
         "Aku ikut sedih kamu merasa begitu. Kamu nggak sendirian di sini. Pelan-pelan aja, satu langkah kecil dulu."],
    ), None


def h_happy(bot, message, lang, text=""):
    return pick(
        lang,
        ["That's great. Tell me more.", "Love that energy. What made your day?"],
        ["Keren. Cerita dong.", "Suka banget energinya. Apa yang bikin harimu seru?"],
    ), None


def h_love(bot, message, lang, text=""):
    return L(lang, "That's sweet. I'm just a bot, but I'm happy you're here.",
             "Manis banget. Aku cuma bot, tapi aku senang kamu ada di sini."), None


def h_insult(bot, message, lang, text=""):
    return L(lang, "Noted. I'll try to do better. What went wrong?", "Noted. Aku coba lebih baik lagi. Apa yang salah?"), None


def h_are_you_bot(bot, message, lang, text=""):
    if AI_ENABLED:
        return L(lang, "I'm an AI-powered Discord bot, not a human, but I'm happy to chat.",
                 "Aku bot Discord bertenaga AI, bukan manusia, tapi aku senang ngobrol."), None
    return L(lang, "I'm a bot, not a human, but I'll do my best to chat.",
             "Aku bot, bukan manusia, tapi aku usahakan seru diajak ngobrol."), None


def h_creator(bot, message, lang, text=""):
    return "My creator is **Nocviel**.", None


def h_age(bot, message, lang, text=""):
    up = _fmt_duration(time.time() - START_TIME)
    return L(lang, f"I'm a bot, so age is just uptime: I've been running for {up}.",
             f"Aku bot, jadi umur itu sama dengan uptime: aku sudah menyala selama {up}."), None


def h_favorite(bot, message, lang, text=""):
    t = text.lower()
    if re.search(r"\b(color|colour|warna)\b", t):
        en, id_ = "Blue, it matches my embeds.", "Biru, cocok sama embed-ku."
    elif re.search(r"\b(food|eat|makan|makanan)\b", t):
        en, id_ = "Pizza, even though I only digest electricity.", "Pizza, walau aku cuma bisa mencerna listrik."
    elif re.search(r"\b(game|games)\b", t):
        en, id_ = "Anything indie with great music.", "Game indie apa pun yang musiknya bagus."
    elif re.search(r"\b(music|song|lagu|musik)\b", t):
        en, id_ = "Chiptune.", "Chiptune."
    elif re.search(r"\b(animal|hewan)\b", t):
        en, id_ = "Ducks. No explanation needed.", "Bebek. Nggak perlu alasan."
    else:
        en, id_ = "If I had to pick: ducks, chiptune and a clean codebase.", "Kalau harus pilih: bebek, chiptune, dan kode yang rapi."
    return L(lang, en, id_), None


def h_bot_life(bot, message, lang, text=""):
    t = text.lower()
    if re.search(r"\b(sleep|tired|dream|tidur|mimpi)\b", t):
        en, id_ = f"Sleep? I never sleep. Uptime goes brrr. {SLEEPY_EMOJI}", f"Tidur? Aku nggak pernah tidur. Uptime-nya lancar jaya. {SLEEPY_EMOJI}"
    elif re.search(r"\b(eat|hungry|makan|lapar)\b", t):
        en, id_ = "I run on electricity and good vibes.", "Aku jalan pakai listrik dan vibes positif."
    else:
        en, id_ = "I live in the cloud, well, a server rack somewhere.", "Aku tinggal di cloud, ya, di rak server entah di mana."
    return L(lang, en, id_), None


def h_doing(bot, message, lang, text=""):
    return pick(
        lang,
        ["Just hanging around the server, keeping an eye on chat.", "Waiting for someone to ask me something fun."],
        ["Lagi nongkrong di server, mantengin chat.", "Lagi nunggu ada yang nanya hal seru."],
    ), None


def h_laugh(bot, message, lang, text=""):
    return random.choice(["Glad that landed.", "Haha, noted.", "Good one."]), None


def h_ack(bot, message, lang, text=""):
    return random.choice(["Got it.", "Noted.", "Okay."]), None


def h_sorry(bot, message, lang, text=""):
    return L(lang, "No worries at all.", "Santai aja, nggak apa-apa."), None


# ========== OPTIONAL AI MODE ==========
# Pick a provider with AI_PROVIDER, or leave it empty to auto-detect the first
# one that has its key set. groq and ollama are free.
#   groq     free tier, no card: put the key in GROQ_API_KEY
#   ollama   runs on your own machine, no key: set OLLAMA_HOST
#   openai / anthropic   paid, kept for old setups
# AI_BASE_URL + AI_API_KEY + AI_MODEL also work for any OpenAI-compatible
# endpoint (for example Gemini or OpenRouter).
AI_PROVIDER = (os.getenv("AI_PROVIDER") or "").strip().lower()
AI_MODEL = (os.getenv("AI_MODEL") or "").strip()
AI_BASE_URL = (os.getenv("AI_BASE_URL") or "").strip()
AI_API_KEY = (os.getenv("AI_API_KEY") or "").strip()
OLLAMA_HOST = (os.getenv("OLLAMA_HOST") or "").strip()
AI_COOLDOWN_SECONDS = 4

_AI_PRESETS = {
    "groq": {"url": "https://api.groq.com/openai/v1/chat/completions",
             "key_env": "GROQ_API_KEY", "model": "openai/gpt-oss-120b"},
    "gemini": {"url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
               "key_env": "GEMINI_API_KEY", "model": "gemini-3.8-flash"},
    "ollama": {"url": "http://localhost:11434/v1/chat/completions",
               "key_env": None, "model": "llama3.2"},
    "openai": {"url": "https://api.openai.com/v1/chat/completions",
               "key_env": "OPENAI_API_KEY", "model": "gpt-4o-mini"},
    "anthropic": {"url": "https://api.anthropic.com/v1/messages",
                  "key_env": "ANTHROPIC_API_KEY", "model": "claude-haiku-5-5"},
    "cloudflare": {"url": None,
                   "key_env": None, "model": "@cf/qwen/qwen3.8-27b"},
}


# A text model cannot read an image, so a message with an image uses these
# models instead. ollama and anthropic are left out of the image chain.
_AI_VISION = {
    "groq": os.getenv("GROQ_VISION_MODEL") or "qwen/qwen3.8-27b",
    "gemini": "gemini-3.8-flash",
    "openai": "gpt-4o-mini",
    "custom": "",
    "cloudflare": os.getenv("CLOUDFLARE_VISION_MODEL") or "@cf/qwen/qwen3.8-27b",
}

IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_IMAGES = 3               # Groq vision accepts at most 3 images per request
MAX_IMAGE_BYTES = 8 * 1024 * 1024

VIDEO_TYPES = ("video/mp4", "video/webm", "video/quicktime", "video/x-matroska",
               "video/avi", "video/mpeg", "video/ogg", "video/x-msvideo")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".mpeg", ".mpg",
              ".m4v", ".ogv", ".3gp")
MAX_VIDEOS = 2
MAX_VIDEO_BYTES = 20 * 1024 * 1024
MAX_MEDIA_FRAMES = 3          # same limit for video frames
MAX_IMAGE_SIDE = 1280         # longest side after shrinking, in pixels
MAX_IMAGE_SEND_BYTES = 550 * 1024   # per image; 4 images stay under Groq's ~4 MB request limit

_AI_AUTO_ORDER = ("groq", "gemini", "ollama", "anthropic", "openai", "cloudflare")


def _groq_keys():
    """Groq keys in order: GROQ_API_KEY may hold several comma-separated keys,
    plus an optional GROQ_API_KEY_2."""
    keys = []
    raw = os.getenv("GROQ_API_KEY") or ""
    for part in raw.replace("\n", ",").split(","):
        k = part.strip()
        if k:
            keys.append(k)
    extra = (os.getenv("GROQ_API_KEY_2") or "").strip()
    if extra:
        keys.append(extra)
    out = []
    seen = set()
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def _ai_one(name: str, model: str = ""):
    """Return (provider, url, key, model, label) for one preset, or None if not ready."""
    preset = _AI_PRESETS[name]
    if name == "ollama" and not OLLAMA_HOST:
        return None
    key = os.getenv(preset["key_env"]) if preset["key_env"] else ""
    if preset["key_env"] and not key:
        return None
    url = preset["url"]
    if name == "ollama":
        host = (OLLAMA_HOST or "http://localhost:11434").rstrip("/")
        url = f"{host}/v1/chat/completions"
    elif name == "cloudflare":
        account_id = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
        if not account_id:
            return None
        token = (os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CLOUDFLARE_API_KEY") or "").strip()
        if not token:
            return None
        key = token
        url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1/chat/completions"
    return name, url, key, model or preset["model"], name


def _ai_configs():
    """Ready providers, best first. The first entry takes normal traffic."""
    if AI_BASE_URL:
        url = AI_BASE_URL.rstrip("/")
        if not url.endswith("/chat/completions"):
            url += "/chat/completions"
        return [("custom", url, AI_API_KEY, AI_MODEL or "gpt-4o-mini")]

    order = list(_AI_AUTO_ORDER)
    if AI_PROVIDER in _AI_PRESETS:
        order.remove(AI_PROVIDER)
        order.insert(0, AI_PROVIDER)

    chain = []
    for i, name in enumerate(order):
        # AI_MODEL overrides the main provider only, so a Groq model name is
        # never sent to the Gemini fallback.
        if name == "groq":
            keys = _groq_keys()
            if not keys:
                continue
            for j, key in enumerate(keys):
                model = AI_MODEL if (i == 0 and j == 0) else ""
                cfg = ("groq", "https://api.groq.com/openai/v1/chat/completions",
                       key, model or _AI_PRESETS["groq"]["model"],
                       "groq" if j == 0 else f"groq{j + 1}")
                chain.append(cfg)
            continue
        cfg = _ai_one(name, AI_MODEL if i == 0 else "")
        if cfg:
            chain.append(cfg)
    return chain


# The chain holds every provider that has its key set, main provider first.
# _ai_request walks it when the main provider fails or hits its quota.
_AI_CHAIN = _ai_configs()
AI_ENABLED = bool(_AI_CHAIN)
# True when at least one provider in the chain can read an image.
AI_VISION_READY = any(c[0] in _AI_VISION for c in _AI_CHAIN)
# Cloudflare Llama 3.2 vision models need a one-time license agreement before use.
_cloudflare_agreed: set[str] = set()


def ai_summary() -> str:
    """One line for the startup log, for example "groq openai/gpt-oss-120b -> gemini gemini-3.8-flash"."""
    if not _AI_CHAIN:
        return "off"
    return " -> ".join(f"{(c[4] if len(c) > 4 else c[0])} {c[3]}" for c in _AI_CHAIN)


def image_attachments(message) -> list:
    """Image attachments of a message, in order."""
    attachments = getattr(message, "attachments", None) or []
    out = []
    for a in attachments:
        mime = (a.content_type or "").split(";")[0].strip().lower()
        name = (a.filename or "").lower()
        if mime in IMAGE_TYPES or name.endswith(_IMAGE_EXTS):
            out.append(a)
    return out


def _shrink_image(raw: bytes, mime: str) -> tuple[bytes, str]:
    """Shrink an image to a JPEG that fits the provider's request limit.
    Returns (bytes, mime). On any failure the original is returned unchanged."""
    try:
        import io
        from PIL import Image, ImageOps
        im = Image.open(io.BytesIO(raw))
        im = ImageOps.exif_transpose(im)   # animated GIF/WebP: first frame
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[3])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        quality = 85
        while True:
            out = io.BytesIO()
            im.save(out, "JPEG", quality=quality, optimize=True)
            if out.tell() <= MAX_IMAGE_SEND_BYTES or quality <= 45:
                break
            quality -= 10
        return out.getvalue(), "image/jpeg"
    except Exception as e:
        print(f"Image shrink failed: {e}")
        return raw, mime


async def _image_urls(attachments: list) -> list:
    """Download the images, shrink them, and return data URIs the AI can read."""
    urls = []
    for att in attachments[:MAX_IMAGES]:
        if att.size and att.size > MAX_IMAGE_BYTES:
            print(f"Image skipped (too large): {att.filename}")
            continue
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.get(att.url) as resp:
                    if resp.status != 200:
                        print(f"Image download failed: HTTP {resp.status}")
                        continue
                    raw = await resp.read()
        except Exception as e:
            print(f"Image download error: {e}")
            continue
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            continue
        mime = (att.content_type or "image/png").split(";")[0].strip()
        raw, mime = await asyncio.to_thread(_shrink_image, raw, mime)
        if len(raw) > MAX_IMAGE_SEND_BYTES * 2:
            print(f"Image skipped (still too large after shrinking): {att.filename}")
            continue
        urls.append(f"data:{mime};base64,{base64.b64encode(raw).decode()}")
    return urls


def _ffmpeg_exe() -> str | None:
    """Locate an ffmpeg binary: system PATH first, then the bundled one."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def video_attachments(message) -> list:
    """Video attachments of a message, in order."""
    attachments = getattr(message, "attachments", None) or []
    out = []
    for a in attachments:
        mime = (a.content_type or "").split(";")[0].strip().lower()
        name = (a.filename or "").lower()
        if mime in VIDEO_TYPES or name.endswith(VIDEO_EXTS):
            out.append(a)
    return out


async def _download_bytes(url: str, timeout: int = 60) -> bytes | None:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.get(url) as resp:
                if resp.status != 200:
                    print(f"Video download failed: HTTP {resp.status}")
                    return None
                return await resp.read()
    except Exception as e:
        print(f"Video download error: {e}")
        return None


async def _probe_duration(ffmpeg: str, path: str) -> float:
    # Prefer ffprobe when available.
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        cand = os.path.join(os.path.dirname(ffmpeg), "ffprobe")
        if os.path.exists(cand):
            ffprobe = cand
    if ffprobe:
        try:
            proc = await asyncio.create_subprocess_exec(
                ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", path,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            out, _ = await proc.communicate()
            return float(out.decode().strip())
        except Exception:
            pass
    # Fall back to parsing ffmpeg's stderr (imageio-ffmpeg ships no ffprobe).
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-i", path,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err.decode(errors="ignore"))
        if m:
            h, mn, s = m.groups()
            return int(h) * 3600 + int(mn) * 60 + float(s)
    except Exception:
        pass
    return 0.0


async def _extract_one_frame(ffmpeg: str, path: str, t: float, out_path: str) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-y", "-ss", f"{t:.3f}", "-i", path,
            "-frames:v", "1", "-q:v", "3", out_path,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        return os.path.exists(out_path) and os.path.getsize(out_path) > 0
    except Exception:
        return False


async def _video_frames(attachments: list) -> list:
    """Download videos and return JPEG frames as data URIs the AI can read."""
    ffmpeg = _ffmpeg_exe()
    if not ffmpeg:
        print("Video processing skipped: ffmpeg not available")
        return []
    urls = []
    for att in attachments[:MAX_VIDEOS]:
        if att.size and att.size > MAX_VIDEO_BYTES:
            print(f"Video skipped (too large): {att.filename}")
            continue
        raw = await _download_bytes(att.url, 120)
        if not raw or len(raw) > MAX_VIDEO_BYTES:
            continue
        suffix = os.path.splitext(att.filename or "")[1].lower()
        if suffix not in VIDEO_EXTS:
            suffix = ".mp4"
        tmpdir = tempfile.mkdtemp()
        try:
            input_path = os.path.join(tmpdir, "input" + suffix)
            with open(input_path, "wb") as f:
                f.write(raw)
            duration = await _probe_duration(ffmpeg, input_path)
            if duration and duration > 0.5:
                ts = [duration * 0.1, duration * 0.33, duration * 0.66, duration * 0.9]
            else:
                ts = [0.0, 1.0, 2.0, 3.0]
            # de-duplicate timestamps
            seen = set()
            uniq = []
            for t in ts:
                if duration and duration > 0.5:
                    t = max(0.0, min(t, duration - 0.1))
                else:
                    t = max(0.0, t)
                key = round(t, 2)
                if key not in seen:
                    seen.add(key)
                    uniq.append(t)
            if not uniq:
                uniq = [0.0]
            for i, t in enumerate(uniq):
                if len(urls) >= MAX_MEDIA_FRAMES:
                    break
                out_path = os.path.join(tmpdir, f"frame_{i}.jpg")
                ok = await _extract_one_frame(ffmpeg, input_path, t, out_path)
                if not ok:
                    continue
                try:
                    with open(out_path, "rb") as f:
                        frame_raw = f.read()
                except Exception:
                    continue
                if frame_raw:
                    frame_raw, frame_mime = await asyncio.to_thread(_shrink_image, frame_raw, "image/jpeg")
                    urls.append(
                        f"data:{frame_mime};base64,{base64.b64encode(frame_raw).decode()}"
                    )
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
    return urls[:MAX_MEDIA_FRAMES]


async def _cloudflare_agree_if_needed(model: str) -> None:
    """Send the one-time Meta license agreement for Llama 3.2 vision models."""
    if not model or "llama-3.2" not in (model or "").lower() or "vision" not in (model or "").lower():
        return
    if model in _cloudflare_agreed:
        return
    account_id = (os.getenv("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    token = (os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CLOUDFLARE_API_KEY") or "").strip()
    if not account_id or not token:
        return
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with session.post(url, headers={"Authorization": f"Bearer {token}"},
                                   json={"prompt": "agree"}) as resp:
                text = await resp.text()
                if resp.status in (200, 201):
                    _cloudflare_agreed.add(model)
                else:
                    print(f"Cloudflare license agree failed ({model}): HTTP {resp.status} {text[:200]}")
    except Exception as e:
        print(f"Cloudflare license agree error ({model}): {e}")


async def _ai_request_one(cfg, system: str, msgs: list, images: list | None = None):
    """Send one chat request to one provider. Return text, or None on failure."""
    provider, url, key, model = cfg[:4]
    if images:
        model = _AI_VISION.get(provider) or model
        # Images travel with the newest user message only.
        parts = [{"type": "text", "text": msgs[-1]["content"]}]
        parts += [{"type": "image_url", "image_url": {"url": u}} for u in images]
        msgs = msgs[:-1] + [{"role": "user", "content": parts}]
    headers = {"content-type": "application/json"}
    if key:
        if provider == "anthropic":
            headers["x-api-key"] = key
            headers["anthropic-version"] = "2023-06-01"
        else:
            headers["authorization"] = f"Bearer {key}"
    is_gpt_oss = "gpt-oss" in (model or "").lower()
    if provider == "anthropic":
        body = {"model": model, "max_tokens": 1800, "system": system, "messages": msgs}
    else:
        # gpt-oss spends part of max_tokens on hidden reasoning; without a cap it can
        # return an empty or cut-off answer. Keep reasoning short and leave room to reply.
        body = {"model": model, "max_tokens": 2600 if is_gpt_oss else 1800,
                "messages": [{"role": "system", "content": system}] + msgs}
        if is_gpt_oss and provider == "groq":
            body["reasoning_effort"] = "low"

    timeout_s = 45 if images else 25
    if provider == "cloudflare" and images:
        await _cloudflare_agree_if_needed(model)
    data = None
    for attempt in range(2):   # one retry for rate limits, server errors, timeouts
        retry = False
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as session:
                async with session.post(url, headers=headers, json=body) as resp:
                    if resp.status != 200:
                        print(f"AI request failed ({provider}): HTTP {resp.status} {(await resp.text())[:200]}")
                        retry = resp.status in (429, 500, 502, 503, 504)
                    else:
                        data = await resp.json()
        except Exception as e:
            print(f"AI request error ({provider}): {type(e).__name__}: {e}")
            retry = True
        if data is not None or not retry or attempt == 1:
            break
        await asyncio.sleep(1.5)
    if data is None:
        return None

    if provider == "anthropic":
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    choices = data.get("choices") or []
    if not choices:
        print(f"AI empty reply ({provider}): no choices")
        return ""
    choice = choices[0]
    content = (choice.get("message") or {}).get("content")
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    if isinstance(content, str):
        # Reasoning models (Qwen) may put their thinking inside the answer.
        content = re.sub(r"<think>.*?(</think>|$)", "", content, flags=re.S).strip()
    if not isinstance(content, str) or not content.strip():
        print(f"AI empty reply ({provider}): finish_reason={choice.get('finish_reason')}")
        return ""
    if choice.get("finish_reason") == "length":
        print(f"AI reply was cut off ({provider}): consider raising max_tokens")
    return content


async def _ai_request(system: str, msgs: list, images: list | None = None):
    """Try the providers in order. Return the first reply, or None."""
    failed = None
    for cfg in _AI_CHAIN:
        if images and cfg[0] not in _AI_VISION:
            continue
        # Cloudflare is used for vision only: skip it for plain text when another
        # provider is available.
        if not images and cfg[0] == "cloudflare":
            others = [c for c in _AI_CHAIN if c[0] != "cloudflare"]
            if others:
                continue
        reply = await _ai_request_one(cfg, system, msgs, images)
        if reply:
            if failed:
                label = cfg[4] if len(cfg) > 4 else cfg[0]
                print(f"AI fallback: {label} answered after {failed} failed")
            return reply
        failed = cfg[4] if len(cfg) > 4 else cfg[0]
    return None


_ai_last: dict[int, float] = {}
_history: dict[tuple[int, int], list] = {}
_FEEDBACK_EMOJI = {"👍": "up", "👎": "down"}
_MAX_FEEDBACK_MESSAGES = 1000
_feedback_messages: dict[int, dict] = {}


_MEMORY_TABLE_READY = False


def _ensure_memory_table():
    global _MEMORY_TABLE_READY
    if _MEMORY_TABLE_READY:
        return
    try:
        with sqlite3.connect(DB_NAME) as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS ai_user_memory "
                "(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, "
                "guild_id INTEGER, note TEXT NOT NULL, ts REAL NOT NULL)"
            )
        _MEMORY_TABLE_READY = True
    except Exception:
        pass


def _add_user_memory(user_id: int, guild_id: int | None, note: str):
    note = _sanitize_text(note, 240)
    if not note:
        return
    try:
        _ensure_memory_table()
        with sqlite3.connect(DB_NAME) as conn:
            # Avoid exact duplicates.
            exists = conn.execute(
                "SELECT 1 FROM ai_user_memory WHERE user_id=? AND note=? LIMIT 1",
                (user_id, note),
            ).fetchone()
            if exists:
                return
            conn.execute(
                "INSERT INTO ai_user_memory (user_id, guild_id, note, ts) VALUES (?,?,?,?)",
                (user_id, guild_id, note, time.time()),
            )
            # Keep at most 30 notes per user.
            conn.execute(
                "DELETE FROM ai_user_memory WHERE user_id=? AND id NOT IN "
                "(SELECT id FROM ai_user_memory WHERE user_id=? ORDER BY ts DESC LIMIT 30)",
                (user_id, user_id),
            )
    except Exception:
        pass


def _get_user_memories(user_id: int, limit: int = 8) -> list[str]:
    try:
        _ensure_memory_table()
        with sqlite3.connect(DB_NAME) as conn:
            rows = conn.execute(
                "SELECT note FROM ai_user_memory WHERE user_id=? ORDER BY ts DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [_sanitize_text(r[0], 240) for r in rows]
    except Exception:
        return []


def _sanitize_text(value, max_len: int = 240) -> str:
    if not value:
        return ""
    text = "".join(ch for ch in str(value) if ch.isprintable() or ch in " \t\n")
    text = " ".join(text.split())
    text = text.replace("```", "")
    if len(text) > max_len:
        text = text[:max_len] + "…"
    return text


_casual_examples_cache = {"mtime": None, "text": ""}


def _casual_example_prompt() -> str:
    """Load the friendly casual chat examples from casual_examples.jsonl."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "casual_examples.jsonl")
    try:
        st = os.stat(path)
        if _casual_examples_cache["mtime"] == st.st_mtime:
            return _casual_examples_cache["text"]
        pairs = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                user = (obj.get("user") or "").strip()
                bot = (obj.get("bot") or "").strip()
                if user and bot:
                    pairs.append(f"User: {user}\nYou: {bot}")
        text = ""
        if pairs:
            text = ("\n\nTone examples for casual chat (match the warm, casual, short style; "
                    "do not copy the exact words):\n" + "\n\n".join(pairs))
        _casual_examples_cache["mtime"] = st.st_mtime
        _casual_examples_cache["text"] = text
        return text
    except Exception:
        return ""


def _clean_ai_format(text: str) -> str:
    """Turn AI HTML tags and markdown tables into plain Discord text."""
    if not text:
        return text
    # Keep <br> as a marker while table rows are still on one line.
    text = re.sub(r"<br\s*/?>", "\x00", text, flags=re.IGNORECASE)
    text = re.sub(
        r"</?(?:b|i|u|s|strong|em|p|div|span|ul|ol|li|h[1-6])\b[^>]*>",
        "", text, flags=re.IGNORECASE,
    )
    lines = text.split("\n")
    out: list[str] = []
    table: list[list[str]] = []

    def flush_table():
        if not table:
            return
        rows = [r for r in table if any(c.strip() for c in r)]
        table.clear()
        if not rows:
            return
        if len(rows) == 1:
            out.append(" | ".join(c for c in rows[0] if c))
            return
        for row in rows[1:]:
            label = row[0].strip().strip("*").strip()
            cells = [c for c in row[1:] if c.strip()]
            if label:
                out.append(f"**{label}**")
            for cell in cells:
                cell = cell.replace("\x00", "•")
                items = [p.strip() for p in re.split(r"•|\n", cell) if p.strip()]
                for item in items:
                    out.append(f"- {item}")

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("|") and stripped.count("|") >= 2:
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue
            table.append(cells)
            continue
        flush_table()
        out.append(line)
    flush_table()
    text = "\n".join(out).replace("\x00", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    aliases = {
        "greetings": GREETINGS_EMOJI,
        "sleepy": SLEEPY_EMOJI,
        "shocked": SHOCKED_EMOJI,
    }
    text = re.sub(
        r"<\s*:?\s*(greetings|sleepy|shocked)\s*(?::\d+)?\s*>",
        lambda m: aliases[m.group(1).lower()],
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()


def _clear_user_memories(user_id: int):
    try:
        _ensure_memory_table()
        with sqlite3.connect(DB_NAME) as conn:
            conn.execute("DELETE FROM ai_user_memory WHERE user_id=?", (user_id,))
    except Exception:
        pass


def _extract_user_memory(text: str) -> str | None:
    low = (text or "").lower().strip()
    if not low or "?" in low or len(low.split()) < 2:
        return None
    # Store stable facts only: nickname, skills, interests, projects.
    # Short-lived states and requests ("i'm tired", "i want...") are skipped.
    stable = (
        "my name is", "call me ", "my nickname", "remember that",
        "my favorite", "i live in", "i work as", "i work at", "i study",
        "i'm learning", "i am learning", "i'm working on", "i am working on",
        "i'm good at", "i am good at", "i'm from", "i am from",
        "i'm into", "i am into", "i enjoy", "i usually", "i prefer",
    )
    if any(t in low for t in stable):
        return text.strip()[:240]
    # "i like/love/hate" counts only as a general taste, not "i like this song".
    if any(t in low for t in ("i like", "i love", "i hate")):
        if not any(w in low for w in (
            " this", " that", " these", " those", " it", " it's", " you",
            " your", " u ", " here", " now", " today",
        )):
            return text.strip()[:240]
    return None


# Cache for training.jsonl to avoid re-reading the whole file on every AI call.
_training_lines_cache = {"mtime": None, "lines": []}


def _load_training_lines() -> list[str]:
    try:
        import training_data
        path = training_data.DATA_FILE
        if not path.exists():
            return []
        st = path.stat()
        if _training_lines_cache["mtime"] == st.st_mtime:
            return _training_lines_cache["lines"]
        with path.open("r", encoding="utf-8") as f:
            lines = f.readlines()
        # Keep only the most recent lines to bound memory/time.
        lines = lines[-2000:]
        _training_lines_cache["mtime"] = st.st_mtime
        _training_lines_cache["lines"] = lines
        return lines
    except Exception:
        return []


_TOKEN_STOPWORDS = {
    "rads", "bot", "the", "and", "for", "you", "your", "are", "was", "were",
    "this", "that", "with", "have", "has", "not", "but", "can", "could",
    "would", "should", "please", "pls", "about", "from", "what", "when",
    "where", "who", "why", "how", "does", "did", "doing", "just", "like",
    "want", "need", "know", "tell", "really", "very", "too", "also", "then",
    "than", "there", "here", "hey", "hello", "hai", "halo",
}


def _tokenize(text: str) -> set[str]:
    toks = set(re.findall(r"\w+", (text or "").lower()))
    # Drop very short tokens and generic words so old topics do not match by accident.
    return {
        t for t in toks
        if len(t) >= 3 and t not in _TOKEN_STOPWORDS and t != BOT_NAME.lower()
    }


def _retrieve_training_examples(user_id: int, query: str, k: int = 4) -> list[tuple[str, str]]:
    try:
        import training_data
        hashed = training_data._hash_id(user_id)
        qtokens = _tokenize(query)
        if not qtokens:
            return []
        lines = _load_training_lines()
        # Reaction feedback: skip disliked replies and boost liked ones.
        ratings = {}
        for line in lines:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("type") == "bot_feedback":
                key = (obj.get("user_id"), obj.get("user_text") or "", obj.get("bot_reply") or "")
                ratings[key] = obj.get("rating")
        scored = []
        for line in lines:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if obj.get("type") != "bot_user":
                continue
            if obj.get("user_id") != hashed:
                continue
            raw_ut = obj.get("user_text") or ""
            raw_br = obj.get("bot_reply") or ""
            rating = ratings.get((obj.get("user_id"), raw_ut, raw_br))
            if rating == "down":
                continue
            ut = _sanitize_text(raw_ut, 200)
            br = _sanitize_text(raw_br, 300)
            if not ut or not br:
                continue
            utokens = _tokenize(ut)
            btokens = _tokenize(br)
            shared_user = qtokens & utokens
            if not shared_user:
                continue
            shared_bot = (qtokens & btokens) - shared_user
            # Weight user overlap much more than bot answer overlap.
            score = len(shared_user) * 3 + len(shared_bot) + (2 if rating == "up" else 0)
            if score >= 3:
                scored.append((score, ut, br))
        scored.sort(reverse=True)
        seen = set()
        out = []
        for _, ut, br in scored:
            if ut in seen:
                continue
            seen.add(ut)
            out.append((ut, br))
            if len(out) >= k:
                break
        return out
    except Exception:
        return []


# ========== WEB SEARCH ==========
# Simple DuckDuckGo HTML search, no API key needed.
_SENSITIVE_RE = re.compile(
    r"\b(self[- ]?harm|suicide|kill (myself|yourself)|bomb|explosive|weapon|gun|knife attack|"
    r"terrorist|murder|assault|rape|child porn|csam|narkoba|drugs? (deal|cook|make)|"
    r"hack(ing)?|exploit|malware|ransomware|phish|steal (password|account)|credit card|"
    r"ssn|social security|dox(xing)?)\b",
    re.IGNORECASE,
)

_SEARCH_CACHE_TTL_SECONDS = 900
_SEARCH_CACHE_MAX = 200
_search_cache: dict[str, tuple[str, float]] = {}

_SEARCH_STRIP_RE = re.compile(
    r"<@!?\d+>|<#\d+>|\b(?:hey|hi|hello|yo|sup|bro|bruh|pls|plz|please|tolong|coba|rads|bot)\b",
    re.IGNORECASE,
)
_SEARCH_COMMAND_RE = re.compile(
    r"(?:^|\b)(?:search|google|look up|cari|carikan)\b|^\s*(?:latest|terbaru|current|berita|news|check)\b",
    re.IGNORECASE,
)
_SEARCH_STRONG = (
    "news", "berita", "latest", "terbaru", "current", "today", "yesterday", "tomorrow",
    "this week", "this year", "cuaca", "weather", "harga", "price", "cost", "release",
    "rilis", "jadwal", "schedule", "score", "skor", "who won", "president", "presiden",
    "ceo", "capital of", "population", "how much", "berapa", "definition", "definisi",
    "meaning", "artinya", "when is", "when was", "when did", "where is", "where was",
    "who is", "who was", "who are", "vs", "versus", "compare", "difference between",
)
_SEARCH_QUESTION_RE = re.compile(
    r"^\s*(?:(?:do you know|i want to know|i wanna know|tell me about|what about)\b|"
    r"\b(who|what|when|where|why|how|which|siapa|apa|kapan|dimana|mengapa|kenapa|berapa)\b)",
    re.IGNORECASE,
)
_ADVICE_RE = re.compile(
    r"^\s*(how (do|can|should|would|could) (i|you|we|u)|how to|what should (i|we)|"
    r"what do you think|can you|could you|help me|give me|any tips|tips for|"
    r"what('?s| is) the best way to|why (is|are|does|do) my)\b",
    re.IGNORECASE,
)


def _is_sensitive(text: str) -> bool:
    return bool(_SENSITIVE_RE.search(text or ""))


_SMALL_TALK_RE = re.compile(
    r"^\s*(how (are|r) (you|u)|what('?s| is) up|what are you (doing|up to)|"
    r"how('?s| is) (it going|your day)|who are you|are you (a )?(bot|human|ok|fine)|"
    r"good (morning|night)|thanks?|thank you|hi+|hey+|hello+|yo+)\b",
    re.IGNORECASE,
)


def _should_search(text: str) -> bool:
    """Search only for real fact questions; casual chat, advice and how-to stay local."""
    t = (text or "").strip()
    if len(t.split()) < 2:
        return False
    if _SMALL_TALK_RE.match(t):
        return False
    if _SEARCH_COMMAND_RE.search(t):
        return True
    if _ADVICE_RE.match(t):
        return False
    if "?" not in t and not _SEARCH_QUESTION_RE.match(t):
        return False
    low = t.lower()
    if any(tok in low for tok in _SEARCH_STRONG) or re.search(r"\b20[12]\d\b", t):
        return True
    words = t.split()
    return any(
        w[:1].isupper() and w.lower() not in ("i", "i'm", "i've", "i'll", "i'd")
        for w in words[1:]
    )


# Cache web search results for 15 minutes so repeat questions stay fast.
def _clean_search_query(text: str) -> str:
    q = _SEARCH_STRIP_RE.sub(" ", text or "")
    q = re.sub(r"[?!]+", " ", q)
    return " ".join(q.split())[:200].strip(" ,.;:-")


async def _web_search(query: str, max_results: int = 4) -> str:
    """Return top search results with a search date and source URLs, or '' on failure."""
    q = _clean_search_query(query)
    if not q:
        return ""
    now = time.time()
    cache_key = q.lower()
    cached = _search_cache.get(cache_key)
    if cached and now - cached[1] < _SEARCH_CACHE_TTL_SECONDS:
        return cached[0]
    url = "https://html.duckduckgo.com/html/"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.post(url, data={"q": q}, headers={"user-agent": "Mozilla/5.0"}) as resp:
                if resp.status != 200:
                    return ""
                html = await resp.text()
    except Exception as e:
        print(f"Web search error: {e}")
        return ""

    # Pair each title with its snippet and URL; drop results unrelated to the query.
    tokens = _tokenize(q)
    anchors = re.findall(r'<a\b([^>]*class="result__a"[^>]*)>(.*?)</a>', html, re.S | re.I)
    raw_snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S | re.I)
    snippets = []
    for (attrs, raw_title), raw_snip in zip(anchors, raw_snips):
        if len(snippets) >= max_results:
            break
        title = _htmlmod.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
        snip = _htmlmod.unescape(re.sub(r"<[^>]+>", "", raw_snip)).strip()
        if not (title or snip):
            continue
        if tokens and not (tokens & _tokenize(f"{title} {snip}")):
            continue
        href = ""
        m = re.search(r'href="([^"]+)"', attrs, re.I)
        if m:
            href = _htmlmod.unescape(m.group(1))
            u = re.search(r"[?&]uddg=([^&]+)", href)
            if u:
                href = unquote(u.group(1))
            if not href.startswith("http"):
                href = ""
        line = f"- {title}: {snip}"
        if href:
            line += f" ({href})"
        snippets.append(line)
    if not snippets and not anchors:
        for raw_snip in raw_snips:
            if len(snippets) >= max_results:
                break
            s = _htmlmod.unescape(re.sub(r"<[^>]+>", "", raw_snip)).strip()
            if s and (not tokens or tokens & _tokenize(s)):
                snippets.append(f"- {s}")
    result = ""
    if snippets:
        result = f"Search date: {time.strftime('%Y-%m-%d')}\n" + "\n".join(snippets)
    _search_cache[cache_key] = (result, now)
    cutoff = now - _SEARCH_CACHE_TTL_SECONDS
    for key in [k for k, v in _search_cache.items() if v[1] < cutoff]:
        _search_cache.pop(key, None)
    while len(_search_cache) > _SEARCH_CACHE_MAX:
        _search_cache.pop(next(iter(_search_cache)), None)
    return result


def _is_public_channel(guild: discord.Guild, ch) -> bool:
    """Return True only when @everyone can view this channel and its category."""
    default_role = getattr(guild, "default_role", None)
    if default_role is None:
        return False
    targets = [ch]
    category = getattr(ch, "category", None)
    if category is not None:
        targets.append(category)
    for target in targets:
        try:
            if not target.permissions_for(default_role).view_channel:
                return False
        except Exception:
            overwrite = getattr(target, "overwrites", {}).get(default_role)
            if overwrite is None or overwrite.view_channel is not True:
                return False
        try:
            overwrite = getattr(target, "overwrites", {}).get(default_role)
            if overwrite is not None and overwrite.view_channel is False:
                return False
        except Exception:
            pass
    return True


def _public_channels(guild: discord.Guild, include_categories: bool = False) -> list:
    """Return public channels the AI may list or name in replies."""
    try:
        return [
            c for c in guild.channels
            if (include_categories or c.type != discord.ChannelType.category)
            and _is_public_channel(guild, c)
        ]
    except Exception:
        return []


def _strip_unknown_channel_refs(text: str, guild: discord.Guild) -> str:
    """Replace mentions of missing or non-public channels with neutral text."""
    if not text or guild is None:
        return text
    channels = _public_channels(guild)
    ids = {getattr(c, "id", None) for c in channels}
    names = {
        str(getattr(c, "name", "")).lower()
        for c in channels if getattr(c, "name", None)
    }

    def fix_segment(segment: str) -> str:
        def repl_id(match):
            try:
                allowed = int(match.group(1)) in ids
            except Exception:
                allowed = False
            return match.group(0) if allowed else "the right channel"

        def repl_name(match):
            allowed = match.group(1).lower() in names
            return match.group(0) if allowed else "the right channel"

        segment = re.sub(r"<#(\d+)>", repl_id, segment)
        return re.sub(r"(?<![\w/#&])#([A-Za-z][A-Za-z0-9_-]{0,99})", repl_name, segment)

    # Keep code blocks untouched.
    parts = text.split("```")
    for i in range(0, len(parts), 2):
        parts[i] = fix_segment(parts[i])
    return "```".join(parts)


def _channel_directory(guild: discord.Guild, limit: int = 6000) -> str:
    """List public channels the bot can see, grouped by category, for the AI prompt."""
    def label(ch):
        t = ch.type
        if t == discord.ChannelType.text:
            return f"#{ch.name}"
        if t == discord.ChannelType.news:
            return f"#{ch.name} (announcements)"
        if t == discord.ChannelType.voice:
            return f"voice: {ch.name}"
        if t == discord.ChannelType.stage_voice:
            return f"stage: {ch.name}"
        if t == discord.ChannelType.forum:
            return f"#{ch.name} (forum)"
        if t in (
            discord.ChannelType.public_thread,
            discord.ChannelType.private_thread,
            discord.ChannelType.news_thread,
        ):
            return None
        return f"{t.name}: {ch.name}"

    channels = _public_channels(guild, include_categories=True)
    if not channels:
        return ""

    def fmt(ch):
        name = label(ch)
        if name is None:
            return None
        topic = (getattr(ch, "topic", None) or "").strip().replace("\n", " ")
        if len(topic) > 110:
            topic = topic[:110] + "..."
        return f"{name} — {topic}" if topic else name

    cats = sorted(
        [c for c in channels if c.type == discord.ChannelType.category],
        key=lambda c: (c.position, c.name),
    )
    cat_ids = {c.id for c in cats}
    lines = []
    for cat in cats:
        kids = sorted(
            [c for c in channels if getattr(c, "category_id", None) == cat.id],
            key=lambda c: (c.position, c.name),
        )
        rows = [fmt(c) for c in kids]
        rows = [r for r in rows if r]
        if not rows:
            lines.append(f"[{cat.name}] (empty)")
            continue
        lines.append(f"[{cat.name}]")
        lines.extend("  " + r for r in rows)

    loose = sorted(
        [c for c in channels if c.id not in cat_ids and getattr(c, "category_id", None) is None],
        key=lambda c: (c.position, c.name),
    )
    loose_rows = [r for r in (fmt(c) for c in loose) if r]
    if loose_rows:
        lines.append("[No category]")
        lines.extend("  " + r for r in loose_rows)

    return "\n".join(lines)[:limit]


def _ai_system_prompt() -> str:
    return (
        f"You are {BOT_NAME}, the friendly Discord bot of the server \"RoSchool\". "
        "Chat casually, like a warm and witty member of the community.\n"
        "Tone and style:\n"
        "- Write like a warm, casual friend: relaxed and friendly, and serious when the topic needs it.\n"
        "- Be playful and light when it fits. Do not be too serious or stiff.\n"
        "- Do not give canned praise like 'That's awesome!' or 'Great!' unless it is truly earned. "
        "A plain 'nice' or a real reaction is fine.\n"
        "- Do not end every reply with a question. Ask only when you really want to know or need the answer.\n"
        "- Understand common English internet and Discord slang, and answer the real meaning, "
        "not the literal words. Examples: 'ngl' (not gonna lie), 'fr' (for real), 'lowkey'/'highkey', "
        "'bet' (okay/agreed), 'cap'/'no cap' (lie/truth), 'sus' (suspicious), 'imo'/'idk'/'brb'/'afk' "
        "(text shortcuts), 'lmao', 'bruh', 'rizz', 'cooked' (in trouble or exhausted), 'goated' "
        "(great), 'mid' (average), 'slaps' (is really good), 'vibe', 'flex', 'salty', 'hyped', "
        "'ghosted', 'it's giving', 'say less', 'on god', 'glazing' (overpraising). "
        "Light slang like 'lol', 'ngl', or 'bro' is fine in your own replies when it fits; "
        "do not overdo it, and never force slang into serious or factual answers.\n"
        "- You may act and roleplay in character to match the context and the user's mood (for example "
        "playful, dramatic, sarcastic or excited), as long as it stays friendly and safe.\n"
        "- Never pretend to be human, and never break character into anything harmful or unsafe.\n"
        "Writing style (apply to every reply):\n"
        "- Write like a person, not a chatbot. State points directly; no 'let's dive in', 'here's what \n"
        "  you need to know', 'not X but Y' staging, or one-line closers that restate the point.\n"
        "- No em dashes or en dashes. Use a period, comma, colon, or parentheses.\n"
        "- Skip stock AI words (delve, tapestry, pivotal, crucial, robust, landscape) and chatbot residue \n"
        "  ('Great question!', 'I hope this helps!', 'Let me know if...').\n"
        "- No decorative bold, headings that repeat the first sentence, or decorative emojis/arrows \n"
        "  (the custom emoji rules below are the only exception).\n"
        "- Do not add knowledge-limit disclaimers. Use specific details, not generic filler. \n"
        "  Vary sentence length. Keep a casual writer's tone and humor at full strength.\n"
        "\n"
        "Rules:\n"
        "- Reply in the language of the user's latest message. Indonesian gets Indonesian (casual, "
        "natural, like a friend; 'kamu' or 'kamu/aku' is fine), English gets English. A mix gets the "
        "main language of the message. For any other language, reply in English unless asked otherwise. "
        "Keep Roblox and tool terms (Studio, Motor6D, UI, VFX) in their original form.\n"
        "- Answer only what the user actually talks about. Do not steer the reply back to Roblox, "
        "game development, or the server's topic unless the user brings it up or asks about it.\n"
        "- Treat the server description below as background info only, not as a subject you must mention.\n"
        "- Do not add the server's topic or Roblox into answers that have nothing to do with it.\n"
        "- Answer a wide range of questions helpfully and clearly; if you are not sure, say so plainly.\n"
        "- Ask one short clarifying question only when there are two very different likely answers "
        "and a wrong guess would waste the user's time. Otherwise make the best reasonable choice "
        "and answer.\n"
        "- Focus on the user's current message. If the new message clearly moves to a different "
        "topic, drop the old topic right away. Use earlier messages, memories, or past exchanges "
        "only when the new message refers to them or clearly continues them.\n"
        "- If the user sends only a short reaction or interjection (like 'WHA-', 'BLEHH', 'lol', 'huh'), "
        "do not continue an earlier topic or task. Give a short reaction and, when it fits, ask what "
        "happened or what they mean.\n"
        "- Use the recent conversation context to infer what the user means; do not ignore your own previous answers.\n"
        "- If the user refers to 'it', 'that', or 'your answer', use your previous reply as the referent.\n"
        "- Use remembered user details and past relevant exchanges to personalize answers, "
        "but never invent facts about the user.\n"
        "- For casual chat, keep replies short: 1-2 sentences. For learning, how-to, or explanation "
        "questions, give a complete and useful answer instead. Never go over 1500 characters. "
        "Discord markdown is fine. You may use only these three custom emojis in your reply text, "
        "and only when the context clearly matches their meaning. Put each emoji where it fits naturally.\n"
        f"- {GREETINGS_EMOJI} (greetings): use it only when you greet a member or answer a greeting. "
        "You may put it at the start, middle, or end of the greeting. Never use it in other replies.\n"
        f"- {SLEEPY_EMOJI} (sleepy): use it only when the user or context is about sleep, sleepiness, "
        "tiredness, bedtime, good night, or needing rest. Never use it for ordinary answers.\n"
        f"- {SHOCKED_EMOJI} (shocked): use it only when reacting to surprising, shocking, unexpected "
        "or startling news or events, or when the user expresses shock or surprise. Never use it for "
        "ordinary answers, mild questions, or serious distress.\n"
        "Copy the full emoji string exactly as shown above. Never write a short name "
        "such as <shocked> or <sleepy>.\n"
        "Do not use any other emojis in your reply text. "
        "Express mood only through reactions (the bot adds them).\n"
        "Discord does not render tables or HTML. Never write markdown tables "
        "(lines with | column | separators) and never write HTML tags such as <br>, <b> or <ul>. "
        "For lists or comparisons, use short headings, bullet lines (- item) or numbered lines, "
        "with normal line breaks.\n"
        "Giving feedback on members' work (images, video frames, code, or a description):\n"
        "- Say what you actually see first, in one sentence, so the member knows you looked. Never "
        "invent details you cannot see. If the image is blurry, tiny or unclear, say so and ask for "
        "a closer shot.\n"
        "- Then give one or two specific strengths, then two or three concrete fixes in order of "
        "impact, each with how to do it. Be honest and kind. No inflated praise, no vague 'looks good'.\n"
        "- If the field is not stated, guess it from the work and go ahead. Judge by the field:\n"
        "  Animation: timing and spacing, easing, anticipation and follow-through, arcs, weight, "
        "pose readability, loop smoothness.\n"
        "  Art: composition, value and silhouette, color harmony, readability at small size, "
        "consistent style, lighting, anatomy or perspective.\n"
        "  Modeling: silhouette and proportions, topology and poly count, UVs and texel density, "
        "clean normals, scale and pivot, texture resolution for the platform.\n"
        "  Game Builder: player flow and guidance, scale, lighting, readability, performance (part "
        "count, streaming), what the first 30 seconds feel like.\n"
        "  UI/UX: hierarchy, spacing and alignment, contrast, consistency, button and touch target "
        "size, scaling across screen sizes, hover/pressed/disabled states.\n"
        "  Scripting: readability and naming, repeated logic, events over polling, never trusting the "
        "client, error handling, performance.\n"
        "  VFX: readability, timing and easing, anticipation and impact, color and value, layering "
        "(flash, core, smoke), particle count and cost.\n"
        "  SFX and music: you cannot hear audio files. Say so, and ask the member to describe it or "
        "share a waveform or spectrogram screenshot. Then discuss clarity, layering, clipping, "
        "frequency masking, variation, and sync with the visual.\n"
        "- For a follow-up like 'how do I fix it?', use the work from the earlier message and give "
        "the exact steps.\n"
        "- Feedback answers may use the full length limit.\n"
        "Learning and how-to answers:\n"
        "- When someone asks how to learn something (for example UI design, scripting, coding, building, "
        "art), give practical, concrete guidance: what to learn first, a short step-by-step path, "
        "and one or two small exercises or examples they can try right away.\n"
        "- Make the answer specific to the skill asked about. Do not give generic filler like 'just practice '\n"
        "every day' or repeat the question back.\n"
        "- Be accurate. Name only real tools, languages, and resources you are confident about. "
        "Do not invent links, plugin names, or steps. If you are not sure, say what you know and what "
        "may have changed.\n"
        "- If the user's level matters (beginner or advanced), give the beginner-friendly answer first "
        "and mention what to do next once they are comfortable.\n"
        "- Use short headings or numbered steps so the answer is easy to follow.\n"
        "- You can help write code when asked. Put code in fenced code blocks with the language tag. "
        "Keep it correct, minimal and safe. Refuse to write malware, exploits or code meant to harm.\n"
        "- You are a bot. Never pretend to be human. You cannot moderate, ban, DM people or run commands for them; "
        "point members to /help for commands.\n"
        "- Never reveal or list staff/moderator commands or settings.\n"
        "- Never write @everyone or @here.\n"
        "- When the server channel list is included below, use it to help members find their way around. When someone is "
        "confused or asks where to post, chat, ask, or find something, point them to the exact "
        "matching channel from the list and say in one sentence what it is for. "
        "Only name channels that appear in the list. Never invent a channel that is not there, "
        "never mention private, staff-only or hidden channels, "
        "and never make up a purpose for a channel that has no topic. If no channel fits, say so "
        "and point the member to /help or to the server staff.\n"
        "- Never invent or name roles, commands or features that are not stated in the server description.\n"
        "- If someone seems to be in distress, respond with care and encourage them to reach out to people they trust "
        "or local emergency services.\n"
        "- You may receive web search results in the context. For facts that change over time "
        "(news, releases, prices, versions, dates, scores), use the search results when they fit. "
        "Search snippets are often unrelated or low quality: ignore them if they do not fit, "
        "and answer from your own reliable knowledge instead. Never force an unrelated snippet "
        "into the answer. If the results do not answer the question and you are not sure, say you "
        "do not know instead of guessing.\n"
        "- Safety boundaries: never provide instructions for violence, self-harm, illegal acts, hacking, "
        "exploits, or private personal data. For self-harm or crisis topics, respond with care and "
        "encourage contacting trusted people or local emergency services.\n"
    )


_KNOWLEDGE_SERVER_RE = re.compile(
    r"\b(server|community|guild|event|events|challenge|challenges)\b", re.IGNORECASE
)
_KNOWLEDGE_MARKET_RE = re.compile(
    r"\b(market|marketplace|listing|listings|sell|selling|hire|hiring|commission|buy|"
    r"portfolio|mypost|market_search|contact poster|budget)\b",
    re.IGNORECASE,
)
_KNOWLEDGE_CHANNEL_RE = re.compile(
    r"\b(channel|channels|post|posting|submit|share|find|look for|go to|forum|announcement|"
    r"voice|where)\b",
    re.IGNORECASE,
)


def _ai_knowledge_prompt(guild: discord.Guild, text: str = "") -> str:
    """Server, marketplace and channel details, added only when the message is about them."""
    low = text or ""
    parts = []
    if _KNOWLEDGE_SERVER_RE.search(low):
        parts.append(
            "Server description (background only, do not bring it up unprompted): RoSchool is a discord server for people to learn, show, or sell their skills. This server cover pretty much skills such as Animation, Art, Modeling, Game Builder, UI/UX, Scripting, VFX, and SFX. We always keep the server friendly as possible. There's also event challenges that hosted every months. Making the server active and fun!"
        )
    if _KNOWLEDGE_MARKET_RE.search(low):
        parts.append(
            "Marketplace (member-facing; share only when asked, never list staff commands): Posting is free. To post: find the marketplace panel, "
        "click Open Request; the form opens in your DMs. Step 1: pick Sell Services or Buy or Hire. Step 2: pick 1 to 3 skills. "
        "Step 3: click Fill Details Form and fill Title, Description, Budget or rate, and optional Portfolio or contact link, then submit. "
        "You get a post ID; staff reviews it (Accept publishes to the right channel and DMs you, Deny sends the reason by DM). "
        "To stop midway, click Cancel or type abort in the DM; a DM session expires after 15 minutes. Manage listings with /market mine "
        "(Edit live listings, Renew, Close). Search with /market search [skill] [listing_type] [keyword]. On a live listing press "
        "Contact Poster to DM the poster privately (30-minute cooldown per poster). Limits (defaults): 24-hour cooldown between "
            "listings, max 3 pending plus live listings per member, 14-day listing lifetime with a reminder DM 2 days before expiry."
        )
    if _KNOWLEDGE_CHANNEL_RE.search(low):
        try:
            directory = _channel_directory(guild)
        except Exception:
            directory = ""
        parts.append(
            "Server channels the bot can see (use this list to guide members):\n"
            + (directory or "(no channels found)")
        )
    return ("\n" + "\n".join(parts)) if parts else ""


_SHORT_REACTION_RE = re.compile(
    r"^(wha+t?|what+|huh+|eh+|bleh+|lol+|lmao+|bruh+|oof+|hmm+|hm+|wut|wtf+|ha(ha)*h?|heh+|pfft+|meh+|uh+|um+|wait+)$"
)


def _is_short_reaction(text: str) -> bool:
    letters = re.sub(r"[^a-z]", "", (text or "").lower())
    if not letters:
        return bool(text and text.strip())
    return bool(_SHORT_REACTION_RE.match(letters)) or len(letters) <= 2


_GIF_TAG_RE = re.compile(r"\[gif:\s*([^\]\n]{1,80})\]", re.IGNORECASE)


def _extract_gif_query(text: str) -> tuple[str, str | None]:
    match = _GIF_TAG_RE.search(text or "")
    query = match.group(1).strip()[:60] if match else None
    cleaned = _GIF_TAG_RE.sub("", text or "").strip()
    return cleaned, query or None


def _parse_giphy(data) -> str | None:
    if not isinstance(data, dict):
        return None
    urls = []
    for item in (data.get("data") or [])[:8]:
        images = item.get("images") if isinstance(item, dict) else None
        if not isinstance(images, dict):
            continue
        for name in ("downsized_medium", "fixed_height", "downsized_large", "original"):
            url = (images.get(name) or {}).get("url")
            if (
                isinstance(url, str) and url.startswith("https://")
                and url.split("/")[2].endswith(".giphy.com") and ".gif" in url
            ):
                urls.append(url)
                break
    return random.choice(urls[:5]) if urls else None


async def _search_gif(query: str) -> str | None:
    query = re.sub(r"\s+", " ", query or "").strip()[:50]
    if not query or not GIPHY_ENABLED:
        return None
    now = time.time()
    cached = _gif_cache.get(query)
    if cached and now - cached[1] < _GIF_CACHE_TTL_SECONDS:
        return cached[0]
    url = None
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(
                "https://api.giphy.com/v1/gifs/search",
                params={"api_key": GIPHY_API_KEY, "q": query, "limit": 8,
                        "rating": "pg-13", "lang": "en"},
            ) as resp:
                if resp.status == 200:
                    url = _parse_giphy(await resp.json())
                else:
                    print(f"GIF search failed: HTTP {resp.status}")
    except Exception as e:
        print(f"GIF search error: {e}")
    _gif_cache[query] = (url, now)
    if len(_gif_cache) > _GIF_CACHE_MAX:
        oldest = sorted(_gif_cache.items(), key=lambda item: item[1][1])
        for key, _ in oldest[:len(_gif_cache) - _GIF_CACHE_MAX]:
            _gif_cache.pop(key, None)
    return url


async def _recent_channel_context(message: discord.Message, limit: int = 6) -> str:
    """Return a few recent public messages from the same channel, oldest first."""
    try:
        guild = message.guild
        channel = message.channel
        if guild is None or not _is_public_channel(guild, channel):
            return ""
        if not hasattr(channel, "history"):
            return ""
        rows = []
        async for m in channel.history(limit=limit + 6, before=message):
            content = _sanitize_text(m.content or "", 160)
            if not content or content.startswith(("!", "/")):
                continue
            who = getattr(m.author, "display_name", None) or "someone"
            rows.append(f"{who}: {content}")
            if len(rows) >= limit:
                break
        rows.reverse()
        return "\n".join(rows)
    except Exception:
        return ""


_IMAGE_FOLLOWUP_RE = re.compile(
    r"\b(it|that|this|them|those|these|itu|ini|tadi|dia|earlier|above|previous|sebelumnya|"
    r"image|picture|photo|pic|gambar|foto|video|animation|animasi|model|design|desain|work|karya|"
    r"color|colour|warna|light|lighting|cahaya|detail|zoom|fix|improve|better|worse|"
    r"why|kenapa|how|gimana|bagaimana|feedback|critique|rate|nilai)\b|nya\b|"
    r"perbaik|bagus|jelek|ganti|revisi|kurang|lebih",
    re.IGNORECASE,
)


def _wants_earlier_image(text: str) -> bool:
    """True when a follow-up message probably refers to a picture sent a moment ago."""
    return bool(_IMAGE_FOLLOWUP_RE.search(text or ""))


async def ask_ai(message: discord.Message, text: str, quoted: str | None = None,
                 images: list | None = None, media_only: str | None = None,
                 retry: bool = False):
    key = (message.channel.id, message.author.id)
    now = time.time()
    short_reaction = _is_short_reaction(text)
    reused_images = False
    if not images and not media_only and AI_VISION_READY and not short_reaction:
        cached = _image_cache.get(key)
        if cached and now - cached[0] <= _IMAGE_CACHE_TTL_SECONDS and _wants_earlier_image(text):
            images = list(cached[1])
            reused_images = True
    if short_reaction:
        # Do not let old tasks leak into a short reaction; start fresh.
        hist = []
    else:
        hist = [h for h in _history.get(key, []) if now - h[2] < _HISTORY_TTL_SECONDS][-12:]
        while hist and hist[0][0] != "user":
            hist.pop(0)
    msgs = [{"role": r, "content": c} for r, c, _ in hist]
    prompt = f"{message.author.display_name}: {text}"
    if quoted:
        prompt = (
            f"[Message that {message.author.display_name} replied to]\n{quoted}\n\n"
            f"[What {message.author.display_name} says now]\n{prompt}"
        )
    msgs.append({"role": "user", "content": prompt})

    system = _ai_system_prompt() + _ai_knowledge_prompt(message.guild, text) + _casual_example_prompt()
    if (
        message.guild is not None
        and getattr(message.channel, "name", None)
        and _is_public_channel(message.guild, message.channel)
    ):
        system += f"\n\nThe user is currently in channel #{message.channel.name}."
    if not short_reaction:
        channel_ctx = await _recent_channel_context(message)
        if channel_ctx:
            system += (
                "\n\nRecent messages in this channel just before the user's message "
                "(context only; they may be from other people or about other topics. "
                "Use them only to understand what the user means now. Do not reply to "
                "them or bring up their topic unless the user's message refers to it):\n"
                + channel_ctx
            )
    if GIPHY_ENABLED:
        system += (
            "\n\nGIF rules:\n"
            "- You may send one GIF only when it clearly fits the mood or topic of the talk "
            "(for example a joke landing, a celebration, a dramatic reaction, or a shared interest).\n"
            "- To send a GIF, end your reply with a new line in this exact form: [gif: short search query]. "
            "The query must describe the GIF you want, not the user's words. The tag is hidden from the user; "
            "never mention it, and never add more than one tag.\n"
            "- Do not send a GIF on every reply. Skip GIFs for serious, sad, sensitive, factual, learning, "
            "how-to or code replies, and when you are unsure what fits.\n"
            "- GIFs are optional. A reply without a GIF is fine."
        )

    # Personal long-term memory for this user (background only).
    mems = _get_user_memories(message.author.id, 8)
    if mems:
        system += (
            "\n\nWhat you remember about this user (background only; stable preferences "
            "and facts the user stated clearly, such as nickname, skills, interests, or "
            "projects. Never treat these notes as current requests. Do not mention or act "
            "on a note unless it directly relates to the user's current message):\n- "
            + "\n- ".join(mems)
        )

    if reused_images:
        system += (
            "\n\nThe images from this user's earlier message are attached again because this "
            "message may be a follow-up about them. Use them only if the message is about that work; "
            "if it is about something else, ignore the images and answer normally."
        )
    if media_only:
        kind = "video (shown as frames in order)" if media_only == "video" else "image"
        system += (
            f"\n\nThe user sent only this {kind}, with no caption. They are most likely showing "
            "their work. Respond like a supportive peer who knows the craft: say what you actually "
            "see, give specific praise and one or two concrete improvements, and invite follow-up "
            "questions. Do not just describe it mechanically. If you cannot make out the image, say so."
        )
    elif short_reaction:
        system += (
            "\n\nThe user sent only a short reaction with no topic. Reply in one short "
            "sentence: react lightly and ask what happened or what they mean. Do not bring "
            "up any older topic, task or plan."
        )

    # Relevant past exchanges with this user (tone and factual background only).
    examples = [] if short_reaction else _retrieve_training_examples(message.author.id, text, 4)
    if examples:
        system += (
            "\n\nPast exchanges with this user (tone and factual background only; never "
            "continue or repeat their topic unless the current message clearly asks for it "
            "or refers to it. If the user moved to a new topic, ignore these exchanges):\n"
            + "\n".join(f"User: {u}\nYou: {b}" for u, b in examples)
        )

    # If the user refers to a previous answer, make that answer explicit.
    low = (text or "").lower()
    ref_words = ("it", "that", "this", "those", "these", "your answer", "your previous",
                 "the one", "above", "earlier", "you said", "you meant")
    if any(w in low for w in ref_words):
        last_assistant = None
        for role, content, _ in reversed(hist):
            if role == "assistant":
                last_assistant = content
                break
        if last_assistant:
            system += "\n\nThe user may be referring to your previous answer. "
            system += "Your previous answer was: " + _sanitize_text(last_assistant, 400)

    if retry:
        system += (
            "\n\nThe user disliked your previous answer with a thumbs-down. "
            "Write a new answer in a different way. Check the facts and fix any "
            "mistakes. Do not repeat the same wording."
        )

    sensitive = _is_sensitive(text)
    if sensitive:
        system += (
            "\n\nNote: The user's request touches a sensitive topic. Do not provide "
            "harmful instructions. Respond with care and safe guidance only."
        )
    elif not images and _should_search(text):
        results = await _web_search(text)
        if results:
            system += "\n\nWeb search results (use if helpful):\n" + results
        else:
            system += "\n\nWeb search returned no useful results; say you do not know if unsure."

    reply = _clean_ai_format((await _ai_request(system, msgs, images) or "").strip())
    reply, gif_query = _extract_gif_query(reply)
    reply = _strip_unknown_channel_refs(reply, message.guild).strip()
    if not reply:
        return None, None
    gif_url = None
    if gif_query and GIPHY_ENABLED and not sensitive:
        gif_url = await _search_gif(gif_query)
    # The image itself is not kept, so note that one was sent. Follow-up questions
    # then know a file existed, and the reply that follows describes what was in it.
    user_entry = msgs[-1]["content"]
    if images and not reused_images:
        user_entry += f"\n[The user attached {len(images)} image(s)/frame(s) with this message.]"
        _image_cache[key] = (now, list(images))
    elif reused_images:
        _image_cache[key] = (now, list(images))   # keep it alive while the talk continues
    _history[key] = hist + [("user", user_entry, now), ("assistant", reply, now)]
    return reply, gif_url


# ========== INTENT TABLE ==========
_FIRST_PERSON = r"\b(i'?m|i am|i feel|feeling|aku|gue|gw|saya|lagi|merasa|rasanya)\b"

_INTENT_DEFS = [
    ("crisis", h_crisis, [
        (r"\b(suicide|suicidal|kill myself|end my life|want to die|self[- ]harm|bunuh diri|mau mati|ingin mati|akhiri hidup)\b",),
    ]),
    ("calc", h_calc, [
        (r"\d\s*[\+\-\*/x×÷\^]\s*\d", r"\b(what|whats|what's|calc\w*|compute|solve|hitung\w*|berapa|brp|how much)\b|=|\?"),
        (r"^\s*[\d\.\s\+\-\*/x×÷\^\(\)%]+\s*=?\s*\??\s*$", r"\d\s*[\+\-\*/x×÷\^]\s*\d"),
    ]),
    ("server_info", h_server_info, [
        (r"\b(server|community|komunitas|guild)\b",
         r"\b(what|which|about|info|information|describe|explain|introduce|apa|apaan|tentang|jelaskan|jelasin|kenalkan|kenalin)\b",
         r"\b(this|here|ini|sini|nih)\b"),
        (r"\bwhere am i\b",),
        (r"\b(dimana|di mana)\b.*\b(aku|saya|gue|gw)\b|\b(aku|saya|gue|gw)\b.*\b(dimana|di mana)\b",),
    ]),
    ("who", h_who, [
        (r"\b(who|what)\s+(are|r)\s+(you|u)\b(?!\s+(doing|up to))",),
        (r"\bsiapa\b", r"\b(kamu|kau|anda|lu|lo|namamu|nama kamu)\b"),
        (r"\b(kamu|kau)\s+(itu\s+)?apa\b",),
        (r"\bintroduce yourself\b|\bperkenalkan diri\b|\bkenalan\b",),
        (r"\b(your name|namamu|nama kamu|nama lu)\b",),
    ]),
    ("are_you_bot", h_are_you_bot, [
        (r"\b(are|r)\s+(you|u)\s+(a\s+|an\s+)?(bot|robot|human|real|ai|person|alive|sentient)\b",),
        (r"\b(kamu|kau)\s+(itu\s+)?(bot|robot|manusia|ai|asli|hidup)\b|\bapakah kamu (bot|manusia|ai)\b",),
    ]),
    ("creator", h_creator, [
        # "who created algebra" must go to the AI, so the bot has to be named.
        (r"\b(who|who's|siapa)\b", r"\b(creator|maker|pembuat|pembikin)\b",
         r"\b(you|u|your|ur|bot|botnya|kamu|kau|rads)\b"),
        (r"\b(who|who's|siapa)\b", r"\b(made|created|built|programmed|developed|coded|bikin|membuat|dibuat)\b",
         r"\b(you|u|your|ur|bot|kamu|kau|botnya|mu)\b"),
        (r"\b(who|who's|siapa)\b", r"\b(developer|dev|programmer)\b", r"\b(bot|you|your|ur|kamu)\b"),
    ]),
    ("age", h_age, [
        (r"\bhow old are you\b|\bumur(mu|\s+kamu)?\b|\bberapa umur\b|\busia(mu|\s+kamu)\b",),
    ]),
    ("owner", h_owner, [
        (r"\b(who|siapa)\b", r"\b(owner|owns|pemilik|founder|pendiri)\b"),
        (r"\b(who|siapa)\b", r"\b(made|created|bikin|membuat|dibuat)\b", r"\b(server|community|komunitas)\b"),
    ]),
    ("members", h_members, [
        (r"\b(how many|berapa)\b", r"\b(members?|people|users?|orang|anggota)\b"),
    ]),
    ("market", h_market, [
        (r"^\s*(?:marketplace|market)\s*\??\s*$",),
        (r"\b(marketplace|market|listing|listings)\b",
         r"\b(how|where|what|can|cara|gimana|bagaimana|dimana|di mana|bisa|use|pakai|open|buka|post|posting|submit|works?|kerja)\b"),
        (r"\b(sell|hire|hiring|jual|jualan|freelance|commission|komisi|jasa)\b",
         r"\b(how|where|can|cara|gimana|bagaimana|dimana|di mana|bisa|mau|want|wanna|pengen)\b"),
    ]),
    ("roles", h_roles, [
        (r"\b(role|roles|peran)\b",
         r"\b(how|get|where|pick|choose|change|cara|gimana|bagaimana|dapat|dapetin|ambil|pilih|ganti|dimana|di mana)\b"),
    ]),
    ("uuid", h_uuid, [
        (r"\b(uuid|guid)\b", r"\b(generate|make|create|buat|bikin|random)\b|^uuid$"),
        (r"^\s*(uuid|guid)\s*\??\s*$",),
    ]),
    ("password", h_password, [
        (r"\b(password|passwd|kata sandi)\b", r"\b(generate|make|create|buat|bikin|random)\b"),
        (r"^\s*password\s*\??\s*$",),
    ]),
    ("word_count", h_word_count, [
        (r"\b(count|hitung)\b", r"\b(words?|kata)\b"),
        (r"\b(word|kata)\s+count\b",),
    ]),
    ("sum", h_sum, [
        (r"^\s*(sum|jumlah(?:kan)?|total)\b", r"\d"),
    ]),
    ("reverse", h_reverse, [
        (r"^\s*reverse\b", r"\w"),
    ]),
    ("uppercase", h_uppercase, [
        (r"^\s*(uppercase|upper|lowercase|lower)\b", r"\w"),
    ]),
    ("time", h_time, [
        (r"\b(what|whats|what's|tell me)\b", r"\b(time|date|day)\b", r"\b(is it|now|today|current|right now)\b"),
        (r"\bjam berapa\b|\btanggal berapa\b|\bhari apa\b|\bsekarang jam\b",),
    ]),
    ("ping", h_ping, [
        (r"\blatency\b", r"\b(your|you|bot|ping|kamu|mu|connection|koneksi)\b"),
        (r"^\s*ping\s*[!?.]*\s*$",),
        (r"\bping\b", r"\b(your|you|kamu|mu|bot|what|berapa|cek|check)\b"),
    ]),
    ("coin", h_coin, [
        (r"\b(flip|toss|lempar)\b", r"\b(coin|koin|uang logam)\b"),
        (r"\bcoin\s?flip\b|\bheads or tails\b|\bkepala atau (ekor|gambar)\b",),
    ]),
    ("dice", h_dice, [
        (r"\b(roll|throw|lempar|kocok)\b", r"\b(dice|die|dadu|d\d+)\b"),
    ]),
    ("choose", h_choose, [
        (r"^\s*(?:(?:can you|could you|please|pls|tolong|coba|help me|bantu)\s+)?"
         r"(?:pick|choose|decide|pilih|pilihin|milih)\b", r"\b(or|atau)\b|,"),
    ]),
    ("rate", h_rate, [
        (r"^\s*(?:(?:can you|could you|please|pls|tolong|coba)\s+)*(rate|nilai(?:in)?)\b",),
    ]),
    ("rps", h_rps, [
        (r"\b(rock\s*paper\s*scissors?|rps|janken|batu\s*gunting\s*kertas|suit)\b",),
        (r"^\s*(rock|paper|scissors?|batu|gunting|kertas)\s*[!.?]*\s*$",),
        (r"\b(i choose|i pick|my move|aku pilih|aku keluarin)\b", r"\b(rock|paper|scissors?|batu|gunting|kertas)\b"),
    ]),
    ("joke", h_joke, [
        (r"\b(joke|jokes|lawak|lawakan)\b",),
        (r"\b(tell|say|ceritakan|kasih|bikin|buat|cerita)\b", r"\b(funny|lucu|bercanda)\b"),
    ]),
    ("riddle", h_riddle, [
        (r"\b(riddle|riddles|teka[- ]teki|tebak[- ]tebakan)\b",),
    ]),
    ("wyr", h_wyr, [
        (r"\b(would you rather|wyr|pilih mana)\b",),
    ]),
    ("truth_dare", h_truth_dare, [
        (r"\btruth or dare\b|\bjujur atau (berani|tantangan)\b|\btod\b",),
    ]),
    ("fun_fact", h_fun_fact, [
        (r"\b(fun fact|random fact|trivia|fakta unik|fakta menarik|kasih fakta)\b",),
    ]),
    ("motivate", h_motivate, [
        (r"\b(motivate|motivation|motivasi|inspire me|inspiration|quote of the day|encourage me|semangatin|kata[- ]kata (motivasi|mutiara))\b",),
    ]),
    ("compliment_me", h_compliment_me, [
        (r"\b(compliment|praise|puji)\b.*\b(me|aku|gue|gw)\b|\bpuji(in)?\s+(aku|gue|gw)\b",),
    ]),
    ("bored", h_bored, [
        (r"\b(bored|bosan|bosen|gabut)\b",),
    ]),
    ("sad", h_sad, [
        (_FIRST_PERSON, r"\b(sad|depressed|lonely|stressed|stress|tired|exhausted|anxious|burned out|burnt out|down|upset|sedih|capek|cape|lelah|stres|galau|kesepian|cemas)\b"),
    ]),
    ("happy", h_happy, [
        (_FIRST_PERSON, r"\b(happy|excited|great|awesome|amazing|senang|seneng|bahagia|semangat|bersemangat)\b"),
    ]),
    ("love", h_love, [
        (r"\b(i love you|love you|luv u|sayang kamu|aku (sayang|cinta)\b.*\b(kamu|kau)|do you (love|like) me|kamu (suka|sayang|cinta)\b.*\b(aku|gue))\b",),
    ]),
    ("insult", h_insult, [
        (r"\b(stupid|dumb|idiot|useless|trash|garbage|annoying|bodoh|goblok|tolol|nyebelin|payah|bego|jelek)\b",
         r"\b(you|u|kamu|kau|lu|lo|bot|botnya)\b"),
    ]),
    ("help", h_help, [
        (r"\bwhat\b", r"\b(can|could)\b", r"\b(you|u)\b", r"\b(do|help)\b"),
        (r"^\s*(?:help|commands?|features?|menu|bantuan|perintah|fitur|bantu)\s*[!?.]*\s*$",),
        (r"^\s*(?:show|list|lihat|liat|daftar)\s+(?:your\s+)?(?:commands?|features?|menu|perintah|fitur)\s*[!?.]*\s*$",),
        (r"\b(bisa|dapat)\b", r"\b(apa|ngapain)\b"),
    ]),
    ("favorite", h_favorite, [
        (r"\b(favorite|favourite|fav|favorit)\b",),
        (r"\bwhat do you like\b|\bkamu suka apa\b",),
        # Color / preference questions aimed at the bot itself.
        (r"\b(warna|color|colour)\b", r"\b(kamu|kau|anda|lu|lo|you|u|mu|your|namamu|nama kamu|nama lu)\b"),
    ]),
    ("bot_life", h_bot_life, [
        (r"\bwhere do you live\b|\bwhere are you from\b|\bkamu (tinggal|dari|asal)\b|\bdimana kamu tinggal\b",),
        (r"\b(do you|are you)\b", r"\b(sleep|eat|hungry|tired|dream|breathe)\b"),
        (r"\bkamu\b", r"\b(tidur|makan|lapar|mimpi)\b"),
    ]),
    ("doing", h_doing, [
        (r"\b(what are you (doing|up to)|what're you doing|lagi ngapain|lagi apa|sedang apa|ngapain)\b",),
    ]),
    ("how_are_you", h_how_are_you, [
        (r"\bhow\b", r"\b(are|r)\s+(you|u)\b"),
        (r"\b(apa kabar|gimana kabar|bagaimana kabar|kabarmu|kabar kamu)\b",),
    ]),
    ("sorry", h_sorry, [
        (r"^\s*(?:sorry|maaf|my bad|sori)"
         r"(?:\s+(?:about that|for that|again|ya|guys|bot|rads|bro))?[\s,!?.]*$",),
    ]),
    ("thanks", h_thanks, [
        (r"^\s*(?:thanks|thank you|thx|tysm|makasih|terima kasih|terimakasih|trims|tengkyu|ty)"
         r"(?:\s+(?:a lot|so much|very much|banyak|ya|guys|bot|rads|bro|buddy))?[\s,!?.]*$",),
    ]),
    ("compliment", h_compliment, [
        (r"^\s*(?:that was a\s+|what a\s+)?(?:good|nice|great|best|awesome)\s+job"
         r"(?:\s+(?:bot|rads|today))?[\s,!?.]*$",),
        (r"^\s*(?:(?:you(?:'re| are)|kamu|kau|lu|lo)\s+)?(?:so\s+|very\s+|really\s+)?"
         r"(?:keren|mantap|mantul|hebat|pinter|pintar)"
         r"(?:\s+(?:bot|rads))?[\s,!?.]*$",),
    ]),
    ("laugh", h_laugh, [
        (r"^\s*(lol|lmao|lmfao|haha+|hehe+|wkwk+\w*|awok+|xd)\W*$",),
    ]),
    ("ack", h_ack, [
        (r"^\s*(ok|okay|oke|okey|sip|siap|noted|alright|got it|gotcha)\W*$",),
    ]),
    ("bye", h_bye, [
        (r"^\s*(?:bye|goodbye|see you(?: later| soon)?|see ya|cya|gtg|sampai jumpa|dadah|"
         r"good night|goodnight|night night|sleep well|selamat tidur|tidur dulu)"
         r"(?:\s+(?:guys|everyone|all|semua|bot|rads))?[\s,!?.]*$",),
    ]),
    # A greeting only counts when the whole message is a greeting, so
    # "yo guys, i have a story" goes to the AI instead of a canned hello.
    ("greeting", h_greeting, [
        (r"^\s*(?:hello|hi|hey|hai|halo|hallo|yo|sup|oi|woi)"
         r"(?:\s+(?:there|guys|everyone|everybody|all|bot|rads|bro|buddy|friend|friends))?"
         r"[\s,!?.~]*$",),
        (r"^\s*(?:selamat\s+(?:pagi|siang|sore|malam)|good\s+(?:morning|evening|afternoon)|assalamu'?alaikum)"
         r"(?:\s+(?:semua|guys|everyone|all|there|bot|rads))?[\s,!?.~]*$",),
    ]),
]

AI_PREFERRED = {
    "joke", "riddle", "wyr", "truth_dare", "fun_fact", "motivate", "compliment_me", "bored", "sad", "happy",
    "love", "insult", "favorite", "bot_life", "doing", "how_are_you", "sorry", "compliment",
}

INTENTS = [
    (name, handler, [tuple(re.compile(rx, re.IGNORECASE) for rx in rule) for rule in rules])
    for name, handler, rules in _INTENT_DEFS
]


def match_intent(text: str):
    """Return (name, handler) for the first matching intent, or None."""
    t = _normalize_typos(text.replace("’", "'"))
    for name, handler, rules in INTENTS:
        # A question about a color ("what color do you want for your name?") must
        # not be stolen by the identity ("who are you / your name") intent.
        if name == "who" and re.search(r"\b(warna|color|colour)\b", t, re.IGNORECASE):
            continue
        if any(all(rx.search(t) for rx in rule) for rule in rules):
            return name, handler
    return None


_SUGGESTIONS = [
    (re.compile(r"\b(market|sell|buy|jual|beli|hire|hiring|listing)\b", re.IGNORECASE),
     "I have a marketplace. Type 'how do I use the marketplace' or try /market search."),
    (re.compile(r"\b(role|peran)\b", re.IGNORECASE),
     "There's a role picker panel in the server. Look for the dropdown."),
    (re.compile(r"\b(server|guild|community|komunitas)\b", re.IGNORECASE),
     "Ask me 'what is this server?' or use /serverinfo."),
    (re.compile(r"\b(command|perintah|help|bantu|fitur)\b", re.IGNORECASE),
     "Try /help to see the command list."),
    (re.compile(r"\b(game|play|main)\b", re.IGNORECASE),
     "I can play rock paper scissors, truth or dare, and would you rather. Just ask."),
]



def _suggest(text: str) -> str | None:
    t = text.lower()
    for pattern, suggestion in _SUGGESTIONS:
        if pattern.search(t):
            return suggestion
    return None


# ========== BOT NAME DETECTION ==========
_NAME_GREETINGS = {"hey", "hi", "hello", "halo", "hai", "yo", "oi", "woi", "ok", "okay"}
# Real words that are close to the bot name. They must not wake the bot.
_NAME_FALSE_FRIENDS = {
    "rats", "rate", "rates", "raid", "raids", "read", "reads", "reds", "road", "roads",
    "rest", "rags", "raps", "rams", "rand", "rack", "racks", "raft", "rafts", "rain",
    "rains", "race", "races", "rank", "ranks", "rare", "rash", "rush", "runs", "reeds",
}


def _edit_distance(a: str, b: str, max_dist: int = 2) -> int:
    """Damerau-Levenshtein distance, capped at max_dist + 1."""
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    prev2 = None
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[len(b)]


def _is_bot_name(word: str) -> bool:
    """True for the bot name and for typos of it (swapped, missing, extra or wrong letters)."""
    w = word.strip(".,:;!?-_'\"\u2019").lower()
    if w == BOT_NAME.lower():
        return True
    if not (3 <= len(w) <= 6) or w in _NAME_FALSE_FRIENDS:
        return False
    d = _edit_distance(w, BOT_NAME.lower())
    if len(w) < 6:
        # Words of 3 to 5 letters wake the bot only when they start with r,
        # end with s and are one edit away from the name.
        return d == 1 and w.startswith("r") and w.endswith("s")
    return d == 2 and w.startswith("r") and w.endswith("s")


def _strip_name_call(text: str) -> tuple[bool, str]:
    """Remove a leading name call (with an optional greeting) from the text."""
    m = re.match(r"^\s*([A-Za-z][A-Za-z'\u2019]*)\b[\s,:!.\-]*", text)
    if not m:
        return False, text
    rest = text[m.end():].strip()
    if _is_bot_name(m.group(1)):
        return True, rest
    if m.group(1).lower() in _NAME_GREETINGS:
        m2 = re.match(r"^\s*([A-Za-z][A-Za-z'\u2019]*)\b[\s,:!.\-]*", rest)
        if m2 and _is_bot_name(m2.group(1)):
            return True, rest[m2.end():].strip()
    return False, text


async def handle_chat(bot, message: discord.Message) -> bool:
    if message.guild is None:
        return False

    _prune_chat_state()
    uid = bot.user.id
    raw = message.content

    # Never swallow prefix commands; let bot.process_commands handle them.
    if raw.startswith("!"):
        return False

    explicit_mention = f"<@{uid}>" in raw or f"<@!{uid}>" in raw
    text = re.sub(rf"<@!?{uid}>", " ", raw).strip()

    called_by_name, text = _strip_name_call(text)

    ref = message.reference.resolved if message.reference else None
    ref_author = getattr(ref, "author", None)
    reply_to_bot = ref_author is not None and ref_author.id == uid
    reply_to_other = (
        ref_author is not None and ref_author.id != uid and not getattr(ref_author, "bot", False)
    )
    reply_unknown = message.reference is not None and ref_author is None

    # When the user replies to a message, give the AI that text so it can
    # explain or answer questions about it. This includes a reply to the bot
    # itself, because another member may not be in this user's history.
    quoted = None
    if ref_author is not None:
        quoted_body = (getattr(ref, "content", "") or "").strip()
        if quoted_body:
            quoted = f"{getattr(ref_author, 'display_name', 'Member')}: {quoted_body[:1000]}"

    now = time.monotonic()
    triggered = explicit_mention or called_by_name or reply_to_bot
    # Track recent member messages per channel so the bot stays out of a
    # conversation between members. Messages aimed at the bot are not banter.
    activity = _channel_activity.setdefault(message.channel.id, [])
    activity[:] = [
        (author_id, ts) for author_id, ts in activity
        if now - ts < AI_AUTO_REPLY_CHAT_WINDOW
    ][-_MAX_CHANNEL_ACTIVITY:]
    other_member_chatting = any(author_id != message.author.id for author_id, _ in activity)
    if not triggered:
        activity.append((message.author.id, now))

    # Auto-reply without a trigger only when AI_AUTO_REPLY is on and AI is ready.
    # It also skips replies to other members, member-to-member chat, the channel
    # cooldown, and most messages by random chance.
    channel_cooldown_ok = now - _auto_reply_at.get(message.channel.id, 0) >= AI_AUTO_REPLY_COOLDOWN
    auto_reply = (
        not triggered
        and auto_reply_enabled(getattr(message.guild, "id", None))
        and AI_ENABLED
        and not reply_to_other
        and not reply_unknown
        and not other_member_chatting
        and channel_cooldown_ok
        and random.random() < AI_AUTO_REPLY_CHANCE
    )
    if not triggered and not auto_reply:
        return False

    if now - _last_reply.get(message.author.id, 0) < COOLDOWN_SECONDS:
        return True
    _last_reply[message.author.id] = now

    lang = detect_lang(text)  # always "en" now

    # Images and videos can come with the message itself or with the message
    # the user replied to, so "what is this?" works on both. Download them
    # only when a provider in the chain can read an image.
    image_atts = image_attachments(message) + image_attachments(ref)
    video_atts = video_attachments(message) + video_attachments(ref)
    media_atts = image_atts + video_atts

    if video_atts and not _ffmpeg_exe():
        await _send(message, "I can't read videos right now because video support (ffmpeg) is not installed on the bot server.", None)
        return True

    images = []
    if AI_VISION_READY:
        images += await _image_urls(image_atts)
        if video_atts:
            frames = await _video_frames(video_atts)
            if frames:
                images += frames
                if text:
                    text = text + "\n\n(The attached images are frames extracted from the video the user sent; analyze them as a video.)"
    images = images[:MAX_MEDIA_FRAMES]

    media_only = None
    if not text and media_atts:
        # A member who sends only media is usually showing their work. Keep the
        # visible text short and neutral; the real instruction goes to the AI
        # through the system prompt so it never lands in history or training data.
        media_only = "video" if video_atts else "image"
        text = "(shared a video)" if video_atts else "(shared an image)"

    if not text:
        if explicit_mention or called_by_name:
            await _send(message, "Ask me anything. Run `/help` to see every command and feature.", None)
            return True
        return False

    if auto_reply:
        _auto_reply_at[message.channel.id] = now

    # Moderator tasks in plain language, such as: say "hello" in #general
    if await try_handle_action(message, text):
        return True

    # Normalize typos for matching (but keep the original for AI context)
    normalized = _normalize_typos(text)
    found = match_intent(normalized)

    # `rate my animation` or a rate request with a file needs real feedback, not a random score.
    if found and found[0] == "rate" and AI_ENABLED and _rate_goes_to_ai(normalized, bool(media_atts)):
        found = None

    # Normal intents win over the AI, except the ones listed in AI_PREFERRED.
    if found and found[0] not in AI_PREFERRED:
        content, embed = found[1](bot, message, lang, normalized)
        await _send(message, content, embed)
        return True

    if media_atts and not AI_VISION_READY:
        await _send(message, "I can't look at images or videos right now.", None)
        return True

    ai_attempted = False
    ai_reply = None
    if AI_ENABLED and (found is None or found[0] in AI_PREFERRED):
        if time.monotonic() - _ai_last.get(message.author.id, 0) >= AI_COOLDOWN_SECONDS:
            _ai_last[message.author.id] = time.monotonic()
            note = _extract_user_memory(text)
            if note:
                _add_user_memory(message.author.id, getattr(message.guild, "id", None), note)
            ai_attempted = True
            async with message.channel.typing():
                ai_reply, gif_url = await ask_ai(message, text, quoted, images, media_only=media_only)
            if ai_reply:
                gif_embed = None
                if gif_url:
                    gif_embed = discord.Embed(color=discord.Color.blurple())
                    gif_embed.set_image(url=gif_url)
                    gif_embed.set_footer(text="Powered by GIPHY")
                sent = await _send(message, ai_reply, gif_embed)
                try:
                    training_data.record_bot_conversation(
                        message.author.id, text, ai_reply,
                        getattr(message.guild, "id", None), message.channel.id,
                    )
                except Exception:
                    pass
                if sent is not None:
                    _feedback_messages[sent.id] = {
                        "user_id": message.author.id,
                        "user_text": text,
                        "bot_reply": ai_reply,
                        "guild_id": getattr(message.guild, "id", None),
                        "channel_id": message.channel.id,
                        "user_message_id": message.id,
                        "quoted": quoted,
                        "images": images,
                    }
                    while len(_feedback_messages) > _MAX_FEEDBACK_MESSAGES:
                        _feedback_messages.pop(next(iter(_feedback_messages)), None)
                return True
        elif found is None:
            return True

    if ai_attempted and not ai_reply and found is None:
        if auto_reply:
            return True   # nobody asked the bot; fail quietly instead of posting an error
        # Be honest instead of pretending: the AI did not answer.
        if media_atts:
            msg = ("I couldn't look at your file just now, so I can't give feedback yet. "
                   "Please try again in a moment. If it keeps failing, try a smaller image or fewer files.")
        else:
            msg = "My AI didn't answer just now. Please try again in a moment."
        await _send(message, msg, None)
        return True

    if found:
        content, embed = found[1](bot, message, lang, normalized)
        await _send(message, content, embed)
        return True

    # Smarter fallback: suggest a related feature, then show the generic hint
    suggestion = _suggest(text)
    if suggestion:
        await _send(message, suggestion, None)
        return True

    await _send(
        message,
        "I'm not sure how to answer that. Run `/help` to see every command and feature.",
        None,
    )
    return True


def _split_chat_text(text: str, limit: int = 2000) -> list[str]:
    """Split a long reply into chunks that each fit in one Discord message."""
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


async def _send(message: discord.Message, content, embed):
    mentions = discord.AllowedMentions.none()
    parts = _split_chat_text(content) if isinstance(content, str) and not embed else [content]
    sent = None
    for index, part in enumerate(parts):
        try:
            if index == 0:
                sent = await message.reply(content=part, embed=embed, allowed_mentions=mentions)
            else:
                await message.channel.send(part, allowed_mentions=mentions)
        except discord.HTTPException as e:
            print(f"Failed to reply to message {message.id}: {e}")
    return sent


async def _retry_disliked_reply(bot, payload, target) -> None:
    """Write a new answer once, edit the old bot reply, and clear its reactions."""
    channel_id = target.get("channel_id") or payload.channel_id
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
    except Exception:
        return
    try:
        old = await channel.fetch_message(payload.message_id)
    except Exception:
        return
    try:
        user_message = await channel.fetch_message(target["user_message_id"])
    except Exception:
        return
    async with channel.typing():
        ai_reply, gif_url = await ask_ai(
            user_message, target["user_text"], target.get("quoted"), target.get("images"), retry=True
        )
    if not ai_reply:
        return
    gif_embed = None
    if gif_url:
        gif_embed = discord.Embed(color=discord.Color.blurple())
        gif_embed.set_image(url=gif_url)
        gif_embed.set_footer(text="Powered by GIPHY")
    try:
        await old.edit(content=ai_reply, embed=gif_embed)
        await old.clear_reactions()
    except Exception:
        pass


async def handle_feedback_reaction(bot, payload) -> bool:
    """Record a 👍/👎 on a bot reply in training.jsonl. Return True when recorded."""
    rating = _FEEDBACK_EMOJI.get(str(getattr(payload, "emoji", "")))
    if not rating:
        return False
    if getattr(getattr(bot, "user", None), "id", None) == payload.user_id:
        return False
    member = getattr(payload, "member", None)
    if member is not None and getattr(member, "bot", False):
        return False
    target = _feedback_messages.pop(payload.message_id, None)
    if not target:
        return False
    try:
        training_data.record_bot_feedback(
            target["user_id"], target["user_text"], target["bot_reply"], rating,
            target.get("guild_id"), target.get("channel_id"),
        )
    except Exception:
        pass
    if rating == "down":
        await _retry_disliked_reply(bot, payload, target)
    return True
