"""Animator rank applications: AI interview, staff decision, role award.

Three ranks (newbie, intermediate, veteran) are configured per server with one
Discord role each. A member applies with /rank_apply or the apply panel. The bot
opens a private thread and runs an interview:

- mode 0 (default): the AI asks the questions and gives a score and a suggested
  rank; a moderator presses Accept or Deny on the review message.
- mode 1: the AI decides by itself. The role is given or the application is
  declined, and the decision is posted for the record.
- mode 2: no AI. Fixed questions, and a moderator decides.

Without an AI provider the bot always uses the fixed questions.
"""
import json
import re
import sqlite3
from datetime import datetime

import discord

from panel import OwnerPanelView
from market import DB_NAME
from economy import get_guild_setting, set_guild_setting, MOD_LOG_CHANNEL_KEY
from chat import AI_ENABLED, _ai_request

# ========== CONFIG ==========
TIER_KEYS = ("newbie", "intermediate", "veteran")
TIER_DEFAULTS = {
    "newbie": {
        "label": "Animator Newbie",
        "criteria": (
            "Starts animating. Shows at least one finished animation and knows "
            "the basics of one animation tool."
        ),
    },
    "intermediate": {
        "label": "Animator Intermediate",
        "criteria": (
            "Animates regularly. Uses timing, easing and sound, and shows a "
            "small portfolio of finished work, solo or in a team."
        ),
    },
    "veteran": {
        "label": "Animator Veteran",
        "criteria": (
            "Years of experience. Polished portfolio, paid or team projects, "
            "and can teach or lead other animators."
        ),
    },
}

MODE_RECOMMEND, MODE_AUTO, MODE_MANUAL = 0, 1, 2
MODE_KEY = "RANK_MODE"
MODE_LABELS = {
    MODE_RECOMMEND: "AI recommends, staff decides",
    MODE_AUTO: "AI decides automatically",
    MODE_MANUAL: "No AI, staff decides",
}

RANK_REVIEW_CHANNEL_KEY = "RANK_REVIEW_CHANNEL_ID"

MAX_QUESTIONS = 5
MAX_ANSWER_LENGTH = 1500
AI_PASS_SCORE = 60

DEFAULT_QUESTIONS = (
    "Which animation software do you use, and for how long?",
    "Share one to three links to your best work: portfolio, YouTube, X, or a file you can upload here.",
    "What kind of animation do you make, and what is your strongest skill?",
    "Have you worked on a paid or team project? What was your part?",
    "Which rank are you applying for, and why does your work fit it?",
)

STATUS_LABELS = {
    "OPEN": "Interview in progress",
    "REVIEW": "Waiting for staff",
    "DECIDING": "Being decided",
    "ACCEPTED": "Accepted",
    "DENIED": "Declined",
    "CANCELLED": "Cancelled",
}

APP_COLUMNS = (
    "id", "guild_id", "user_id", "tier", "channel_id", "status", "mode",
    "transcript", "ai_score", "ai_tier", "ai_verdict", "ai_reason",
    "reviewer_id", "decision_reason", "review_channel_id", "review_message_id",
    "created_at", "decided_at",
)


# ========== DATABASE ==========
def migrate_ranking_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS ranking_tiers (
        guild_id INTEGER NOT NULL,
        tier TEXT NOT NULL,
        role_id INTEGER DEFAULT 0,
        label TEXT NOT NULL,
        criteria TEXT NOT NULL,
        PRIMARY KEY (guild_id, tier)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS rank_applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        tier TEXT NOT NULL,
        channel_id INTEGER,
        status TEXT DEFAULT 'OPEN',
        mode INTEGER DEFAULT 0,
        transcript TEXT DEFAULT '[]',
        ai_score INTEGER,
        ai_tier TEXT,
        ai_verdict TEXT,
        ai_reason TEXT,
        reviewer_id INTEGER,
        decision_reason TEXT,
        review_channel_id INTEGER,
        review_message_id INTEGER,
        created_at TEXT,
        decided_at TEXT
    )''')
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_rank_app_channel ON rank_applications (channel_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_rank_app_user "
        "ON rank_applications (guild_id, user_id, status)"
    )


def _row_to_app(row) -> dict | None:
    return dict(zip(APP_COLUMNS, row)) if row else None


def get_application(app_id: int) -> dict | None:
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            f"SELECT {', '.join(APP_COLUMNS)} FROM rank_applications WHERE id = ?",
            (app_id,),
        ).fetchone()
    return _row_to_app(row)


def find_open_application(guild_id: int, channel_id: int) -> dict | None:
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            f"SELECT {', '.join(APP_COLUMNS)} FROM rank_applications "
            "WHERE guild_id = ? AND channel_id = ? AND status = 'OPEN' "
            "ORDER BY id DESC LIMIT 1",
            (guild_id, channel_id),
        ).fetchone()
    return _row_to_app(row)


def find_user_open_application(guild_id: int, user_id: int) -> dict | None:
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            f"SELECT {', '.join(APP_COLUMNS)} FROM rank_applications "
            "WHERE guild_id = ? AND user_id = ? AND status = 'OPEN' "
            "ORDER BY id DESC LIMIT 1",
            (guild_id, user_id),
        ).fetchone()
    return _row_to_app(row)


def create_application(guild_id: int, user_id: int, tier: str, channel_id: int, mode: int) -> int:
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.execute(
            "INSERT INTO rank_applications "
            "(guild_id, user_id, tier, channel_id, status, mode, created_at) "
            "VALUES (?, ?, ?, ?, 'OPEN', ?, ?)",
            (guild_id, user_id, tier, channel_id, mode, datetime.now().isoformat()),
        )
        conn.commit()
        return cursor.lastrowid


def set_application(app_id: int, **fields):
    if not fields:
        return
    names = ", ".join(f"{name} = ?" for name in fields)
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            f"UPDATE rank_applications SET {names} WHERE id = ?",
            (*fields.values(), app_id),
        )
        conn.commit()


def claim_application(app_id: int) -> bool:
    """Move REVIEW -> DECIDING. Only one moderator can win this."""
    with sqlite3.connect(DB_NAME) as conn:
        changed = conn.execute(
            "UPDATE rank_applications SET status = 'DECIDING' "
            "WHERE id = ? AND status = 'REVIEW'",
            (app_id,),
        ).rowcount
        conn.commit()
    return changed == 1


# ========== TRANSCRIPT ==========
def load_transcript(app: dict) -> list:
    try:
        data = json.loads(app.get("transcript") or "[]")
    except (TypeError, ValueError):
        return []
    return [entry for entry in data if isinstance(entry, dict)]


def add_transcript(app_id: int, role: str, text: str):
    app = get_application(app_id)
    if app is None:
        return
    transcript = load_transcript(app)
    transcript.append({"role": role, "text": text})
    set_application(app_id, transcript=json.dumps(transcript, ensure_ascii=False))


def answer_count(transcript: list) -> int:
    return sum(1 for entry in transcript if entry.get("role") == "user")


def format_transcript(transcript: list, limit: int = 2400) -> str:
    lines = []
    for entry in transcript:
        who = "Applicant" if entry.get("role") == "user" else "Interviewer"
        lines.append(f"**{who}:** {entry.get('text', '')}")
    text = "\n".join(lines)
    return text[:limit] + ("..." if len(text) > limit else "")


# ========== TIER CONFIG ==========
def get_tier(guild_id: int, tier: str) -> dict:
    default = TIER_DEFAULTS.get(tier, {"label": tier.title(), "criteria": ""})
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT role_id, label, criteria FROM ranking_tiers WHERE guild_id = ? AND tier = ?",
            (guild_id, tier),
        ).fetchone()
    if row is None:
        return {"tier": tier, "role_id": 0, "label": default["label"], "criteria": default["criteria"]}
    return {"tier": tier, "role_id": row[0], "label": row[1], "criteria": row[2]}


def all_tiers(guild_id: int) -> dict:
    return {tier: get_tier(guild_id, tier) for tier in TIER_KEYS}


def save_tier(guild_id: int, tier: str, role_id: int = None, label: str = None, criteria: str = None):
    current = get_tier(guild_id, tier)
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO ranking_tiers (guild_id, tier, role_id, label, criteria) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, tier) DO UPDATE SET "
            "role_id = excluded.role_id, label = excluded.label, criteria = excluded.criteria",
            (
                guild_id, tier,
                current["role_id"] if role_id is None else role_id,
                current["label"] if label is None else label,
                current["criteria"] if criteria is None else criteria,
            ),
        )
        conn.commit()


def get_mode(guild_id: int) -> int:
    mode = get_guild_setting(guild_id, MODE_KEY, MODE_RECOMMEND)
    return mode if mode in MODE_LABELS else MODE_RECOMMEND


def effective_mode(guild_id: int) -> int:
    """Mode 2 when no AI provider is ready."""
    mode = get_mode(guild_id)
    if mode != MODE_MANUAL and not AI_ENABLED:
        return MODE_MANUAL
    return mode


def set_mode(guild_id: int, mode: int):
    set_guild_setting(guild_id, MODE_KEY, mode)


def get_review_channel(guild_id: int) -> int:
    return get_guild_setting(guild_id, RANK_REVIEW_CHANNEL_KEY)


# ========== SMALL HELPERS ==========
async def _fetch_channel(bot, channel_id: int):
    if not channel_id:
        return None
    channel = bot.get_channel(channel_id)
    if channel:
        return channel
    try:
        return await bot.fetch_channel(channel_id)
    except Exception:
        return None


async def _fetch_member(guild, user_id: int):
    member = guild.get_member(user_id)
    if member:
        return member
    try:
        return await guild.fetch_member(user_id)
    except Exception:
        return None


def _tier_label(guild_id: int, tier: str) -> str:
    if tier in TIER_KEYS:
        return get_tier(guild_id, tier)["label"]
    return str(tier)


async def _send_mod_log(bot, guild, embed: discord.Embed):
    if guild is None:
        return
    channel_id = get_guild_setting(guild.id, MOD_LOG_CHANNEL_KEY)
    channel = await _fetch_channel(bot, channel_id) if channel_id else None
    if channel is None:
        return
    try:
        await channel.send(embed=embed)
    except Exception as e:
        print(f"Rank log failed in {guild.id}: {e}")


def _parse_verdict(text: str) -> dict | None:
    """Read the JSON object the AI returns, even with extra text around it."""
    if not text:
        return None
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    try:
        score = int(float(data.get("score", 0)))
    except (TypeError, ValueError):
        score = 0
    tier = str(data.get("tier", "")).lower().strip()
    verdict = str(data.get("verdict", "")).lower().strip()
    reason = str(data.get("reason", "")).strip()[:400]
    if tier not in TIER_KEYS:
        return None
    if verdict not in ("accept", "reject"):
        return None
    return {"score": max(0, min(100, score)), "tier": tier, "verdict": verdict, "reason": reason}


# ========== AI ==========
def _interview_system(app: dict, tier: dict) -> str:
    return (
        "You are a senior animator. You interview applicants for the animator ranks "
        "of a Discord community.\n"
        f"Rank the applicant asks for: {tier['label']}\n"
        f"What that rank requires: {tier['criteria']}\n"
        "Rules:\n"
        "- Ask exactly one question at a time, in at most two sentences.\n"
        "- Find out their skills, experience, tools and portfolio.\n"
        f"- Ask at most {MAX_QUESTIONS} questions in total. This is a short interview.\n"
        "- Do not judge, praise, give a score or decide.\n"
        "- Do not repeat a question that is already answered.\n"
        "- Reply in English only. No emojis."
    )


async def _ai_question(app: dict) -> str | None:
    tier = get_tier(app["guild_id"], app["tier"])
    transcript = load_transcript(app)
    msgs = [
        {"role": entry["role"], "content": entry.get("text", "")}
        for entry in transcript[-12:]
        if entry.get("role") in ("user", "assistant")
    ]
    if not msgs:
        msgs = [{"role": "user", "content": "Begin the interview. Ask the first question."}]
    reply = await _ai_request(_interview_system(app, tier), msgs)
    if not reply:
        return None
    reply = reply.strip().strip('"')
    # The stored transcript adds a counter; the model should not see it.
    reply = re.sub(r"^\*\*Question \d+/\d+\*\*\s*-\s*", "", reply)
    return reply[:400] or None


def _verdict_system(app: dict, tier: dict) -> str:
    return (
        "You review one animator rank application. You get the rank, its "
        "requirements and the whole interview.\n"
        f"Rank applied for: {tier['label']}\n"
        f"Requirements: {tier['criteria']}\n"
        "Rules:\n"
        "- Judge only from the interview. Do not invent facts.\n"
        "- A missing portfolio or no finished work is a reason to reject.\n"
        f"- Give an accept only when the score is {AI_PASS_SCORE} or higher.\n"
        "- Reply with ONE JSON object and nothing else, in this exact shape:\n"
        '{"score": 0-100, "tier": "newbie|intermediate|veteran", '
        '"verdict": "accept|reject", "reason": "max 300 characters"}\n'
        "- \"tier\" is the rank that fits the work, which may be a lower rank.\n"
        "- Write the reason in English."
    )


async def _ai_verdict(app: dict) -> dict | None:
    tier = get_tier(app["guild_id"], app["tier"])
    transcript = format_transcript(load_transcript(app), limit=6000)
    msgs = [{
        "role": "user",
        "content": f"Interview:\n{transcript}\n\nReturn the JSON verdict now.",
    }]
    reply = await _ai_request(_verdict_system(app, tier), msgs)
    return _parse_verdict(reply or "")


# ========== INTERVIEW FLOW ==========
async def _close_thread(bot, channel_id: int, text: str = None):
    channel = await _fetch_channel(bot, channel_id)
    if channel is None or not isinstance(channel, discord.Thread):
        return
    try:
        if text:
            await channel.send(text)
        await channel.edit(archived=True, locked=True)
    except Exception as e:
        print(f"Could not close rank thread {channel_id}: {e}")


async def ask_question(bot, app_id: int):
    """Ask the next question, or end the interview at the last one."""
    app = get_application(app_id)
    if app is None or app["status"] != "OPEN":
        return
    transcript = load_transcript(app)
    answered = answer_count(transcript)

    if answered >= MAX_QUESTIONS:
        await finish_interview(bot, app_id)
        return

    question = None
    if app["mode"] in (MODE_RECOMMEND, MODE_AUTO) and AI_ENABLED:
        try:
            question = await _ai_question(app)
        except Exception as e:
            print(f"Rank AI question failed for #{app_id}: {e}")
    if not question:
        question = DEFAULT_QUESTIONS[min(answered, len(DEFAULT_QUESTIONS) - 1)]
    question = f"**Question {answered + 1}/{MAX_QUESTIONS}** - {question}"

    channel = await _fetch_channel(bot, app["channel_id"])
    if channel is None:
        return
    try:
        await channel.send(question)
        add_transcript(app_id, "assistant", question)
    except Exception as e:
        print(f"Could not ask a rank question in {app['channel_id']}: {e}")


async def finish_interview(bot, app_id: int):
    """Make the decision or send the application to the staff."""
    app = get_application(app_id)
    if app is None or app["status"] != "OPEN":
        return

    channel = await _fetch_channel(bot, app["channel_id"])
    if channel:
        try:
            await channel.send(
                "📋 That is every question. Thank you! Your application is now "
                "with the staff."
            )
        except Exception:
            pass

    verdict = None
    if app["mode"] in (MODE_RECOMMEND, MODE_AUTO) and AI_ENABLED:
        try:
            verdict = await _ai_verdict(app)
        except Exception as e:
            print(f"Rank AI verdict failed for #{app_id}: {e}")

    current = get_application(app_id)
    if current is None or current["status"] != "OPEN":
        return

    if verdict:
        set_application(
            app_id,
            status="REVIEW",
            ai_score=verdict["score"],
            ai_tier=verdict["tier"],
            ai_verdict=verdict["verdict"],
            ai_reason=verdict["reason"],
        )
    else:
        set_application(app_id, status="REVIEW")

    app = get_application(app_id)
    if app["mode"] == MODE_AUTO and verdict:
        accepted = verdict["verdict"] == "accept" and verdict["score"] >= AI_PASS_SCORE
        tier = verdict["tier"] if accepted else None
        error = await decide_application(
            bot, app_id, reviewer=None, accepted=accepted,
            reason=verdict["reason"], tier_key=tier, auto=True,
        )
        if error:
            print(f"Auto decision failed for #{app_id}: {error}")
            await post_review(bot, app_id)
        return

    await post_review(bot, app_id)


def build_review_embed(guild, app: dict) -> discord.Embed:
    tier = get_tier(app["guild_id"], app["tier"])
    accepted = app["status"] == "ACCEPTED"
    color = (
        discord.Color.green() if accepted
        else discord.Color.red() if app["status"] == "DENIED"
        else discord.Color.orange()
    )
    embed = discord.Embed(
        title=f"Rank application #{app['id']}",
        color=color,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(name="Applicant", value=f"<@{app['user_id']}>", inline=True)
    embed.add_field(name="Rank applied for", value=tier["label"], inline=True)
    embed.add_field(
        name="Interview", value=f"in <#{app['channel_id']}>", inline=True
    )
    if app["ai_score"] is not None:
        embed.add_field(
            name="AI suggestion",
            value=(
                f"**{app['ai_verdict'].title()}** - score **{app['ai_score']}/100**\n"
                f"Rank suggested: **{_tier_label(app['guild_id'], app['ai_tier'])}**\n"
                f"{app['ai_reason'] or '*no reason*'}"
            ),
            inline=False,
        )
    else:
        embed.add_field(
            name="AI suggestion",
            value="Not available. Decide from the interview.",
            inline=False,
        )

    transcript = format_transcript(load_transcript(app))
    chunks = [transcript[i:i + 1000] for i in range(0, len(transcript), 1000)] or ["*empty*"]
    for index, chunk in enumerate(chunks[:3], start=1):
        name = "Interview" if index == 1 else f"Interview (part {index})"
        embed.add_field(name=name, value=chunk, inline=False)

    embed.add_field(
        name="Status", value=STATUS_LABELS.get(app["status"], app["status"]), inline=False
    )
    embed.set_footer(text="A moderator with Manage Messages can decide.")
    return embed


async def post_review(bot, app_id: int):
    app = get_application(app_id)
    if app is None:
        return
    guild = bot.get_guild(app["guild_id"])
    embed = build_review_embed(guild, app)

    channel = await _fetch_channel(bot, get_review_channel(app["guild_id"]))
    if channel is None:
        channel = await _fetch_channel(bot, app["channel_id"])
        if channel:
            try:
                await channel.send(
                    "Staff: no review channel is set. Decide here, or set one "
                    "with `/rank_setup`."
                )
            except Exception:
                pass
    if channel is None:
        print(f"No channel for the review of rank application #{app_id}")
        return

    try:
        message = await channel.send(embed=embed, view=RankReviewView())
    except Exception as e:
        print(f"Could not post rank application #{app_id}: {e}")
        return
    set_application(app_id, review_channel_id=channel.id, review_message_id=message.id)


async def update_review_message(bot, app_id: int):
    """Refresh the review embed after a decision."""
    app = get_application(app_id)
    if app is None or not app["review_message_id"]:
        return
    channel = await _fetch_channel(bot, app["review_channel_id"])
    if channel is None:
        return
    try:
        message = await channel.fetch_message(app["review_message_id"])
        await message.edit(embed=build_review_embed(bot.get_guild(app["guild_id"]), app), view=None)
    except Exception as e:
        print(f"Could not update rank review message for #{app_id}: {e}")


async def _dm(user_id: int, bot, embed: discord.Embed):
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        await user.send(embed=embed)
    except Exception as e:
        print(f"Rank DM failed for {user_id}: {e}")


async def start_application(bot, guild, member, tier: str, channel):
    """Open the thread and ask the first question. Return (thread, error)."""
    if tier not in TIER_KEYS:
        return None, "That rank does not exist."

    config = get_tier(guild.id, tier)
    role = guild.get_role(config["role_id"]) if config["role_id"] else None
    if role is None:
        return None, (
            f"The staff have not set the role for **{config['label']}** yet. "
            "Please try again later."
        )

    existing = find_user_open_application(guild.id, member.id)
    if existing:
        return None, f"You already have an open application: <#{existing['channel_id']}>"

    base = channel.parent if isinstance(channel, discord.Thread) else channel
    if base is None or not hasattr(base, "create_thread"):
        return None, "This channel cannot hold an application thread. Use `/rank_apply` in a text channel."

    name = f"rank-{tier}-{member.display_name}"[:95]
    thread = None
    try:
        thread = await base.create_thread(
            name=name, type=discord.ChannelType.private_thread, invitable=False
        )
    except Exception:
        try:
            thread = await base.create_thread(name=name, type=discord.ChannelType.public_thread)
        except Exception as e:
            return None, f"The application thread could not be created: `{e}`"

    try:
        await thread.add_user(member)
    except Exception:
        pass

    mode = effective_mode(guild.id)
    app_id = create_application(guild.id, member.id, tier, thread.id, mode)

    mode_text = MODE_LABELS.get(mode, MODE_LABELS[MODE_MANUAL])
    embed = discord.Embed(
        title=f"{config['label']} application",
        description=(
            f"{member.mention}, answer the questions below. Type `cancel` to stop.\n\n"
            f"**What this rank needs:**\n{config['criteria']}\n\n"
            f"**Review:** {mode_text}\n"
            f"**Questions:** {MAX_QUESTIONS}\n\n"
            "A moderator can read this thread. The application ID is "
            f"`#{app_id}`."
        ),
        color=discord.Color.blurple(),
    )
    try:
        await thread.send(content=member.mention, embed=embed)
        await ask_question(bot, app_id)
    except Exception as e:
        print(f"Could not start rank application #{app_id}: {e}")
        set_application(app_id, status="CANCELLED")
        return None, f"The interview could not start: `{e}`"
    return thread, None


async def handle_rank_message(bot, message) -> bool:
    """True when the message belongs to an open application."""
    if message.guild is None or message.author.bot:
        return False
    app = find_open_application(message.guild.id, message.channel.id)
    if not app or message.author.id != app["user_id"]:
        return False

    text = (message.content or "").strip()
    if not text:
        return False
    if text.lower() in ("cancel", "stop", "batal", "quit"):
        set_application(app["id"], status="CANCELLED")
        await _close_thread(
            bot, app["channel_id"],
            "Application cancelled. You can apply again any time with `/rank_apply`.",
        )
        return True

    add_transcript(app["id"], "user", text[:MAX_ANSWER_LENGTH])
    await ask_question(bot, app["id"])
    return True


# ========== DECISION ==========
async def decide_application(
    bot, app_id: int, reviewer, accepted: bool, reason: str = "",
    tier_key: str = None, auto: bool = False,
) -> str | None:
    """Give or refuse the rank. Return an error text, or None on success."""
    app = get_application(app_id)
    if app is None:
        return f"Rank application #{app_id} does not exist."
    if app["status"] != "REVIEW":
        return f"Rank application #{app_id} was already reviewed."
    if not claim_application(app_id):
        return "Another moderator is deciding this application right now."

    def fail(text: str) -> str:
        set_application(app_id, status="REVIEW")
        return text

    guild = bot.get_guild(app["guild_id"])
    if guild is None:
        return fail("The server is not available.")
    member = await _fetch_member(guild, app["user_id"])
    if member is None:
        return fail("That member is no longer in the server.")

    role = None
    if accepted:
        target_tier = tier_key if tier_key in TIER_KEYS else app["tier"]
        role_id = get_tier(guild.id, target_tier)["role_id"]
        role = guild.get_role(role_id) if role_id else None
        if role is None:
            return fail(
                f"The role for **{_tier_label(guild.id, target_tier)}** is not set. "
                "Set it in `/rank_setup` first."
            )
        if guild.me and role >= guild.me.top_role:
            return fail("My role must be above that rank role in the server role list.")
        try:
            await member.add_roles(role, reason=f"Rank application #{app_id} accepted")
        except discord.HTTPException as e:
            return fail(f"The role could not be given: `{e}`")

        # A member holds one animator rank at a time.
        for other in TIER_KEYS:
            if other == target_tier:
                continue
            other_id = get_tier(guild.id, other)["role_id"]
            other_role = guild.get_role(other_id) if other_id else None
            if other_role and other_role in member.roles:
                try:
                    await member.remove_roles(other_role, reason=f"Rank application #{app_id}")
                except discord.HTTPException:
                    pass
        app["tier"] = target_tier if tier_key in TIER_KEYS else app["tier"]

    set_application(
        app_id,
        status="ACCEPTED" if accepted else "DENIED",
        reviewer_id=reviewer.id if reviewer else None,
        decision_reason=(reason or "")[:500],
        decided_at=datetime.now().isoformat(),
    )

    tier = get_tier(guild.id, app["tier"])
    if accepted:
        dm = discord.Embed(
            title="Rank application accepted",
            description=(
                f"Congratulations! You now have **{role.name}** in **{guild.name}**."
            ),
            color=discord.Color.green(),
        )
        if reason:
            dm.add_field(name="Note from the staff", value=reason, inline=False)
    else:
        dm = discord.Embed(
            title="Rank application declined",
            description=f"Your **{tier['label']}** application in **{guild.name}** was declined.",
            color=discord.Color.red(),
        )
        if reason:
            dm.add_field(name="Reason", value=reason, inline=False)
        dm.set_footer(text="You can apply again later with /rank_apply.")
    await _dm(app["user_id"], bot, dm)

    thread_note = (
        f"✅ Your application was **accepted**. You now have **{role.name}**."
        if accepted else "❌ Your application was **declined**. You can apply again later."
    )
    await _close_thread(bot, app["channel_id"], thread_note)

    log = discord.Embed(
        title="Rank application decided",
        color=discord.Color.green() if accepted else discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    log.add_field(name="Application", value=f"#{app_id}", inline=True)
    log.add_field(name="Member", value=f"<@{app['user_id']}>", inline=True)
    log.add_field(name="Rank", value=tier["label"], inline=True)
    log.add_field(
        name="Decided by",
        value="AI (automatic)" if auto else (f"<@{reviewer.id}>" if reviewer else "unknown"),
        inline=False,
    )
    if reason:
        log.add_field(name="Reason", value=reason[:1000], inline=False)
    await _send_mod_log(bot, guild, log)

    if auto:
        channel = await _fetch_channel(bot, get_review_channel(guild.id))
        if channel:
            try:
                await channel.send(embed=log)
            except Exception:
                pass
    else:
        await update_review_message(bot, app_id)
    return None


def _review_app_id(interaction: discord.Interaction) -> int:
    try:
        title = interaction.message.embeds[0].title or ""
        return int(title.rsplit("#", 1)[1].strip())
    except Exception:
        return 0


class DenyRankModal(discord.ui.Modal, title="Decline the application"):
    def __init__(self, app_id: int):
        super().__init__(timeout=300)
        self.app_id = app_id
        self.reason = discord.ui.TextInput(
            label="Reason sent to the applicant",
            style=discord.TextStyle.paragraph,
            placeholder="For example: the portfolio has no finished animation yet.",
            max_length=500,
            required=True,
        )
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        error = await decide_application(
            interaction.client, self.app_id, interaction.user, False,
            self.reason.value.strip(),
        )
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
        await interaction.response.send_message(
            f"Rank application #{self.app_id} was declined.", ephemeral=True
        )


class RankReviewView(discord.ui.View):
    """Accept or Deny buttons on a review message. Works after a restart."""

    def __init__(self):
        super().__init__(timeout=None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.manage_messages:
            return True
        await interaction.response.send_message(
            "You need Manage Messages to decide a rank application.", ephemeral=True
        )
        return False

    @discord.ui.button(label="Accept", style=discord.ButtonStyle.success,
                       custom_id="rank_review_accept")
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        app_id = _review_app_id(interaction)
        if not app_id:
            return await interaction.response.send_message(
                "Application ID not found.", ephemeral=True
            )
        await interaction.response.defer()
        app = get_application(app_id)
        tier_key = app["ai_tier"] if app and app["ai_verdict"] == "accept" else None
        error = await decide_application(
            interaction.client, app_id, interaction.user, True,
            (app["ai_reason"] or "") if app else "", tier_key=tier_key,
        )
        if error:
            return await interaction.followup.send(error, ephemeral=True)
        await interaction.followup.send(
            f"Rank application #{app_id} was accepted.", ephemeral=True
        )

    @discord.ui.button(label="Deny", style=discord.ButtonStyle.danger,
                       custom_id="rank_review_deny")
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
        app_id = _review_app_id(interaction)
        if not app_id:
            return await interaction.response.send_message(
                "Application ID not found.", ephemeral=True
            )
        await interaction.response.send_modal(DenyRankModal(app_id))


# ========== MEMBER PANEL ==========
def build_apply_embed(guild_id: int) -> discord.Embed:
    embed = discord.Embed(
        title="🎨 Animator ranks",
        description=(
            "Pick a rank below. The bot opens a private thread and asks a few "
            "questions. A moderator decides after the interview."
        ),
        color=discord.Color.blurple(),
    )
    for tier in TIER_KEYS:
        config = get_tier(guild_id, tier)
        role = f"<@&{config['role_id']}>" if config["role_id"] else "*role not set*"
        embed.add_field(
            name=f"{config['label']} - {role}",
            value=config["criteria"] or "*no description*",
            inline=False,
        )
    embed.set_footer(text="You need one finished animation to start.")
    return embed


class RankApplyView(discord.ui.View):
    """The dropdown on the apply panel. Works after a restart."""

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.select(
        placeholder="Choose the rank you apply for",
        custom_id="rank_apply_select",
        options=[
            discord.SelectOption(label="Newbie", value="newbie",
                                 description="New to animation"),
            discord.SelectOption(label="Intermediate", value="intermediate",
                                 description="Animates regularly with a portfolio"),
            discord.SelectOption(label="Veteran", value="veteran",
                                 description="Years of experience"),
        ],
    )
    async def pick(self, interaction: discord.Interaction, select: discord.ui.Select):
        await interaction.response.defer(ephemeral=True, thinking=True)
        thread, error = await start_application(
            interaction.client, interaction.guild, interaction.user,
            select.values[0], interaction.channel,
        )
        if error:
            return await interaction.followup.send(error, ephemeral=True)
        await interaction.followup.send(
            f"Your application is in {thread.mention}. Answer the questions there.",
            ephemeral=True,
        )


async def rank_apply_command(interaction: discord.Interaction, tier: str = None):
    if tier is None:
        return await interaction.response.send_message(
            embed=build_apply_embed(interaction.guild.id),
            view=RankApplyView(),
            ephemeral=True,
        )
    await interaction.response.defer(ephemeral=True, thinking=True)
    thread, error = await start_application(
        interaction.client, interaction.guild, interaction.user, tier,
        interaction.channel,
    )
    if error:
        return await interaction.followup.send(error, ephemeral=True)
    await interaction.followup.send(
        f"Your application is in {thread.mention}. Answer the questions there.",
        ephemeral=True,
    )


# ========== SETUP PANEL ==========
class TierCriteriaModal(discord.ui.Modal, title="Rank details"):
    def __init__(self, panel: "RankSetupView"):
        super().__init__(timeout=600)
        self.panel = panel
        config = get_tier(panel.guild_id, panel.selected)
        self.label_input = discord.ui.TextInput(
            label="Name of the rank",
            default=config["label"],
            max_length=80,
        )
        self.criteria_input = discord.ui.TextInput(
            label="What this rank needs",
            style=discord.TextStyle.paragraph,
            default=config["criteria"],
            max_length=1000,
        )
        self.add_item(self.label_input)
        self.add_item(self.criteria_input)

    async def on_submit(self, interaction: discord.Interaction):
        save_tier(
            self.panel.guild_id, self.panel.selected,
            label=self.label_input.value.strip(),
            criteria=self.criteria_input.value.strip(),
        )
        self.panel.rebuild()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class RankSetupView(OwnerPanelView):
    """Staff panel: rank roles, criteria, review channel and the AI mode."""

    panel_title = "🎨 Animator ranks"

    def __init__(self, author_id: int, guild_id: int, channel_id: int):
        super().__init__(author_id, close_row=4)
        self.guild_id = guild_id
        self.channel_id = channel_id
        self.selected = TIER_KEYS[0]

        self.tier_select = discord.ui.Select(row=0, options=self.tier_options())
        self.tier_select.callback = self.pick_tier
        self.add_item(self.tier_select)

        self.role_select = discord.ui.RoleSelect(
            placeholder=f"Role that gives {get_tier(guild_id, self.selected)['label']}",
            row=1,
        )
        self.role_select.callback = self.pick_role
        self.add_item(self.role_select)

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Review channel for staff decisions",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            row=2,
        )
        self.channel_select.callback = self.pick_review_channel
        self.add_item(self.channel_select)

    def tier_options(self):
        return [
            discord.SelectOption(
                label=get_tier(self.guild_id, tier)["label"][:100],
                value=tier,
                default=tier == self.selected,
            )
            for tier in TIER_KEYS
        ]

    def rebuild(self):
        self.tier_select.options = self.tier_options()
        self.role_select.placeholder = (
            f"Role that gives {get_tier(self.guild_id, self.selected)['label']}"[:150]
        )

    def panel_embed(self) -> discord.Embed:
        tiers = all_tiers(self.guild_id)
        lines = []
        for tier in TIER_KEYS:
            config = tiers[tier]
            role = f"<@&{config['role_id']}>" if config["role_id"] else "**not set**"
            lines.append(f"**{config['label']}** - {role}\n{config['criteria'][:200]}")

        review = get_review_channel(self.guild_id)
        mode = effective_mode(self.guild_id)
        mode_text = MODE_LABELS[mode]
        if mode != get_mode(self.guild_id):
            mode_text += " (no AI provider is configured)"
        embed = discord.Embed(
            title=self.panel_title,
            description="\n\n".join(lines),
            color=discord.Color.gold(),
        )
        embed.add_field(
            name="How applications run",
            value=(
                f"**Mode:** {mode_text}\n"
                f"**Review channel:** {f'<#{review}>' if review else 'not set'}\n"
                f"**Questions per interview:** {MAX_QUESTIONS}\n"
                f"**AI:** {'ready' if AI_ENABLED else 'off'}"
            ),
            inline=False,
        )
        embed.set_footer(
            text=(
                "Pick a rank, then its role. Only this moderator can use this panel."
            )
        )
        return embed

    async def pick_tier(self, interaction: discord.Interaction):
        self.selected = self.tier_select.values[0]
        self.rebuild()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def pick_role(self, interaction: discord.Interaction):
        role = self.role_select.values[0]
        if role.is_default():
            return await interaction.response.send_message(
                "You cannot use @everyone as a rank role.", ephemeral=True
            )
        if role.managed:
            return await interaction.response.send_message(
                "That role belongs to an integration, so the bot cannot give it.",
                ephemeral=True,
            )
        if role >= interaction.guild.me.top_role:
            return await interaction.response.send_message(
                "My role must be above that role in the server role list.",
                ephemeral=True,
            )
        save_tier(self.guild_id, self.selected, role_id=role.id)
        self.rebuild()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def pick_review_channel(self, interaction: discord.Interaction):
        set_guild_setting(self.guild_id, RANK_REVIEW_CHANNEL_KEY,
                          int(self.channel_select.values[0].id))
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Edit Rank", style=discord.ButtonStyle.secondary, row=3)
    async def edit_rank(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(TierCriteriaModal(self))

    @discord.ui.button(label="Change Mode", style=discord.ButtonStyle.primary, row=3)
    async def change_mode(self, interaction: discord.Interaction, button: discord.ui.Button):
        order = [MODE_RECOMMEND, MODE_AUTO, MODE_MANUAL]
        current = order.index(get_mode(self.guild_id))
        new_mode = order[(current + 1) % len(order)]
        set_mode(self.guild_id, new_mode)
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Post Apply Panel", style=discord.ButtonStyle.success, row=4)
    async def post_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel = await _fetch_channel(interaction.client, self.channel_id)
        if channel is None:
            return await interaction.response.send_message(
                "That channel is not available.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        try:
            await channel.send(embed=build_apply_embed(self.guild_id), view=RankApplyView())
        except discord.Forbidden:
            return await interaction.followup.send(
                f"The bot cannot send messages in {channel.mention}.", ephemeral=True
            )
        except Exception as e:
            return await interaction.followup.send(
                f"The panel could not be posted: `{e}`", ephemeral=True
            )
        await interaction.followup.send(
            f"Apply panel posted in {channel.mention}.", ephemeral=True
        )


async def send_rank_setup(interaction: discord.Interaction):
    view = RankSetupView(interaction.user.id, interaction.guild.id, interaction.channel.id)
    await interaction.response.send_message(embed=view.panel_embed(), view=view, ephemeral=True)
