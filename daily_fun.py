"""Entertainment features for RaDS members: daily quiz and random fun.

Moderators send content with slash commands. Members answer by replying to
the bot's message. Scores are kept per calendar month.
"""
import asyncio
import json
import random
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

from market import DB_NAME, get_setting, set_setting, get_text_setting, set_text_setting


# ---------- database ----------

def migrate_fun_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS fun_quiz_questions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        message_id INTEGER,
        author_id INTEGER NOT NULL,
        question TEXT NOT NULL,
        keywords TEXT NOT NULL,
        points INTEGER NOT NULL DEFAULT 10,
        created_at INTEGER NOT NULL,
        month_key TEXT NOT NULL
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS fun_quiz_answers (
        question_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        answer TEXT NOT NULL,
        is_correct INTEGER NOT NULL,
        answered_at INTEGER NOT NULL,
        PRIMARY KEY (question_id, user_id)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS fun_quiz_scores (
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        month_key TEXT NOT NULL,
        points INTEGER NOT NULL DEFAULT 0,
        correct INTEGER NOT NULL DEFAULT 0,
        answered INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, month_key)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS fun_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        message_id INTEGER,
        author_id INTEGER NOT NULL,
        kind TEXT NOT NULL,
        content TEXT NOT NULL,
        answer TEXT,
        keywords TEXT,
        revealed INTEGER NOT NULL DEFAULT 0,
        first_correct_user_id INTEGER,
        created_at INTEGER NOT NULL
    )''')


def _connect():
    return sqlite3.connect(DB_NAME, timeout=10)


def _now():
    return int(time.time())


def _month_key(ts=None):
    dt = datetime.fromtimestamp(ts or time.time(), tz=timezone.utc)
    return dt.strftime("%Y-%m")


def _normalize(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _grade(answer, keywords):
    text = _normalize(answer)
    if not text:
        return False
    return any(_normalize(kw) and _normalize(kw) in text for kw in (keywords or []))


def _extract_json(raw):
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            data = json.loads(cand)
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return None


# ---------- content ----------

QUIZ_TOPICS = [
    "general knowledge",
    "animation",
    "art and design",
    "UI and UX design",
    "sound effects and audio",
    "science",
    "history",
    "geography",
    "technology",
    "movies and games",
]

SAMPLE_QUIZ = [
    {"question": "What planet is known as the Red Planet?", "keywords": ["mars"]},
    {"question": "How many sides does a hexagon have?", "keywords": ["six", "6"]},
    {"question": "What is the capital city of Japan?", "keywords": ["tokyo"]},
    {"question": "Which ocean is the largest on Earth?", "keywords": ["pacific"]},
    {"question": "What gas do plants take in from the air?", "keywords": ["carbon dioxide", "co2"]},
    {"question": "Who painted the Mona Lisa?", "keywords": ["leonardo", "da vinci", "leonardo da vinci"]},
    {"question": "What is H2O commonly known as?", "keywords": ["water"]},
    {"question": "How many continents are there on Earth?", "keywords": ["seven", "7"]},
    {"question": "Which animation studio created Toy Story?", "keywords": ["pixar"]},
    {"question": "What does UI stand for?", "keywords": ["user interface"]},
    {"question": "Which file format is commonly used for short sound effects in games?", "keywords": ["wav", "wave"]},
    {"question": "Which color model uses red, green, and blue?", "keywords": ["rgb"]},
]

SAMPLE_RIDDLES = [
    {"riddle": "I speak without a mouth and hear without ears. What am I?", "answer": "echo", "keywords": ["echo"]},
    {"riddle": "What has keys but can't open locks?", "answer": "piano", "keywords": ["piano"]},
    {"riddle": "I'm tall when I'm young and short when I'm old. What am I?", "answer": "candle", "keywords": ["candle"]},
    {"riddle": "What gets wetter as it dries?", "answer": "towel", "keywords": ["towel"]},
]

SAMPLE_FACTS = [
    "Honey never spoils. Archaeologists have found pots of honey in ancient Egyptian tombs that are over 3,000 years old and still edible.",
    "A group of flamingos is called a 'flamboyance'.",
    "Octopuses have three hearts and blue blood.",
    "Bananas are berries, but strawberries are not.",
    "The Eiffel Tower can be 15 cm taller during hot summer days because of thermal expansion.",
]

SAMPLE_OPINIONS = [
    "If you could only eat one food for the rest of your life, what would it be?",
    "What is a small thing that makes your day better?",
    "Would you rather explore space or the deep ocean?",
    "What is the best way to spend a free weekend?",
    "Which skill do you wish you had learned earlier?",
]


def _quiz_topic(topic):
    text = (topic or "").strip()
    if not text or text.lower() in ("random", "__random__", "acak"):
        return random.choice(QUIZ_TOPICS)
    return text


async def _generate_quiz_question(topic):
    chosen_topic = _quiz_topic(topic)
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = (
                "Create one short quiz question in English. "
                "Return ONLY JSON: {\"question\": \"...\", \"keywords\": [\"...\"]}. "
                "The question should be answerable in one short sentence. "
                "Keywords are 3 to 6 short acceptable answers or key words. "
                "Vary the subject. Do not always ask about country capitals or geography. "
                "Use the requested topic. Animation, art, UI/UX, and sound effects are valid topics."
            )
            user_msg = f"Topic: {chosen_topic}."
            raw = await chat._ai_request(system, [{"role": "user", "content": user_msg}])
            data = _extract_json(raw)
            if isinstance(data, dict) and data.get("question") and isinstance(data.get("keywords"), list):
                kws = [str(k).strip().lower() for k in data["keywords"] if str(k).strip()]
                if kws:
                    return str(data["question"]).strip(), kws
    except Exception as e:
        print(f"Daily quiz AI failed: {e}")
    # Fall back to a sample that matches the chosen topic when possible.
    topic_lower = chosen_topic.lower()
    matching = [q for q in SAMPLE_QUIZ if any(word in q["question"].lower() for word in topic_lower.split())]
    q = random.choice(matching or SAMPLE_QUIZ)
    return q["question"], list(q["keywords"])


async def _generate_riddle():
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = (
                "Create one short riddle in English. "
                "Return ONLY JSON: {\"riddle\": \"...\", \"answer\": \"...\", \"keywords\": [\"...\"]}."
            )
            raw = await chat._ai_request(system, [{"role": "user", "content": "Make a fun riddle."}])
            data = _extract_json(raw)
            if isinstance(data, dict) and data.get("riddle") and data.get("keywords"):
                kws = [str(k).strip().lower() for k in data["keywords"] if str(k).strip()]
                if kws:
                    return str(data["riddle"]).strip(), str(data.get("answer") or "").strip(), kws
    except Exception as e:
        print(f"Riddle AI failed: {e}")
    r = random.choice(SAMPLE_RIDDLES)
    return r["riddle"], r["answer"], list(r["keywords"])


async def _generate_fact():
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = "Give one interesting fun fact in English in 1 to 2 sentences. No extra text."
            raw = await chat._ai_request(system, [{"role": "user", "content": "Give a fun fact."}])
            if raw and raw.strip():
                return raw.strip()
    except Exception as e:
        print(f"Fun fact AI failed: {e}")
    return random.choice(SAMPLE_FACTS)


async def _generate_opinion():
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = "Ask one light, friendly opinion question for Discord members in English. No extra text."
            raw = await chat._ai_request(system, [{"role": "user", "content": "Ask an opinion question."}])
            if raw and raw.strip():
                return raw.strip()
    except Exception as e:
        print(f"Opinion AI failed: {e}")
    return random.choice(SAMPLE_OPINIONS)


# ---------- quiz storage ----------

def _get_quiz_by_message(message_id):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM fun_quiz_questions WHERE message_id = ?", (message_id,)
        ).fetchone()


def _get_answer(question_id, user_id):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM fun_quiz_answers WHERE question_id = ? AND user_id = ?",
            (question_id, user_id),
        ).fetchone()


def _store_quiz(guild_id, channel_id, message_id, author_id, question, keywords, points=10):
    month = _month_key()
    with _connect() as conn:
        cur = conn.execute(
            """INSERT INTO fun_quiz_questions
               (guild_id, channel_id, message_id, author_id, question, keywords, points, created_at, month_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, author_id, question, json.dumps(keywords), points, _now(), month),
        )
        conn.commit()
        return cur.lastrowid


def _store_answer(question_id, user_id, answer, is_correct):
    """Save one answer. Return True when it was new."""
    with _connect() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO fun_quiz_answers
               (question_id, user_id, answer, is_correct, answered_at)
               VALUES (?, ?, ?, ?, ?)""",
            (question_id, user_id, answer, 1 if is_correct else 0, _now()),
        )
        conn.commit()
        return cur.rowcount > 0


def _add_score(guild_id, user_id, month_key, points, correct):
    with _connect() as conn:
        conn.execute(
            """INSERT INTO fun_quiz_scores (guild_id, user_id, month_key, points, correct, answered)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(guild_id, user_id, month_key) DO UPDATE SET
                   points = points + excluded.points,
                   correct = correct + excluded.correct,
                   answered = answered + excluded.answered""",
            (guild_id, user_id, month_key, points if correct else 0, 1 if correct else 0, 1),
        )
        conn.commit()


def _top_scores(guild_id, month_key, limit=10):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """SELECT user_id, points, correct, answered
               FROM fun_quiz_scores
               WHERE guild_id = ? AND month_key = ?
               ORDER BY points DESC, correct DESC, answered ASC
               LIMIT ?""",
            (guild_id, month_key, limit),
        ).fetchall()


# ---------- fun posts ----------

def _store_post(guild_id, channel_id, message_id, author_id, kind, content, answer=None, keywords=None):
    with _connect() as conn:
        cur = conn.execute(
            """INSERT INTO fun_posts
               (guild_id, channel_id, message_id, author_id, kind, content, answer, keywords, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (guild_id, channel_id, message_id, author_id, kind, content, answer,
             json.dumps(keywords) if keywords else None, _now()),
        )
        conn.commit()
        return cur.lastrowid


def _get_post_by_message(message_id):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM fun_posts WHERE message_id = ?", (message_id,)
        ).fetchone()


def _mark_post_revealed(post_id, user_id):
    """Mark a riddle as solved once. Return True when this call did it."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE fun_posts SET revealed = 1, first_correct_user_id = ? "
            "WHERE id = ? AND revealed = 0",
            (user_id, post_id),
        )
        conn.commit()
        return cur.rowcount > 0


# ---------- sending ----------

async def _post_quiz(channel, guild_id, author_id, topic=""):
    question, keywords = await _generate_quiz_question(topic or "")
    points = 10
    content = (
        f"**Daily Quiz**\n{question}\n"
        f"Reply to this message with your answer. {points} points for a correct answer."
    )
    msg = await channel.send(content, allowed_mentions=discord.AllowedMentions.none())
    _store_quiz(guild_id, channel.id, msg.id, author_id, question, keywords, points)
    return msg


# ---------- auto quiz settings ----------

AUTO_ENABLED_KEY = "DAILY_QUIZ_AUTO_ENABLED"
AUTO_HOUR_KEY = "DAILY_QUIZ_AUTO_HOUR"
AUTO_TZ_KEY = "DAILY_QUIZ_AUTO_TIMEZONE"
AUTO_CHANNEL_KEY = "DAILY_QUIZ_AUTO_CHANNEL_ID"
AUTO_LAST_KEY = "DAILY_QUIZ_AUTO_LAST"
AUTO_DEFAULT_HOUR = 9
AUTO_DEFAULT_TZ = "Asia/Jakarta"
COMMON_TIMEZONES = [
    ("Asia/Jakarta", "Jakarta (WIB, UTC+7)"),
    ("Asia/Makassar", "Makassar (WITA, UTC+8)"),
    ("Asia/Jayapura", "Jayapura (WIT, UTC+9)"),
    ("Asia/Singapore", "Singapore"),
    ("Asia/Kuala_Lumpur", "Kuala Lumpur"),
    ("Asia/Bangkok", "Bangkok"),
    ("Asia/Tokyo", "Tokyo"),
    ("Asia/Seoul", "Seoul"),
    ("Asia/Kolkata", "India"),
    ("Asia/Dubai", "Dubai"),
    ("Europe/London", "London"),
    ("Europe/Berlin", "Berlin"),
    ("America/New_York", "New York"),
    ("America/Chicago", "Chicago"),
    ("America/Los_Angeles", "Los Angeles"),
    ("Australia/Sydney", "Sydney"),
    ("UTC", "UTC"),
]
_auto_quiz_lock = asyncio.Lock()


def auto_quiz_enabled():
    return bool(get_setting(AUTO_ENABLED_KEY, 0))


def auto_quiz_hour():
    hour = get_setting(AUTO_HOUR_KEY, AUTO_DEFAULT_HOUR)
    return hour if 0 <= hour <= 23 else AUTO_DEFAULT_HOUR


def auto_quiz_timezone_name():
    name = get_text_setting(AUTO_TZ_KEY, AUTO_DEFAULT_TZ) or AUTO_DEFAULT_TZ
    try:
        ZoneInfo(name)
    except Exception:
        return AUTO_DEFAULT_TZ
    return name


def auto_quiz_timezone():
    return ZoneInfo(auto_quiz_timezone_name())


def auto_quiz_channel_id():
    return get_setting(AUTO_CHANNEL_KEY, 0)


def _next_auto_quiz_timestamp():
    tz = auto_quiz_timezone()
    now = datetime.now(tz)
    target = now.replace(hour=auto_quiz_hour(), minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return int(target.timestamp())


async def auto_quiz_tick(bot):
    """Send the quiz once when the local hour matches the auto quiz setting."""
    if not auto_quiz_enabled():
        return
    now = datetime.now(auto_quiz_timezone())
    if now.hour != auto_quiz_hour():
        return
    channel_id = auto_quiz_channel_id()
    if not channel_id:
        return
    run_key = int(now.strftime("%Y%m%d%H"))
    if get_setting(AUTO_LAST_KEY, 0) == run_key:
        return
    if _auto_quiz_lock.locked():
        return
    async with _auto_quiz_lock:
        if get_setting(AUTO_LAST_KEY, 0) == run_key:
            return
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except Exception as e:
                print(f"Auto quiz channel fetch failed: {e}")
                return
        try:
            await _post_quiz(
                channel,
                getattr(getattr(channel, "guild", None), "id", 0),
                bot.user.id if bot.user else 0,
                "__random__",
            )
        except Exception as e:
            print(f"Auto quiz send failed: {e}")
            return
        set_setting(AUTO_LAST_KEY, run_key)


class AutoQuizHourModal(discord.ui.Modal, title="Auto quiz hour"):
    def __init__(self, panel):
        super().__init__(timeout=600)
        self.panel = panel
        tz_name = auto_quiz_timezone_name()
        self.hour_input = discord.ui.TextInput(
            label=f"Hour (0-23) {tz_name}"[:45],
            placeholder=f"Hour in {tz_name}. For example 9 for 09:00.",
            default=f"{auto_quiz_hour():02d}",
            max_length=2,
        )
        self.add_item(self.hour_input)

    async def on_submit(self, interaction: discord.Interaction):
        text = self.hour_input.value.strip()
        if not text.isdigit() or not 0 <= int(text) <= 23:
            return await interaction.response.send_message(
                "The hour must be a whole number from 0 to 23.", ephemeral=True
            )
        hour = int(text)
        set_setting(AUTO_HOUR_KEY, hour)
        if not auto_quiz_channel_id():
            set_setting(AUTO_CHANNEL_KEY, interaction.channel.id)
        tz_name = auto_quiz_timezone_name()
        await interaction.response.send_message(
            f"Auto quiz time set to **{hour:02d}:00** ({tz_name}).", ephemeral=True
        )
        await self.panel.refresh_message()


class AutoQuizTimezoneModal(discord.ui.Modal, title="Auto quiz timezone"):
    def __init__(self, panel):
        super().__init__(timeout=600)
        self.panel = panel
        self.zone_input = discord.ui.TextInput(
            label="Timezone name",
            placeholder="For example Europe/Paris or Asia/Jakarta",
            default=auto_quiz_timezone_name(),
            max_length=64,
        )
        self.add_item(self.zone_input)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.zone_input.value.strip()
        try:
            ZoneInfo(name)
        except Exception:
            return await interaction.response.send_message(
                "Unknown timezone. Use an IANA name like Asia/Jakarta or Europe/Paris.",
                ephemeral=True,
            )
        set_text_setting(AUTO_TZ_KEY, name)
        await interaction.response.send_message(
            f"Auto quiz timezone set to **{name}**.", ephemeral=True
        )
        await self.panel.refresh_message()


class DailyQuizPanelView(discord.ui.View):
    """Plain-text panel for sending quizzes and setting the auto quiz."""

    def __init__(self, author_id: int, guild_id: int, channel_id: int):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.message = None
        self.topic = "__random__"
        self.tz_select = discord.ui.Select(
            placeholder="Choose local timezone", row=3, options=self._tz_options()
        )
        self.tz_select.callback = self.pick_timezone
        self.add_item(self.tz_select)
        self.topic_select = discord.ui.Select(
            placeholder="Choose quiz topic", row=4, options=self._topic_options()
        )
        self.topic_select.callback = self.pick_topic
        self.add_item(self.topic_select)
        self.refresh_buttons()

    def _tz_options(self):
        current = auto_quiz_timezone_name()
        options = []
        known = [name for name, _ in COMMON_TIMEZONES]
        if current not in known:
            options.append(discord.SelectOption(
                label=current, value=current, description="Current timezone", default=True
            ))
        for name, label in COMMON_TIMEZONES:
            options.append(discord.SelectOption(
                label=label, value=name, description=name, default=name == current
            ))
        options.append(discord.SelectOption(
            label="Other timezone...", value="__other__", description="Type any IANA timezone name"
        ))
        return options

    def _topic_options(self):
        options = [
            discord.SelectOption(label="Random topic", value="__random__", description="Pick a random topic", default=self.topic == "__random__"),
        ]
        for topic in QUIZ_TOPICS:
            options.append(discord.SelectOption(
                label=topic.title(), value=topic, description=topic, default=self.topic == topic
            ))
        return options

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another user.", ephemeral=True
        )
        return False

    def refresh_buttons(self):
        on = auto_quiz_enabled()
        self.toggle_button.label = f"Auto Quiz: {'On' if on else 'Off'}"
        self.toggle_button.style = (
            discord.ButtonStyle.success if on else discord.ButtonStyle.secondary
        )
        self.tz_select.options = self._tz_options()
        self.topic_select.options = self._topic_options()

    def panel_text(self):
        enabled = auto_quiz_enabled()
        hour = auto_quiz_hour()
        tz_name = auto_quiz_timezone_name()
        channel_id = auto_quiz_channel_id()
        next_ts = _next_auto_quiz_timestamp()
        channel_text = f"<#{channel_id}>" if channel_id else "Not set"
        lines = [
            "**Daily Quiz Panel**",
            f"Auto quiz: **{'On' if enabled else 'Off'}**",
            f"Time: **{hour:02d}:00 {tz_name}**",
            f"Channel: {channel_text}",
            f"Topic: **{self.topic if self.topic != '__random__' else 'Random'}**",
        ]
        if enabled:
            lines.append(f"Next quiz: <t:{next_ts}:F> (<t:{next_ts}:R>)")
        lines.append("")
        lines.append("Press Send Quiz Now to post one quiz. Members answer by replying to the quiz message.")
        return "\n".join(lines)

    async def refresh_message(self):
        if self.message is None:
            return
        self.refresh_buttons()
        try:
            await self.message.edit(content=self.panel_text(), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Send Quiz Now", style=discord.ButtonStyle.primary, row=0)
    async def send_now(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        try:
            await _post_quiz(interaction.channel, self.guild_id, interaction.user.id, self.topic)
        except Exception as e:
            text = str(e).strip()
            lower = text.lower()
            if "<html" in lower or "cloudflare" in lower or "1015" in lower or "429 too many requests" in lower:
                text = "Discord is temporarily limiting requests. Please try again in a few minutes."
            else:
                text = (text.splitlines()[0] if text else type(e).__name__)[:200]
            await interaction.followup.send(f"Could not send the quiz: {text}", ephemeral=True)
            return
        await interaction.followup.send(
            "Quiz sent. Members can reply to the message in this channel to answer.",
            ephemeral=True,
        )

    @discord.ui.button(label="Auto Quiz: Off", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_state = not auto_quiz_enabled()
        if new_state and not auto_quiz_channel_id():
            set_setting(AUTO_CHANNEL_KEY, self.channel_id)
        set_setting(AUTO_ENABLED_KEY, 1 if new_state else 0)
        self.refresh_buttons()
        await interaction.response.edit_message(content=self.panel_text(), view=self)

    @discord.ui.button(label="Set Hour", style=discord.ButtonStyle.primary, row=1)
    async def set_hour(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AutoQuizHourModal(self))

    @discord.ui.button(label="Use This Channel", style=discord.ButtonStyle.secondary, row=1)
    async def use_channel(self, interaction: discord.Interaction, button: discord.ui.Button):
        set_setting(AUTO_CHANNEL_KEY, self.channel_id)
        await interaction.response.edit_message(content=self.panel_text(), view=self)

    async def pick_timezone(self, interaction: discord.Interaction):
        value = self.tz_select.values[0]
        if value == "__other__":
            await interaction.response.send_modal(AutoQuizTimezoneModal(self))
            return
        set_text_setting(AUTO_TZ_KEY, value)
        self.refresh_buttons()
        await interaction.response.edit_message(content=self.panel_text(), view=self)

    async def pick_topic(self, interaction: discord.Interaction):
        self.topic = self.topic_select.values[0]
        self.refresh_buttons()
        await interaction.response.edit_message(content=self.panel_text(), view=self)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=2)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Panel closed.", view=None)


FUN_KINDS = [("random", "Random"), ("fact", "Fun Fact"), ("riddle", "Riddle"), ("opinion", "Opinion")]


async def _post_fun(channel, guild_id, author_id, kind="random"):
    kind = (kind or "random").lower().strip()
    if kind not in ("fact", "riddle", "opinion", "random"):
        kind = "random"
    if kind == "random":
        kind = random.choice(["fact", "riddle", "opinion"])

    if kind == "fact":
        content = await _generate_fact()
        text = f"**Fun Fact**\n{content}"
        msg = await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        _store_post(guild_id, channel.id, msg.id, author_id, "fact", content)
    elif kind == "riddle":
        riddle, answer, keywords = await _generate_riddle()
        text = f"**Riddle**\n{riddle}\nReply to this message with your guess."
        msg = await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        _store_post(guild_id, channel.id, msg.id, author_id, "riddle", riddle, answer=answer, keywords=keywords)
    else:
        content = await _generate_opinion()
        text = f"**Opinion**\n{content}\nReply to this message with your thoughts."
        msg = await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        _store_post(guild_id, channel.id, msg.id, author_id, "opinion", content)
    return kind


class RandomFunPanelView(discord.ui.View):
    """Plain-text panel for sending random fun posts."""

    def __init__(self, author_id: int, guild_id: int, channel_id: int):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.message = None
        self.kind = "random"
        self.kind_select = discord.ui.Select(
            placeholder="Choose post kind", row=1, options=self._kind_options()
        )
        self.kind_select.callback = self.pick_kind
        self.add_item(self.kind_select)

    def _kind_options(self):
        return [
            discord.SelectOption(
                label=label, value=value, description=value, default=self.kind == value
            )
            for value, label in FUN_KINDS
        ]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another user.", ephemeral=True
        )
        return False

    def refresh_buttons(self):
        self.kind_select.options = self._kind_options()

    def panel_text(self):
        label = dict(FUN_KINDS).get(self.kind, "Random")
        lines = [
            "**Random Fun Panel**",
            f"Kind: **{label}**",
            "",
            "Press Send Random Fun Now to post one fun post in this channel.",
        ]
        return "\n".join(lines)

    async def refresh_message(self):
        if self.message is None:
            return
        self.refresh_buttons()
        try:
            await self.message.edit(content=self.panel_text(), view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(label="Send Random Fun Now", style=discord.ButtonStyle.primary, row=0)
    async def send_now(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        try:
            kind = await _post_fun(interaction.channel, self.guild_id, interaction.user.id, self.kind)
        except Exception as e:
            text = str(e).strip()
            lower = text.lower()
            if "<html" in lower or "cloudflare" in lower or "1015" in lower or "429 too many requests" in lower:
                text = "Discord is temporarily limiting requests. Please try again in a few minutes."
            else:
                text = (text.splitlines()[0] if text else type(e).__name__)[:200]
            await interaction.followup.send(f"Could not send the post: {text}", ephemeral=True)
            return
        await interaction.followup.send(f"Sent a {kind} post in this channel.", ephemeral=True)

    async def pick_kind(self, interaction: discord.Interaction):
        self.kind = self.kind_select.values[0]
        self.refresh_buttons()
        await interaction.response.edit_message(content=self.panel_text(), view=self)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=2)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Panel closed.", view=None)


async def send_quiz_leaderboard(interaction):
    await interaction.response.defer()
    guild = interaction.guild
    month = _month_key()
    rows = _top_scores(guild.id, month, 10)
    lines = [f"**Quiz Leaderboard - {month}**"]
    if not rows:
        lines.append("No scores yet this month.")
    else:
        medals = ["🥇", "🥈", "🥉"]
        for i, row in enumerate(rows, start=1):
            prefix = medals[i - 1] if i <= 3 else f"**{i}.**"
            lines.append(f"{prefix} <@{row['user_id']}> - **{row['points']}** points ({row['correct']} correct)")
    await interaction.followup.send(
        "\n".join(lines),
        allowed_mentions=discord.AllowedMentions.none(),
    )


# ---------- message handling ----------

async def handle_fun_message(bot, message):
    if message.guild is None or getattr(message.author, "bot", False):
        return False
    ref_id = getattr(getattr(message, "reference", None), "message_id", None)
    if not ref_id:
        return False

    # Daily quiz answer
    q = _get_quiz_by_message(ref_id)
    if q is not None:
        qid = q["id"]
        existing = _get_answer(qid, message.author.id)
        if existing is not None:
            try:
                await message.add_reaction("🔁")
            except Exception:
                pass
            return True
        try:
            keywords = json.loads(q["keywords"])
        except Exception:
            keywords = []
        correct = _grade(message.content, keywords)
        inserted = _store_answer(qid, message.author.id, message.content, correct)
        if not inserted:
            # Another reply from this user was stored first. Do not score twice.
            try:
                await message.add_reaction("🔁")
            except Exception:
                pass
            return True
        _add_score(q["guild_id"], message.author.id, q["month_key"], q["points"], correct)
        try:
            if correct:
                await message.add_reaction("✅")
                await message.reply(f"Correct! +{q['points']} points.", allowed_mentions=discord.AllowedMentions.none())
            else:
                await message.add_reaction("❌")
                await message.reply("Not quite. Better luck next time!", allowed_mentions=discord.AllowedMentions.none(), delete_after=10)
        except Exception as e:
            print(f"Quiz feedback failed: {e}")
        return True

    # Riddle guess
    post = _get_post_by_message(ref_id)
    if post is not None and post["kind"] == "riddle":
        try:
            keywords = json.loads(post["keywords"]) if post["keywords"] else []
        except Exception:
            keywords = []
        correct = _grade(message.content, keywords)
        if not correct:
            try:
                await message.add_reaction("❌")
            except Exception:
                pass
            return True
        try:
            await message.add_reaction("✅")
        except Exception:
            pass
        if not post["revealed"] and _mark_post_revealed(post["id"], message.author.id):
            answer = post["answer"] or (keywords[0] if keywords else "")
            try:
                await message.channel.send(
                    f"🎉 {message.author.mention} got it! Answer: **{answer}**",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except Exception as e:
                print(f"Riddle reveal failed: {e}")
        return True

    return False


# ---------- command registration ----------

def register_commands(bot):
    @bot.tree.command(name="daily_quiz", description="Open the daily quiz panel (moderator only)")
    @discord.app_commands.guild_only()
    async def daily_quiz(interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message("You need the Manage Messages permission.", ephemeral=True)
            return
        # Acknowledge first so slow database reads cannot expire the interaction.
        await interaction.response.defer(ephemeral=True)
        view = DailyQuizPanelView(interaction.user.id, interaction.guild.id, interaction.channel.id)
        view.message = await interaction.followup.send(
            view.panel_text(), view=view, ephemeral=True
        )

    @bot.tree.command(name="random_fun", description="Open the random fun panel (moderator only)")
    @discord.app_commands.guild_only()
    async def random_fun(interaction: discord.Interaction):
        if not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message("You need the Manage Messages permission.", ephemeral=True)
            return
        # Acknowledge first so slow database reads cannot expire the interaction.
        await interaction.response.defer(ephemeral=True)
        view = RandomFunPanelView(interaction.user.id, interaction.guild.id, interaction.channel.id)
        view.message = await interaction.followup.send(
            view.panel_text(), view=view, ephemeral=True
        )

    @bot.tree.command(name="quiz_leaderboard", description="Show this month's quiz leaderboard")
    @discord.app_commands.guild_only()
    async def quiz_leaderboard(interaction: discord.Interaction):
        await send_quiz_leaderboard(interaction)
