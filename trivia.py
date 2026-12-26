"""Automatic trivia events for RaDS.

Flow:
    /manage trivia (moderator) -> panel -> modal -> event stored in the database
    scheduler -> reminder 15 minutes before the start -> start on time
    scheduler -> close each question when its timer ends -> reveal answer and winners
    scheduler -> next question -> ... -> final top 10 standings

Everything is stored in SQLite, so events keep running across restarts.
All times are handled in UTC and shown to members as Discord timestamps,
which render in each member's own timezone.
"""

import asyncio
import json
import random
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone

import discord

import audit
from market import DB_NAME
from economy import get_guild_setting, set_guild_setting
from trivia_data import CATEGORIES, QUESTIONS

TRIVIA_REMINDER_CHANNEL_KEY = "TRIVIA_REMINDER_CHANNEL_ID"

REMINDER_SECONDS = 15 * 60
TICK_SECONDS = 10

MIN_QUESTIONS, MAX_QUESTIONS = 1, 100
MIN_SECONDS, MAX_SECONDS = 5, 300
MIN_POINTS, MAX_POINTS = 1, 100
MAX_TITLE_LENGTH = 100
LETTERS = ("A", "B", "C", "D")

STATUS_SCHEDULED = "scheduled"
STATUS_RUNNING = "running"
STATUS_FINISHED = "finished"
STATUS_CANCELLED = "cancelled"

_tick_lock = asyncio.Lock()


# ========== DATABASE ==========
def migrate_trivia_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS trivia_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        role_id INTEGER,
        created_by INTEGER NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        category TEXT NOT NULL,
        question_count INTEGER NOT NULL,
        seconds_per_question INTEGER NOT NULL,
        points_per_question INTEGER NOT NULL,
        starts_at INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'scheduled',
        reminder_sent INTEGER NOT NULL DEFAULT 0,
        current_index INTEGER NOT NULL DEFAULT -1,
        question_deadline INTEGER,
        created_at INTEGER NOT NULL
    )''')
    columns = [row[1] for row in cursor.execute("PRAGMA table_info(trivia_events)").fetchall()]
    if "description" not in columns:
        cursor.execute("ALTER TABLE trivia_events ADD COLUMN description TEXT")
    cursor.execute('''CREATE TABLE IF NOT EXISTS trivia_questions (
        event_id INTEGER NOT NULL,
        idx INTEGER NOT NULL,
        prompt TEXT NOT NULL,
        options TEXT NOT NULL,
        answer_index INTEGER NOT NULL,
        PRIMARY KEY (event_id, idx)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS trivia_answers (
        event_id INTEGER NOT NULL,
        idx INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        answer_index INTEGER NOT NULL,
        is_correct INTEGER NOT NULL,
        answered_at INTEGER NOT NULL,
        PRIMARY KEY (event_id, idx, user_id)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS trivia_scores (
        event_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        points INTEGER NOT NULL DEFAULT 0,
        correct INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (event_id, user_id)
    )''')
    # Per-guild settings shared with the economy module (e.g. the trivia reminder channel).
    cursor.execute('''CREATE TABLE IF NOT EXISTS economy_settings (
        guild_id INTEGER NOT NULL,
        key TEXT NOT NULL,
        value INTEGER NOT NULL,
        PRIMARY KEY (guild_id, key)
    )''')


def _connect():
    return sqlite3.connect(DB_NAME, timeout=10)


def _now() -> int:
    return int(time.time())


def get_event(event_id: int):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM trivia_events WHERE id = ?", (event_id,)).fetchone()


def get_event_questions(event_id: int):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM trivia_questions WHERE event_id = ? ORDER BY idx", (event_id,)
        ).fetchall()


def scheduled_events(guild_id: int, include_running: bool = False):
    statuses = (STATUS_SCHEDULED, STATUS_RUNNING) if include_running else (STATUS_SCHEDULED,)
    placeholders = ",".join("?" for _ in statuses)
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            f"SELECT * FROM trivia_events WHERE guild_id = ? AND status IN ({placeholders}) "
            "ORDER BY starts_at",
            (guild_id, *statuses),
        ).fetchall()


# ========== TIME INPUT ==========
def parse_start_time(text: str):
    """Accept "+30m", "in 2h", "19:30" (UTC) or "2026-12-08 19:30".

    Returns an epoch timestamp, or None when the format is not recognised.
    """
    text = (text or "").strip().lower()
    if not text:
        return None
    if text == "now":
        return _now() + 30

    match = re.fullmatch(r"(?:in\s*)?\+?\s*(\d+)\s*(m|min|mins|minute|minutes|h|hr|hrs|hour|hours)", text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)
        seconds = amount * 3600 if unit.startswith("h") else amount * 60
        return _now() + seconds

    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if match:
        try:
            now = datetime.now(timezone.utc)
            target = now.replace(
                hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0
            )
        except ValueError:
            return None
        if target <= now:
            target += timedelta(days=1)
        return int(target.timestamp())

    for fmt in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M"):
        try:
            return int(datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    return None


def _format_when(timestamp: int) -> str:
    """Discord renders these in each member's own timezone."""
    return f"<t:{timestamp}:F> (<t:{timestamp}:R>)"


# ========== EVENT LIFECYCLE ==========
def create_event(guild_id, channel_id, role_id, created_by, title, description,
                 category, question_count, seconds_per_question, points_per_question,
                 starts_at):
    reminder_sent = 1 if starts_at - _now() < REMINDER_SECONDS else 0
    with _connect() as conn:
        cursor = conn.execute(
            '''INSERT INTO trivia_events (
                guild_id, channel_id, role_id, created_by, title, description, category,
                question_count, seconds_per_question, points_per_question,
                starts_at, status, reminder_sent, current_index, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, -1, ?)''',
            (guild_id, channel_id, role_id, created_by, title, description, category,
             question_count, seconds_per_question, points_per_question,
             starts_at, STATUS_SCHEDULED, reminder_sent, _now()),
        )
        return cursor.lastrowid


def cancel_event(event_id: int) -> bool:
    with _connect() as conn:
        cursor = conn.execute(
            "UPDATE trivia_events SET status = ? WHERE id = ? AND status IN (?, ?)",
            (STATUS_CANCELLED, event_id, STATUS_SCHEDULED, STATUS_RUNNING),
        )
        return cursor.rowcount > 0


def _build_question_snapshot(event_id: int, category: str, count: int) -> int:
    """Pick random questions, shuffle each question's options, store them for good."""
    pool = QUESTIONS.get(category) or []
    if not pool:
        return 0
    count = min(count, len(pool))
    picked = random.sample(pool, count)
    with _connect() as conn:
        for idx, (prompt, options, answer) in enumerate(picked):
            order = list(range(len(options)))
            random.shuffle(order)
            shuffled = [options[i] for i in order]
            new_answer = order.index(answer)
            conn.execute(
                "INSERT OR REPLACE INTO trivia_questions (event_id, idx, prompt, options, answer_index) "
                "VALUES (?, ?, ?, ?, ?)",
                (event_id, idx, prompt, json.dumps(shuffled, ensure_ascii=False), new_answer),
            )
    return count


def _update_event(event_id: int, **fields):
    if not fields:
        return
    assignments = ", ".join(f"{key} = ?" for key in fields)
    with _connect() as conn:
        conn.execute(
            f"UPDATE trivia_events SET {assignments} WHERE id = ?",
            (*fields.values(), event_id),
        )


def _question_embed(event, index: int, prompt: str, options, seconds: int) -> discord.Embed:
    lines = "\n".join(f"**{LETTERS[i]})** {option}" for i, option in enumerate(options))
    deadline = _now() + seconds
    embed = discord.Embed(
        title=f"{event['title']} — Question {index + 1}/{event['question_count']}",
        description=f"{prompt}\n\n{lines}",
        color=discord.Color.blue(),
    )
    embed.set_footer(
        text=f"Answer with A/B/C/D or the option text • {seconds}s • "
             f"{event['points_per_question']} points • ends <t:{deadline}:R>"
    )
    embed.timestamp = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return embed


def _get_question(event_id: int, idx: int):
    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            "SELECT * FROM trivia_questions WHERE event_id = ? AND idx = ?", (event_id, idx)
        ).fetchone()


async def _send_channel(bot, channel_id: int, **kwargs):
    channel = bot.get_channel(channel_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(channel_id)
        except Exception as exc:
            print(f"Trivia: could not fetch channel {channel_id}: {exc}")
            return None
    try:
        return await channel.send(**kwargs)
    except Exception as exc:
        print(f"Trivia: could not send to channel {channel_id}: {exc}")
        return None


def _event_summary_text(event) -> str:
    lines = [
        f"📅 **{event['title']}** is scheduled (event #{event['id']})",
        f"Channel: <#{event['channel_id']}>",
        f"Category: {CATEGORIES.get(event['category'], event['category'])}",
        f"Questions: {event['question_count']}",
        f"Time per question: {event['seconds_per_question']} seconds",
        f"Points per correct answer: {event['points_per_question']}",
        f"Starts: {_format_when(event['starts_at'])}",
    ]
    description = event["description"] if "description" in event.keys() else None
    if description:
        lines.append(f"Description: {description}")
    return "\n".join(lines)


async def _start_event(bot, event):
    event_id = event["id"]
    count = _build_question_snapshot(event_id, event["category"], event["question_count"])
    if count == 0:
        _update_event(event_id, status=STATUS_FINISHED)
        await _send_channel(
            bot, event["channel_id"],
            content=f"Trivia **{event['title']}** was cancelled: that category has no questions.",
        )
        return

    _update_event(
        event_id,
        question_count=count,
        status=STATUS_RUNNING,
        current_index=0,
        question_deadline=_now() + event["seconds_per_question"],
    )
    event = get_event(event_id)

    mention = f"<@&{event['role_id']}>" if event["role_id"] else ""
    header = discord.Embed(
        title=f"🎉 {event['title']} has started!",
        description=(
            f"{count} questions • {event['seconds_per_question']} seconds each • "
            f"{event['points_per_question']} points per correct answer\n\n"
            "Answer in this channel. Only your first answer counts."
        ),
        color=discord.Color.green(),
    )
    header.set_footer(text="Automatic trivia - good luck!")
    await _send_channel(bot, event["channel_id"], content=mention or None, embed=header)

    question = _get_question(event_id, 0)
    if question is not None:
        await _send_channel(
            bot, event["channel_id"],
            embed=_question_embed(
                event, 0, question["prompt"],
                json.loads(question["options"]), event["seconds_per_question"],
            ),
        )


async def _close_question(bot, event):
    event_id = event["id"]
    idx = event["current_index"]
    question = _get_question(event_id, idx)
    if question is None:
        _update_event(event_id, status=STATUS_FINISHED)
        return

    options = json.loads(question["options"])
    answer_index = question["answer_index"]

    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        correct_rows = conn.execute(
            "SELECT user_id FROM trivia_answers WHERE event_id = ? AND idx = ? AND is_correct = 1",
            (event_id, idx),
        ).fetchall()
    correct_ids = [row["user_id"] for row in correct_rows]

    if correct_ids:
        with _connect() as conn:
            for user_id in correct_ids:
                conn.execute(
                    '''INSERT INTO trivia_scores (event_id, user_id, points, correct)
                       VALUES (?, ?, ?, 1)
                       ON CONFLICT(event_id, user_id) DO UPDATE SET
                           points = points + excluded.points,
                           correct = correct + excluded.correct''',
                    (event_id, user_id, event["points_per_question"]),
                )

    result = discord.Embed(
        title=f"Question {idx + 1}/{event['question_count']} — answer",
        description=(
            f"**Correct answer:** {LETTERS[answer_index]}) {options[answer_index]}\n\n"
            + (
                f"**{len(correct_ids)} "
                + ("member answered" if len(correct_ids) == 1 else "members answered")
                + " correctly:** "
                + ", ".join(f"<@{user_id}>" for user_id in correct_ids[:30])
                + (f" and {len(correct_ids) - 30} more" if len(correct_ids) > 30 else "")
                if correct_ids else "Nobody answered correctly."
            )
        ),
        color=discord.Color.green() if correct_ids else discord.Color.red(),
    )
    await _send_channel(bot, event["channel_id"], embed=result)

    next_index = idx + 1
    if next_index >= event["question_count"]:
        await _finish_event(bot, get_event(event_id))
        return

    _update_event(
        event_id,
        current_index=next_index,
        question_deadline=_now() + event["seconds_per_question"],
    )
    event = get_event(event_id)
    question = _get_question(event_id, next_index)
    if question is None:
        await _finish_event(bot, event)
        return
    await _send_channel(
        bot, event["channel_id"],
        embed=_question_embed(
            event, next_index, question["prompt"],
            json.loads(question["options"]), event["seconds_per_question"],
        ),
    )


async def _finish_event(bot, event):
    event_id = event["id"]
    _update_event(event_id, status=STATUS_FINISHED, question_deadline=None)

    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT user_id, points, correct FROM trivia_scores WHERE event_id = ? "
            "ORDER BY points DESC, correct DESC, user_id ASC",
            (event_id,),
        ).fetchall()
        participants = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM trivia_answers WHERE event_id = ?", (event_id,)
        ).fetchone()[0]

    medals = ["🥇", "🥈", "🥉"]
    lines = []
    for position, row in enumerate(rows[:10], start=1):
        prefix = medals[position - 1] if position <= 3 else f"**{position}.**"
        lines.append(
            f"{prefix} <@{row['user_id']}> — **{row['points']} points** "
            f"({row['correct']} correct)"
        )

    embed = discord.Embed(
        title=f"🏆 Final results: {event['title']}",
        description="\n".join(lines) if lines else "Nobody scored any points.",
        color=discord.Color.gold(),
    )
    embed.set_footer(
        text=f"{event['question_count']} questions • {participants} participants"
    )
    await _send_channel(bot, event["channel_id"], embed=embed)
    if rows:
        await _send_channel(
            bot, event["channel_id"],
            content=f"Congratulations to <@{rows[0]['user_id']}>, our trivia champion! 🎉",
            allowed_mentions=discord.AllowedMentions.none(),
        )


def _reminder_text(event) -> str:
    lines = [
        f"⏰ **{event['title']}** starts in 15 minutes",
        f"Starts {_format_when(event['starts_at'])} in <#{event['channel_id']}>.",
        f"Category: {CATEGORIES.get(event['category'], event['category'])} • "
        f"{event['question_count']} questions • {event['seconds_per_question']} seconds each",
    ]
    description = event["description"] if "description" in event.keys() else None
    if description:
        lines.append(f"Description: {description}")
    lines.append("")
    lines.append("Get ready and don't be late!")
    return "\n".join(lines)


async def tick(bot):
    """Run periodically: send reminders, start due events, close finished questions."""
    if _tick_lock.locked():
        return
    async with _tick_lock:
        now = _now()

        with _connect() as conn:
            conn.row_factory = sqlite3.Row
            due_reminders = conn.execute(
                "SELECT * FROM trivia_events WHERE status = ? AND reminder_sent = 0 "
                "AND starts_at - ? <= ? AND starts_at > ?",
                (STATUS_SCHEDULED, REMINDER_SECONDS, now, now),
            ).fetchall()

        for event in due_reminders:
            mention = f"<@&{event['role_id']}>" if event["role_id"] else None
            reminder_channel_id = event["channel_id"]
            configured = get_guild_setting(event["guild_id"], TRIVIA_REMINDER_CHANNEL_KEY, 0)
            if configured:
                reminder_channel_id = configured
            message = _reminder_text(event)
            if mention:
                message = f"{mention}\n{message}"
            await _send_channel(
                bot, reminder_channel_id, content=message
            )
            _update_event(event["id"], reminder_sent=1)

        with _connect() as conn:
            conn.row_factory = sqlite3.Row
            due_starts = conn.execute(
                "SELECT * FROM trivia_events WHERE status = ? AND starts_at <= ?",
                (STATUS_SCHEDULED, now),
            ).fetchall()

        for event in due_starts:
            await _start_event(bot, event)

        with _connect() as conn:
            conn.row_factory = sqlite3.Row
            due_closes = conn.execute(
                "SELECT * FROM trivia_events WHERE status = ? AND question_deadline IS NOT NULL "
                "AND question_deadline <= ?",
                (STATUS_RUNNING, now),
            ).fetchall()

        for event in due_closes:
            await _close_question(bot, event)


# ========== ANSWER DETECTION ==========
def _normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _match_answer(content: str, options) -> int | None:
    text = _normalize(content)
    if not text:
        return None
    if text in ("a", "b", "c", "d"):
        return "abcd".index(text)
    if text in ("1", "2", "3", "4"):
        return int(text) - 1
    for index, option in enumerate(options):
        if text == _normalize(option):
            return index
    return None


def record_answer(message: discord.Message) -> bool:
    """Record a member's first answer to the question that is currently open."""
    if message.guild is None or message.author.bot:
        return False

    with _connect() as conn:
        conn.row_factory = sqlite3.Row
        event = conn.execute(
            "SELECT * FROM trivia_events WHERE guild_id = ? AND channel_id = ? AND status = ? "
            "AND question_deadline IS NOT NULL AND question_deadline > ?",
            (message.guild.id, message.channel.id, STATUS_RUNNING, _now()),
        ).fetchone()
    if event is None:
        return False

    question = _get_question(event["id"], event["current_index"])
    if question is None:
        return False

    options = json.loads(question["options"])
    answer_index = _match_answer(message.content, options)
    if answer_index is None:
        return False

    with _connect() as conn:
        cursor = conn.execute(
            '''INSERT OR IGNORE INTO trivia_answers
               (event_id, idx, user_id, answer_index, is_correct, answered_at)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (
                event["id"], event["current_index"], message.author.id, answer_index,
                1 if answer_index == question["answer_index"] else 0, _now(),
            ),
        )
        return cursor.rowcount > 0


# ========== PANEL & COMMAND ==========
class TriviaSetupModal(discord.ui.Modal, title="Schedule a trivia event"):
    def __init__(self, category: str, channel_id: int, role_id, author_id: int, description: str = ""):
        super().__init__(timeout=600)
        self.category = category
        self.channel_id = channel_id
        self.role_id = role_id
        self.author_id = author_id
        self.description = description

        self.title_input = discord.ui.TextInput(
            label="Trivia title", max_length=MAX_TITLE_LENGTH,
            placeholder="For example: Friday Night Trivia",
        )
        self.count_input = discord.ui.TextInput(
            label="Number of questions (1-100)", default="10", max_length=3,
        )
        self.start_input = discord.ui.TextInput(
            label="Start time (UTC)",
            placeholder="19:30, 2026-12-08 19:30, or +30m",
            max_length=20,
        )
        self.seconds_input = discord.ui.TextInput(
            label="Seconds per question (5-300)", default="20", max_length=3,
        )
        self.points_input = discord.ui.TextInput(
            label="Points per correct answer (1-100)", default="10", max_length=3,
        )
        for item in (self.title_input, self.count_input, self.start_input,
                     self.seconds_input, self.points_input):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        title = self.title_input.value.strip()
        try:
            count = int(self.count_input.value)
            seconds = int(self.seconds_input.value)
            points = int(self.points_input.value)
        except ValueError:
            return await interaction.response.send_message(
                "Questions, seconds and points must be numbers.", ephemeral=True
            )

        if not title:
            return await interaction.response.send_message("The title cannot be empty.", ephemeral=True)
        if not MIN_QUESTIONS <= count <= MAX_QUESTIONS:
            return await interaction.response.send_message(
                f"Questions must be between {MIN_QUESTIONS} and {MAX_QUESTIONS}.", ephemeral=True
            )
        if not MIN_SECONDS <= seconds <= MAX_SECONDS:
            return await interaction.response.send_message(
                f"Seconds per question must be between {MIN_SECONDS} and {MAX_SECONDS}.", ephemeral=True
            )
        if not MIN_POINTS <= points <= MAX_POINTS:
            return await interaction.response.send_message(
                f"Points per question must be between {MIN_POINTS} and {MAX_POINTS}.", ephemeral=True
            )

        starts_at = parse_start_time(self.start_input.value)
        if starts_at is None:
            return await interaction.response.send_message(
                "Unrecognised time format. Try `19:30`, `2026-12-08 19:30`, or `+30m`.",
                ephemeral=True,
            )
        if starts_at < _now():
            return await interaction.response.send_message("That start time is in the past.", ephemeral=True)

        event_id = create_event(
            interaction.guild.id, self.channel_id, self.role_id, interaction.user.id,
            title, self.description, self.category, count, seconds, points, starts_at,
        )
        event = get_event(event_id)

        # Defer first, so posting the announcement never hits the 3 second limit.
        await interaction.response.defer()
        await _send_channel(interaction.client, self.channel_id, content=_event_summary_text(event))
        await audit.log_interaction(
            interaction, "Trivia event scheduled",
            [("Event", f"#{event_id} {title}"),
             ("Channel", f"<#{self.channel_id}>"),
             ("Category", CATEGORIES.get(self.category, self.category)),
             ("Questions", str(count)), ("Starts", _format_when(starts_at))],
        )

        await interaction.followup.send(
            f"Trivia **{title}** is scheduled (event #{event_id}) in <#{self.channel_id}>.\n"
            f"Starts {_format_when(starts_at)}. A reminder is sent 15 minutes before the start."
        )


class TriviaCancelSelect(discord.ui.Select):
    def __init__(self, events):
        options = [
            discord.SelectOption(
                label=f"#{event['id']} {event['title']}"[:100],
                value=str(event["id"]),
                description=f"{CATEGORIES.get(event['category'], event['category'])} • "
                            f"<t:{event['starts_at']}:f>"[:100],
            )
            for event in events[:25]
        ]
        super().__init__(placeholder="Choose the event to cancel", options=options)

    async def callback(self, interaction: discord.Interaction):
        event_id = int(self.values[0])
        if cancel_event(event_id):
            await audit.log_interaction(
                interaction, "Trivia event cancelled", [("Event", f"#{event_id}")],
                color=discord.Color.red(),
            )
            await interaction.response.send_message(
                f"Event #{event_id} has been cancelled.", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                "That event is already finished or cancelled.", ephemeral=True
            )


class TriviaCancelView(discord.ui.View):
    def __init__(self, events, author_id: int):
        super().__init__(timeout=180)
        self.author_id = author_id
        self.add_item(TriviaCancelSelect(events))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another moderator.", ephemeral=True
        )
        return False


class TriviaDescriptionModal(discord.ui.Modal, title="Event description"):
    def __init__(self, view: "TriviaSetupView"):
        super().__init__(timeout=300)
        self.view = view
        self.description_input = discord.ui.TextInput(
            label="Description (optional)",
            style=discord.TextStyle.paragraph,
            placeholder="What is this trivia about?",
            default=view.description or "",
            required=False,
            max_length=1000,
        )
        self.add_item(self.description_input)

    async def on_submit(self, interaction: discord.Interaction):
        self.view.description = self.description_input.value.strip()
        await interaction.response.send_message("Description saved.", ephemeral=True)
        if interaction.message is not None:
            try:
                await interaction.message.edit(embed=self.view._panel_embed(), view=self.view)
            except Exception:
                pass


class TriviaSetupView(discord.ui.View):
    def __init__(self, author_id: int, default_channel_id: int):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.category = "general"
        self.channel_id = default_channel_id
        self.role_id = None
        self.description = ""

        self.category_select = discord.ui.Select(
            placeholder="Trivia category",
            options=[
                discord.SelectOption(label=label, value=key, default=(key == self.category))
                for key, label in CATEGORIES.items()
            ],
        )
        self.category_select.callback = self.pick_category
        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Channel where the event runs",
            channel_types=[discord.ChannelType.text],
            default_values=[discord.Object(id=default_channel_id)],
        )
        self.channel_select.callback = self.pick_channel
        self.role_select = discord.ui.RoleSelect(
            placeholder="Role to ping for the reminder (optional)",
            min_values=0, max_values=1,
        )
        self.role_select.callback = self.pick_role

        for item in (self.category_select, self.channel_select, self.role_select):
            self.add_item(item)

    def _panel_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title="🎯 Trivia Event Setup",
            description=(
                f"**Category:** {CATEGORIES[self.category]}\n"
                f"**Channel:** <#{self.channel_id}>\n"
                f"**Reminder ping:** "
                + (f"<@&{self.role_id}>" if self.role_id else "*none*")
                + f"\n**Description:** {self.description or '*none*'}\n\nPick a category, channel and role below, then press "
                "**Configure & Schedule** to set the title, number of questions, start time, "
                "seconds per question and points. Use **Set Description** for an optional description."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only moderators can use this panel.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another moderator.", ephemeral=True
        )
        return False

    async def pick_category(self, interaction: discord.Interaction):
        self.category = self.category_select.values[0]
        for option in self.category_select.options:
            option.default = option.value == self.category
        await interaction.response.edit_message(embed=self._panel_embed(), view=self)

    async def pick_channel(self, interaction: discord.Interaction):
        self.channel_id = int(self.channel_select.values[0].id)
        await interaction.response.edit_message(embed=self._panel_embed(), view=self)

    async def pick_role(self, interaction: discord.Interaction):
        self.role_id = int(self.role_select.values[0].id) if self.role_select.values else None
        await interaction.response.edit_message(embed=self._panel_embed(), view=self)

    @discord.ui.button(label="Set Description", style=discord.ButtonStyle.secondary)
    async def set_description(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TriviaDescriptionModal(self))

    @discord.ui.button(label="Configure & Schedule", style=discord.ButtonStyle.primary)
    async def configure(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(
            TriviaSetupModal(self.category, self.channel_id, self.role_id, self.author_id, self.description)
        )

    @discord.ui.button(label="Cancel Event", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        events = scheduled_events(interaction.guild.id, include_running=True)
        if not events:
            return await interaction.response.send_message(
                "There are no scheduled or running events.", ephemeral=True
            )
        await interaction.response.send_message(
            "Choose the event to cancel:", view=TriviaCancelView(events, self.author_id),
            ephemeral=True,
        )


async def send_trivia_panel(interaction: discord.Interaction):
    view = TriviaSetupView(interaction.user.id, interaction.channel.id)
    await interaction.response.send_message(embed=view._panel_embed(), view=view)
