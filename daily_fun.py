"""Entertainment features for RaDS members: daily quiz and random fun.

Moderators send content with slash commands. Members answer by replying to
the bot's message. Scores are kept per calendar month.
"""
import json
import random
import re
import sqlite3
import time
from datetime import datetime, timezone

import discord
from discord import app_commands

from market import DB_NAME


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

SAMPLE_QUIZ = [
    {"question": "What planet is known as the Red Planet?", "keywords": ["mars"]},
    {"question": "How many sides does a hexagon have?", "keywords": ["six", "6"]},
    {"question": "What is the capital city of Japan?", "keywords": ["tokyo"]},
    {"question": "Which ocean is the largest on Earth?", "keywords": ["pacific"]},
    {"question": "What gas do plants take in from the air?", "keywords": ["carbon dioxide", "co2"]},
    {"question": "Who painted the Mona Lisa?", "keywords": ["leonardo", "da vinci", "leonardo da vinci"]},
    {"question": "What is H2O commonly known as?", "keywords": ["water"]},
    {"question": "How many continents are there on Earth?", "keywords": ["seven", "7"]},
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


async def _generate_quiz_question(topic):
    try:
        import chat
        if getattr(chat, "AI_ENABLED", False):
            system = (
                "Create one short quiz question in English. "
                "Return ONLY JSON: {\"question\": \"...\", \"keywords\": [\"...\"]}. "
                "The question should be answerable in one short sentence. "
                "Keywords are 3 to 6 short acceptable answers or key words."
            )
            user_msg = f"Topic: {topic or 'general knowledge'}."
            raw = await chat._ai_request(system, [{"role": "user", "content": user_msg}])
            data = _extract_json(raw)
            if isinstance(data, dict) and data.get("question") and isinstance(data.get("keywords"), list):
                kws = [str(k).strip().lower() for k in data["keywords"] if str(k).strip()]
                if kws:
                    return str(data["question"]).strip(), kws
    except Exception as e:
        print(f"Daily quiz AI failed: {e}")
    q = random.choice(SAMPLE_QUIZ)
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
    with _connect() as conn:
        conn.execute(
            """INSERT OR IGNORE INTO fun_quiz_answers
               (question_id, user_id, answer, is_correct, answered_at)
               VALUES (?, ?, ?, ?, ?)""",
            (question_id, user_id, answer, 1 if is_correct else 0, _now()),
        )
        conn.commit()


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
    with _connect() as conn:
        conn.execute(
            "UPDATE fun_posts SET revealed = 1, first_correct_user_id = ? WHERE id = ?",
            (user_id, post_id),
        )
        conn.commit()


# ---------- sending ----------

async def send_daily_quiz(interaction, topic=""):
    await interaction.response.defer()
    guild = interaction.guild
    channel = interaction.channel
    question, keywords = await _generate_quiz_question(topic or "")
    points = 10
    embed = discord.Embed(
        title="Daily Quiz",
        description=question,
        color=discord.Color.blurple(),
    )
    embed.set_footer(text=f"Reply to this message with your answer. {points} points for a correct answer.")
    msg = await interaction.followup.send(embed=embed, wait=True)
    if msg is not None:
        _store_quiz(guild.id, channel.id, msg.id, interaction.user.id, question, keywords, points)
    await interaction.followup.send("Quiz sent. Members can reply to the message above to answer.", ephemeral=True)


async def send_random_fun(interaction, kind="random"):
    await interaction.response.defer()
    guild = interaction.guild
    channel = interaction.channel
    kind = (kind or "random").lower().strip()
    if kind not in ("fact", "riddle", "opinion", "random"):
        kind = "random"
    if kind == "random":
        kind = random.choice(["fact", "riddle", "opinion"])

    if kind == "fact":
        content = await _generate_fact()
        embed = discord.Embed(title="Fun Fact", description=content, color=discord.Color.green())
        msg = await interaction.followup.send(embed=embed, wait=True)
        if msg is not None:
            _store_post(guild.id, channel.id, msg.id, interaction.user.id, "fact", content)
    elif kind == "riddle":
        riddle, answer, keywords = await _generate_riddle()
        embed = discord.Embed(title="Riddle", description=riddle, color=discord.Color.gold())
        embed.set_footer(text="Reply to this message with your guess.")
        msg = await interaction.followup.send(embed=embed, wait=True)
        if msg is not None:
            _store_post(guild.id, channel.id, msg.id, interaction.user.id, "riddle", riddle, answer=answer, keywords=keywords)
    else:
        content = await _generate_opinion()
        embed = discord.Embed(title="Opinion", description=content, color=discord.Color.purple())
        embed.set_footer(text="Reply to this message with your thoughts.")
        msg = await interaction.followup.send(embed=embed, wait=True)
        if msg is not None:
            _store_post(guild.id, channel.id, msg.id, interaction.user.id, "opinion", content)
    await interaction.followup.send(f"Sent a {kind} post.", ephemeral=True)


async def send_quiz_leaderboard(interaction):
    guild = interaction.guild
    month = _month_key()
    rows = _top_scores(guild.id, month, 10)
    embed = discord.Embed(
        title=f"Quiz Leaderboard - {month}",
        color=discord.Color.gold(),
    )
    if not rows:
        embed.description = "No scores yet this month."
    else:
        lines = []
        medals = ["🥇", "🥈", "🥉"]
        for i, row in enumerate(rows, start=1):
            prefix = medals[i - 1] if i <= 3 else f"**{i}.**"
            lines.append(f"{prefix} <@{row['user_id']}> - **{row['points']}** points ({row['correct']} correct)")
        embed.description = "\n".join(lines)
    await interaction.response.send_message(embed=embed)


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
        _store_answer(qid, message.author.id, message.content, correct)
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
        if not post["revealed"]:
            _mark_post_revealed(post["id"], message.author.id)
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
    @bot.tree.command(name="daily_quiz", description="Send a daily quiz question (moderator only)")
    @discord.app_commands.describe(topic="Optional topic for the quiz")
    @discord.app_commands.guild_only()
    async def daily_quiz(interaction: discord.Interaction, topic: str = ""):
        if not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message("You need the Manage Messages permission.", ephemeral=True)
            return
        await send_daily_quiz(interaction, topic)

    @bot.tree.command(name="random_fun", description="Send a random fun post (moderator only)")
    @discord.app_commands.describe(kind="fact, riddle, opinion, or random")
    @discord.app_commands.guild_only()
    async def random_fun(interaction: discord.Interaction, kind: str = "random"):
        if not interaction.user.guild_permissions.manage_messages:
            await interaction.response.send_message("You need the Manage Messages permission.", ephemeral=True)
            return
        await send_random_fun(interaction, kind)

    @bot.tree.command(name="quiz_leaderboard", description="Show this month's quiz leaderboard")
    @discord.app_commands.guild_only()
    async def quiz_leaderboard(interaction: discord.Interaction):
        await send_quiz_leaderboard(interaction)
