import hashlib
import json
import io
import os


def _load_env_file():
    """Load KEY=VALUE pairs from .env next to this file. Real env vars win."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            lines = f.readlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()

import training_data
import random
import secrets
import sqlite3
import time
import traceback
from rank_card import generate_rank_card
from student_id import migrate_student_id_db, sync_student_ids, get_student_id
import school
from datetime import datetime, timedelta
import discord
from discord import app_commands
from discord.ext import commands, tasks

from chat import (
    get_text_setting, set_text_setting,
    handle_chat, build_server_text,
    ai_summary, AI_ENABLED,
    auto_reply_enabled, set_auto_reply_enabled,
    _get_user_memories, _clear_user_memories,
    handle_feedback_reaction,
)
from market import (
    OpenMarketRequestView, MarketReviewView, DB_NAME, RemovePostModal, get_setting, set_setting,
    migrate_market_db, run_market_expiry, send_my_posts, send_market_search, format_market_limits,
    LISTING_TYPES, ContactPosterView, market_skill_names,
    MarketSetupPanelView,
    DEFAULT_COOLDOWN_HOURS, DEFAULT_MAX_ACTIVE_POSTS, DEFAULT_EXPIRY_DAYS,
    get_market_role_overrides, get_market_role_override, set_market_role_override,
    remove_market_role_override,
)
from economy import (
    migrate_economy_db, send_balance, send_daily, send_work, send_pay, send_leaderboard,
    LEADERBOARD_CHANNEL_KEY, SHOP_CHANNEL_KEY, MOD_LOG_CHANNEL_KEY, HONEYPOT_CHANNEL_KEY, HONEYPOT_BAN_COUNT_KEY, HONEYPOT_MESSAGE_KEY, BOBUX_CAP_KEY,
    BOBUX_CAP_DEFAULT, get_guild_setting, set_guild_setting,
    update_work_config, format_work_config, format_bobux_cap, enforce_command_channel,
    get_balance, add_balance, get_bonuses, format_coins, CURRENCY_EMOJI,
    get_work_config, WORK_COOLDOWN_KEY, WORK_MIN_KEY, WORK_MAX_KEY,
    WORK_COOLDOWN_MINUTES, WORK_MIN, WORK_MAX,
    MAX_WORK_COOLDOWN_MINUTES, MAX_WORK_INCOME, MAX_TRANSFER
)
from guide import send_help
from command_groups import group_commands
from club import (
    migrate_club_db, get_club_roles, set_club_roles, save_club_image,
    add_club_panel, get_club_panels, remove_club_panel,
    is_club_panels_scanned, mark_club_panels_scanned,
)
from actions import (
    get_allowed_users, allow_user, revoke_user,
    get_event_reference, set_event_reference, clear_event_reference,
    fetch_image, make_image_filename, MAX_IMAGE_BYTES,
)
import audit
import automod
import antiraid
from panel import OwnerPanelView
from shop import (
    migrate_shop_db, send_shop, send_buy, send_inventory, send_set_item_panel,
    send_manage_item_panel, get_shop_items
)
from trivia import (
    migrate_trivia_db, send_trivia_panel, tick as trivia_tick, record_answer as record_trivia_answer,
    TICK_SECONDS as TRIVIA_TICK_SECONDS, TRIVIA_REMINDER_CHANNEL_KEY
)
import daily_fun
from level_rewards import (
    migrate_level_rewards_db, set_level_reward, remove_level_reward, get_level_rewards,
    grant_level_rewards, apply_rewards_to_members, send_level_rewards_panel, MAX_REWARD_LEVEL
)
from blackjack import send_blackjack, MIN_BET as BLACKJACK_MIN_BET, MAX_BET as BLACKJACK_MAX_BET
from rps import send_rps, MIN_BET as RPS_MIN_BET, MAX_BET as RPS_MAX_BET
from welcome import (
    migrate_welcome_db, send_welcome, send_welcome_panel, send_goodbye, send_goodbye_panel
)
from achievements import (
    migrate_achievements_db, send_achievements, check_achievements,
    send_badge_panel, resolve_badge, format_unlock
)
from ranking import (
    migrate_ranking_db, send_rank_setup, send_ticket_setup, handle_rank_message,
    RankReviewView, TicketPanelView, TicketCloseView, RANK_REVIEW_CHANNEL_KEY,
    add_track, delete_track, save_tier, add_topic, delete_topic, post_ticket_panel,
    validate_rank_role, track_autocomplete, topic_autocomplete, get_tracks, get_topics,
    record_ticket_message, save_track_questions, clear_track_questions,
    get_track_questions, TIER_KEYS, expire_stale_applications,
)

# RDS AI Instructor modules
import instructor as rds_instructor
import knowledge_base as rds_kb
import lesson_manager as rds_lessons
import quiz_manager as rds_quiz
import voice_manager as rds_voice_mod

intents = discord.Intents.default()
intents.message_content = True
# Dibutuhkan agar welcome message bisa dikirim saat ada member baru masuk.
intents.members = True
# Dibutuhkan agar status (online/idle/dnd/offline) user bisa dibaca untuk warna border rank card.
intents.presences = True
bot = commands.Bot(command_prefix="!", intents=intents)



def _unwrap_error(error):
    """Return the innermost exception wrapped by discord.py errors."""
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        original = getattr(current, "original", None)
        if original is None:
            break
        current = original
    return current


def is_rate_limit_error(error) -> bool:
    """True for Discord's Cloudflare block (HTML 429 / error 1015)."""
    err = _unwrap_error(error)
    if not isinstance(err, discord.HTTPException) or getattr(err, "status", None) != 429:
        return False
    text = (getattr(err, "text", "") or "").lower()
    return "<html" in text or "cloudflare" in text or "1015" in text or "access denied" in text


def error_log_text(error) -> str:
    """Keep logs short; never print a full HTML error page."""
    if is_rate_limit_error(error):
        return "Discord rate limit block (Cloudflare 1015)."
    text = str(error).strip()
    first_line = text.splitlines()[0] if text else type(error).__name__
    return first_line[:200]


async def reply_interaction_message(interaction: discord.Interaction, msg: str):
    """Send an ephemeral notice without raising if Discord rejects it."""
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


async def _log_ui_error(interaction: discord.Interaction, error: Exception) -> bool:
    """Log a rate-limit block from a view or modal. Return True if handled.

    Nothing is sent back: another request during a block only makes it worse.
    """
    if not is_rate_limit_error(error):
        return False
    guild_id = getattr(interaction.guild, "id", None)
    print(f"[RATE-LIMIT] Discord blocked a request (guild={guild_id}, user={interaction.user.id}).")
    return True


_original_view_on_error = discord.ui.View.on_error


async def _safe_view_on_error(self, interaction, error):
    if await _log_ui_error(interaction, error):
        return
    await _original_view_on_error(self, interaction, error)


discord.ui.View.on_error = _safe_view_on_error

_original_modal_on_error = getattr(getattr(discord.ui, "Modal", None), "on_error", None)
if _original_modal_on_error is not None:
    async def _safe_modal_on_error(self, interaction, error):
        if await _log_ui_error(interaction, error):
            return
        await _original_modal_on_error(self, interaction, error)

    discord.ui.Modal.on_error = _safe_modal_on_error

daily_fun.register_commands(bot)

# RDS AI Instructor voice manager
rds_voice = rds_voice_mod.VoiceManager(bot)


def migrate_levels_db(cursor):
    """Pastikan tabel levels memakai PK (user_id, guild_id).

    Skema lama memakai user_id sebagai PRIMARY KEY, sehingga member yang ada di
    lebih dari satu server bentrok (IntegrityError) dan XP antar-server tercampur.
    """
    columns = cursor.execute("PRAGMA table_info(levels)").fetchall()
    pk_columns = [column[1] for column in columns if column[5]]
    if columns and pk_columns == ["user_id"]:
        cursor.execute("DROP TABLE IF EXISTS levels_old")
        cursor.execute("ALTER TABLE levels RENAME TO levels_old")
        cursor.execute('''CREATE TABLE levels (
            user_id INTEGER NOT NULL,
            guild_id INTEGER NOT NULL,
            xp INTEGER DEFAULT 0,
            level INTEGER DEFAULT 0,
            PRIMARY KEY (user_id, guild_id)
        )''')
        cursor.execute(
            "INSERT OR IGNORE INTO levels (user_id, guild_id, xp, level) "
            "SELECT user_id, guild_id, xp, level FROM levels_old"
        )
        cursor.execute("DROP TABLE levels_old")

    cursor.execute('''CREATE TABLE IF NOT EXISTS levels (
        user_id INTEGER NOT NULL,
        guild_id INTEGER NOT NULL,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 0,
        PRIMARY KEY (user_id, guild_id)
    )''')


def init_db():
    with sqlite3.connect(DB_NAME) as conn:
        # WAL lets reads continue while another part of the bot writes.
        conn.execute("PRAGMA journal_mode=WAL")
        cursor = conn.cursor()

        cursor.execute('''CREATE TABLE IF NOT EXISTS channel_schedules (
            channel_id INTEGER PRIMARY KEY,
            delay_minutes INTEGER NOT NULL,
            next_run TEXT NOT NULL
        )''')

        cursor.execute("PRAGMA table_info(auto_messages)")
        columns = [col[1] for col in cursor.fetchall()]
        if "delay_minutes" in columns:
            cursor.execute("""
                INSERT OR IGNORE INTO channel_schedules (channel_id, delay_minutes, next_run)
                SELECT channel_id, delay_minutes, next_run FROM auto_messages
            """)
            cursor.execute("ALTER TABLE auto_messages RENAME TO auto_messages_old")
            cursor.execute('''CREATE TABLE auto_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_id INTEGER NOT NULL,
                message TEXT NOT NULL
            )''')
            cursor.execute("""
                INSERT INTO auto_messages (id, channel_id, message)
                SELECT id, channel_id, message FROM auto_messages_old
            """)
            cursor.execute("DROP TABLE auto_messages_old")

        cursor.execute('''CREATE TABLE IF NOT EXISTS auto_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            channel_id INTEGER NOT NULL,
            message TEXT NOT NULL
        )''')

        cursor.execute('''CREATE TABLE IF NOT EXISTS pending_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, author_id INTEGER NOT NULL,
            target_channel_id INTEGER NOT NULL, title TEXT NOT NULL,
            description TEXT NOT NULL, image_url TEXT, status TEXT DEFAULT 'PENDING'
        )''')

        cursor.execute('''CREATE TABLE IF NOT EXISTS market_posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, author_id INTEGER NOT NULL,
            listing_type TEXT NOT NULL, skills TEXT NOT NULL, title TEXT NOT NULL,
            description TEXT NOT NULL, rates_or_budget TEXT NOT NULL,
            portfolio TEXT, status TEXT DEFAULT 'PENDING', message_id INTEGER
        )''')

        cursor.execute('''CREATE TABLE IF NOT EXISTS config_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )''')
        migrate_market_db(cursor)
        migrate_economy_db(cursor)
        migrate_levels_db(cursor)
        migrate_shop_db(cursor)
        migrate_trivia_db(cursor)
        daily_fun.migrate_fun_db(cursor)
        migrate_level_rewards_db(cursor)
        migrate_student_id_db(cursor)
        migrate_welcome_db(cursor)
        migrate_achievements_db(cursor)
        migrate_ranking_db(cursor)
        migrate_club_db(cursor)
        conn.commit()


init_db()


def staff_only():
    """Mark a moderator command. Manage Messages opens every one of them."""
    def decorator(func):
        func = app_commands.default_permissions(manage_messages=True)(func)
        func = app_commands.checks.has_permissions(manage_messages=True)(func)
        func = app_commands.guild_only()(func)
        return func
    return decorator


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    if isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)):
        msg = "You don't have permission to use this command."
    elif is_rate_limit_error(error):
        guild_id = getattr(interaction.guild, "id", None)
        print(f"[RATE-LIMIT] Discord blocked a command (guild={guild_id}, user={interaction.user.id}).")
        return  # jangan kirim pesan lagi saat sedang diblokir
    else:
        # Detail error hanya masuk log; user cuma dapat kode rujukan singkat.
        error_id = secrets.token_hex(3).upper()
        guild_id = getattr(interaction.guild, "id", None)
        print(f"[ERR-{error_id}] Command error (guild={guild_id}, user={interaction.user.id})")
        traceback.print_exception(type(error), error, error.__traceback__)
        msg = (
            "Something went wrong while running that command."
            f" Reference: `ERR-{error_id}` - staff can look it up in the bot logs."
        )
    await reply_interaction_message(interaction, msg)


# BACKGROUND TASKS
@tasks.loop(minutes=1)
async def check_scheduled_messages():
    now_str = datetime.now().isoformat()
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        due_channels = cursor.execute(
            "SELECT channel_id, delay_minutes FROM channel_schedules WHERE next_run <= ?",
            (now_str,)
        ).fetchall()

        for ch_id, delay in due_channels:
            msgs = cursor.execute(
                "SELECT message FROM auto_messages WHERE channel_id = ?", (ch_id,)
            ).fetchall()

            if msgs:
                chosen_msg = random.choice(msgs)[0]
                ch = bot.get_channel(ch_id)
                if not ch:
                    try:
                        ch = await bot.fetch_channel(ch_id)
                    except Exception as e:
                        print(f"Failed to retrieve channel {ch_id}: {e}")
                        ch = None
                if ch:
                    try:
                        await ch.send(
                            chosen_msg,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except Exception as e:
                        print(f"Failed to send auto-message to the channel {ch_id}: {e}")

            next_run = (datetime.now() + timedelta(minutes=delay)).isoformat()
            cursor.execute(
                "UPDATE channel_schedules SET next_run = ? WHERE channel_id = ?",
                (next_run, ch_id)
            )
        conn.commit()


@check_scheduled_messages.before_loop
async def before_check_messages():
    await bot.wait_until_ready()


@tasks.loop(minutes=30)
async def check_market_expiry():
    try:
        await run_market_expiry(bot)
    except Exception as e:
        print(f"Market expiry check failed: {error_log_text(e)}")


@check_market_expiry.before_loop
async def before_check_market_expiry():
    await bot.wait_until_ready()


@tasks.loop(minutes=15)
async def check_rank_timeouts():
    try:
        closed = await expire_stale_applications(bot)
        if closed:
            print(f"Closed {closed} inactive rank interview(s).")
    except Exception as e:
        print(f"Rank timeout check failed: {error_log_text(e)}")


@check_rank_timeouts.before_loop
async def before_check_rank_timeouts():
    await bot.wait_until_ready()


@tasks.loop(seconds=TRIVIA_TICK_SECONDS)
async def check_trivia_events():
    try:
        await trivia_tick(bot)
    except Exception as e:
        print(f"Trivia scheduler failed: {error_log_text(e)}")


@check_trivia_events.before_loop
async def before_check_trivia_events():
    await bot.wait_until_ready()


@tasks.loop(seconds=60)
async def check_auto_quiz():
    try:
        await daily_fun.auto_quiz_tick(bot)
    except Exception as e:
        print(f"Auto quiz scheduler failed: {error_log_text(e)}")


@check_auto_quiz.before_loop
async def before_check_auto_quiz():
    await bot.wait_until_ready()


FIRST_MESSAGE_XP = 10
MESSAGE_XP_MIN, MESSAGE_XP_MAX = 15, 25
# XP anti-spam: one member earns message XP at most once per this many seconds.
XP_COOLDOWN_SECONDS = 30
_xp_cooldowns: dict[tuple[int, int], float] = {}


def award_message_xp(user_id: int, guild_id: int):
    """Add XP for one message atomically. Return (level, leveled_up).

    Messages sent during the cooldown give no XP and return (None, False).
    BEGIN IMMEDIATE keeps two messages processed at the same time from
    overwriting each other's XP or creating a duplicate row.
    """
    now = time.monotonic()
    key = (guild_id, user_id)
    last_award = _xp_cooldowns.get(key)
    if last_award is not None and now - last_award < XP_COOLDOWN_SECONDS:
        return None, False

    conn = sqlite3.connect(DB_NAME, timeout=10)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT xp, level FROM levels WHERE user_id = ? AND guild_id = ?",
            (user_id, guild_id)
        ).fetchone()

        xp_multiplier, _, _ = get_bonuses(user_id, guild_id)
        if row is None:
            xp, level, leveled_up = FIRST_MESSAGE_XP, 0, False
        else:
            xp, level = row
            gain = max(1, round(random.randint(MESSAGE_XP_MIN, MESSAGE_XP_MAX) * xp_multiplier))
            xp += gain
            leveled_up = False
            while xp >= get_xp_for_level(level):
                xp -= get_xp_for_level(level)
                level += 1
                leveled_up = True

        conn.execute(
            "INSERT INTO levels (user_id, guild_id, xp, level) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, guild_id) DO UPDATE SET xp = excluded.xp, level = excluded.level",
            (user_id, guild_id, xp, level)
        )
        conn.commit()
        _xp_cooldowns[key] = now
        return level, leveled_up
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    # --- HONEYPOT ---
    # Pesan apa pun di channel honeypot = spammer; ban otomatis.
    if message.guild:
        try:
            honeypot_id = get_guild_setting(message.guild.id, HONEYPOT_CHANNEL_KEY)
        except Exception:
            honeypot_id = 0
        if honeypot_id and message.channel.id == honeypot_id:
            member = message.author
            if isinstance(member, discord.Member) and not (
                member.guild_permissions.administrator or member.guild_permissions.manage_guild
            ):
                try:
                    await message.delete()
                except discord.HTTPException:
                    pass
                try:
                    await message.guild.ban(member, reason="Posted in honeypot channel")
                except discord.HTTPException as e:
                    print(f"Honeypot ban failed for {member.id}: {e}")
                else:
                    new_count = get_guild_setting(message.guild.id, HONEYPOT_BAN_COUNT_KEY) + 1
                    set_guild_setting(message.guild.id, HONEYPOT_BAN_COUNT_KEY, new_count)
                    honeypot_channel = message.channel
                    stored_msg_id = get_guild_setting(message.guild.id, HONEYPOT_MESSAGE_KEY)
                    if stored_msg_id and honeypot_channel:
                        try:
                            stored_msg = await honeypot_channel.fetch_message(stored_msg_id)
                            updated_embed = discord.Embed(
                                description=(
                                    "# 🚨 DO NOT POST IN THIS CHANNEL 🚨\n"
                                    "**This is a monitored spam-trap channel.**\n"
                                    "Any message sent here triggers an automatic **BAN**.\n"
                                    f"**bans triggered:** {new_count}"
                                ),
                                color=discord.Color.red(),
                            )
                            await stored_msg.edit(embed=updated_embed)
                        except (discord.HTTPException, discord.NotFound):
                            pass
                    mod_log_id = get_guild_setting(message.guild.id, MOD_LOG_CHANNEL_KEY)
                    if mod_log_id:
                        ch = message.guild.get_channel(mod_log_id)
                        if ch:
                            try:
                                await ch.send(
                                    f"🍯 Honeypot ban: {member} ({member.id}) posted in <#{honeypot_id}>."
                                )
                            except discord.HTTPException:
                                pass
            return

    # --- AUTO-MOD ---
    if message.guild:
        try:
            if await automod.handle_message(bot, message):
                return
        except Exception as e:
            print(f"Auto-Mod failed in {message.guild.id}: {e}")

    try:
        training_data.record_user_message(
            message.author.id, message.content,
            getattr(message.guild, "id", None), message.channel.id,
        )
    except Exception:
        pass

    # DM: batalkan proses listing marketplace
    if message.guild is None:
        if message.content.strip().lower() == "abort":
            embed = discord.Embed(
                title="Listing Cancelled",
                description="The marketplace listing process has been cancelled.",
                color=discord.Color.red()
            )
            await message.channel.send(embed=embed)
            return

    # Save every message in an open ticket thread for the closing transcript.
    if message.guild:
        try:
            record_ticket_message(message)
        except Exception as e:
            print(f"Ticket transcript message failed in {message.guild.id}: {e}")

    # --- RANK APPLICATIONS ---
    # Application thread messages are handled first, so they do not give XP.
    if message.guild:
        try:
            if await handle_rank_message(bot, message):
                return
        except Exception as e:
            print(f"Rank application message failed in {message.guild.id}: {e}")

    # --- XP SYSTEM ---
    # XP is computed and saved in one transaction (no await in the middle),
    # then the level-up announcement is sent after the commit.
    if message.guild:
        try:
            new_level, leveled_up = award_message_xp(message.author.id, message.guild.id)
            if leveled_up and new_level is not None:
                # Role reward untuk level ini dan semua level di bawahnya.
                try:
                    await grant_level_rewards(message.author, new_level)
                except Exception as e:
                    print(f"Level reward failed for {message.author.id}: {e}")
                text = f"**{message.author.display_name}**, you level up to **Level {new_level}**!"
                for achievement in check_achievements(message.author.id, message.guild.id):
                    text += "\n" + format_unlock(achievement)
                try:
                    await message.channel.send(
                        text,
                        delete_after=10,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except discord.HTTPException as e:
                    print(f"Failed to send the level-up message in {message.channel.id}: {e}")
        except Exception as e:
            # Kegagalan XP tidak boleh mematikan chat dan command di server ini.
            print(f"XP update failed for {message.author.id} in {message.guild.id}: {e}")
    # --- AKHIR SISTEM XP ---

    # --- TRIVIA ---
    # Jawaban dicatat dulu supaya tidak ikut diproses sebagai chat biasa.
    if message.guild:
        try:
            if record_trivia_answer(message):
                try:
                    for achievement in check_achievements(message.author.id, message.guild.id):
                        await message.channel.send(
                            format_unlock(achievement),
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                except discord.HTTPException as e:
                    print(f"Achievement notice failed for {message.author.id}: {e}")
                return
        except Exception as e:
            print(f"Trivia answer recording failed for {message.author.id}: {e}")

    # --- DAILY QUIZ / RANDOM FUN ---
    if message.guild:
        try:
            if await daily_fun.handle_fun_message(bot, message):
                return
        except Exception as e:
            print(f"Daily fun handling failed for {message.author.id}: {e}")

    if await handle_chat(bot, message):
        return

    await bot.process_commands(message)


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    try:
        await handle_feedback_reaction(bot, payload)
    except Exception as e:
        print(f"Feedback reaction failed: {e}")


@bot.event
async def on_member_join(member: discord.Member):
    try:
        if await antiraid.handle_member_join(bot, member):
            return
    except Exception as e:
        print(f"Anti-Raid failed for {member.id} in {member.guild.id}: {e}")
    try:
        await sync_student_ids(member.guild)
    except Exception as e:
        print(f"Student ID failed for {member.id} in {member.guild.id}: {e}")
    try:
        await school.on_join(member)
    except Exception as e:
        print(f"School join failed for {member.id} in {member.guild.id}: {e}")
    try:
        await send_welcome(member)
    except Exception as e:
        print(f"Welcome message failed for {member.id} in {member.guild.id}: {e}")


@bot.event
async def on_member_remove(member: discord.Member):
    try:
        await send_goodbye(member)
    except Exception as e:
        print(f"Goodbye message failed for {member.id} in {member.guild.id}: {e}")


# AUTOMATED MESSAGES
AUTO_MSG_MAX_LENGTH = 2000
AUTO_MSG_MAX_INTERVAL = 10080


def get_auto_msg_pool(channel_id: int):
    """Return (delay in minutes or None, [(message id, text), ...])."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        sched = cursor.execute(
            "SELECT delay_minutes FROM channel_schedules WHERE channel_id = ?", (channel_id,)
        ).fetchone()
        messages = cursor.execute(
            "SELECT id, message FROM auto_messages WHERE channel_id = ? ORDER BY id",
            (channel_id,)
        ).fetchall()
    return (sched[0] if sched else None), messages


def get_auto_msg_next_run(channel_id: int):
    """Return the next scheduled post time, or None."""
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT next_run FROM channel_schedules WHERE channel_id = ?", (channel_id,)
        ).fetchone()
    if not row or not row[0]:
        return None
    try:
        return datetime.fromisoformat(row[0])
    except ValueError:
        return None


def add_auto_msg(channel_id: int, message: str, delay_minutes=None):
    """Add one message to a pool. Keep the old interval when none is given."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        if delay_minutes:
            next_run = (datetime.now() + timedelta(minutes=delay_minutes)).isoformat()
            cursor.execute(
                "INSERT INTO channel_schedules (channel_id, delay_minutes, next_run) VALUES (?, ?, ?) "
                "ON CONFLICT(channel_id) DO UPDATE SET delay_minutes = excluded.delay_minutes",
                (channel_id, delay_minutes, next_run)
            )
        cursor.execute(
            "INSERT INTO auto_messages (channel_id, message) VALUES (?, ?)", (channel_id, message)
        )
        conn.commit()


def set_auto_msg_interval(channel_id: int, delay_minutes: int):
    next_run = (datetime.now() + timedelta(minutes=delay_minutes)).isoformat()
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO channel_schedules (channel_id, delay_minutes, next_run) VALUES (?, ?, ?) "
            "ON CONFLICT(channel_id) DO UPDATE SET delay_minutes = excluded.delay_minutes, "
            "next_run = excluded.next_run",
            (channel_id, delay_minutes, next_run)
        )
        conn.commit()


def remove_auto_msg(msg_id: int):
    """Delete one message. Return its channel, or None if the ID is unknown."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT channel_id FROM auto_messages WHERE id = ?", (msg_id,)
        ).fetchone()
        if row is None:
            return None
        channel_id = row[0]
        cursor.execute("DELETE FROM auto_messages WHERE id = ?", (msg_id,))
        remaining = cursor.execute(
            "SELECT COUNT(*) FROM auto_messages WHERE channel_id = ?", (channel_id,)
        ).fetchone()[0]
        if remaining == 0:
            cursor.execute("DELETE FROM channel_schedules WHERE channel_id = ?", (channel_id,))
        conn.commit()
    return channel_id


def update_auto_msg(msg_id: int, message: str):
    """Replace the text of one message. Return False when the ID is unknown."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE auto_messages SET message = ? WHERE id = ?", (message, msg_id)
        )
        changed = cursor.rowcount
        conn.commit()
    return changed > 0


def clear_auto_msg_pool(channel_id: int) -> int:
    """Delete every message in a channel's pool and its schedule. Return count deleted."""
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        count = cursor.execute(
            "SELECT COUNT(*) FROM auto_messages WHERE channel_id = ?", (channel_id,)
        ).fetchone()[0]
        cursor.execute("DELETE FROM auto_messages WHERE channel_id = ?", (channel_id,))
        cursor.execute("DELETE FROM channel_schedules WHERE channel_id = ?", (channel_id,))
        conn.commit()
    return count


class AutoMessageModal(discord.ui.Modal, title="Add an auto message"):
    def __init__(self, panel: "AutoMessagePanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.message_input = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            placeholder="One message for the pool. The bot posts one at random.",
            max_length=AUTO_MSG_MAX_LENGTH,
        )
        self.add_item(self.message_input)
        self.delay_input = discord.ui.TextInput(
            label="Interval in minutes (optional if set)",
            placeholder="For example 60. Minimum 1 minute.",
            required=panel.delay is None,
            max_length=5,
        )
        if panel.delay is not None:
            self.delay_input.default = str(panel.delay)
            self.delay_input.placeholder = "Leave empty to keep the current interval"
        self.add_item(self.delay_input)

    async def on_submit(self, interaction: discord.Interaction):
        content = self.message_input.value.strip()
        if not content:
            return await interaction.response.send_message(
                "The message cannot be empty.", ephemeral=True
            )

        delay_text = self.delay_input.value.strip()
        delay = None
        if delay_text:
            if not delay_text.isdigit() or not 1 <= int(delay_text) <= AUTO_MSG_MAX_INTERVAL:
                return await interaction.response.send_message(
                    f"The interval must be a whole number from 1 to {AUTO_MSG_MAX_INTERVAL} minutes.",
                    ephemeral=True
                )
            delay = int(delay_text)
        elif self.panel.delay is None:
            return await interaction.response.send_message(
                "This channel has no interval yet. Fill in the interval to start the pool.",
                ephemeral=True
            )

        add_auto_msg(self.panel.channel_id, content, delay)
        await audit.log_interaction(
            interaction, "Auto message added",
            [("Channel", f"<#{self.panel.channel_id}>"),
             ("Interval", f"{delay} minute(s)" if delay else "kept current"),
             ("Message", content[:500])],
        )
        self.panel.reload()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class AutoMessageIntervalModal(discord.ui.Modal, title="Change the interval"):
    def __init__(self, panel: "AutoMessagePanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.delay_input = discord.ui.TextInput(
            label="Interval in minutes",
            placeholder="For example 60. Minimum 1 minute.",
            default=str(panel.delay) if panel.delay else None,
            max_length=5,
        )
        self.add_item(self.delay_input)

    async def on_submit(self, interaction: discord.Interaction):
        text = self.delay_input.value.strip()
        if not text.isdigit() or not 1 <= int(text) <= AUTO_MSG_MAX_INTERVAL:
            return await interaction.response.send_message(
                f"The interval must be a whole number from 1 to {AUTO_MSG_MAX_INTERVAL} minutes.",
                ephemeral=True
            )
        previous = self.panel.delay
        set_auto_msg_interval(self.panel.channel_id, int(text))
        await audit.log_interaction(
            interaction, "Auto message interval changed",
            [("Channel", f"<#{self.panel.channel_id}>"),
             ("Interval", f"`{previous}` → `{int(text)}` minute(s)")],
        )
        self.panel.reload()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class AutoMessageEditModal(discord.ui.Modal, title="Edit an auto message"):
    def __init__(self, panel: "AutoMessagePanelView", msg_id: int, text: str):
        super().__init__(timeout=600)
        self.panel = panel
        self.msg_id = msg_id
        self.message_input = discord.ui.TextInput(
            label="Message",
            style=discord.TextStyle.paragraph,
            default=text,
            max_length=AUTO_MSG_MAX_LENGTH,
        )
        self.add_item(self.message_input)

    async def on_submit(self, interaction: discord.Interaction):
        content = self.message_input.value.strip()
        if not content:
            return await interaction.response.send_message(
                "The message cannot be empty.", ephemeral=True
            )
        if not update_auto_msg(self.msg_id, content):
            return await interaction.response.send_message(
                f"Auto-message `#{self.msg_id}` was not found.", ephemeral=True
            )
        await audit.log_interaction(
            interaction, "Auto message edited",
            [("Channel", f"<#{self.panel.channel_id}>"),
             ("Message ID", f"#{self.msg_id}"), ("Message", content[:500])],
        )
        self.panel.reload()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class AutoMessagePanelView(OwnerPanelView):
    """Panel to manage one channel's auto-message pool. Only the caller can use it."""

    panel_title = "🔁 Auto messages"

    def __init__(self, author_id: int, channel_id: int):
        super().__init__(author_id, close_row=2)
        self.channel_id = channel_id
        self.delay = None
        self.messages = []
        self.next_run = None
        self.delete_select = None
        self.edit_select = None

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Channel of the auto-message pool",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            default_values=[discord.Object(id=channel_id)],
            row=0,
        )
        self.channel_select.callback = self.pick_channel
        self.add_item(self.channel_select)
        self.reload()

    def reload(self):
        self.delay, self.messages = get_auto_msg_pool(self.channel_id)
        self.next_run = get_auto_msg_next_run(self.channel_id)
        self.build_selects()

    def message_options(self):
        options = []
        for msg_id, text in self.messages[:25]:
            label = text.replace("\n", " ")[:80]
            options.append(discord.SelectOption(label=f"#{msg_id} {label}"[:100], value=str(msg_id)))
        return options

    def build_selects(self):
        for attr in ("delete_select", "edit_select"):
            select = getattr(self, attr)
            if select is not None:
                self.remove_item(select)
                setattr(self, attr, None)
        if not self.messages:
            return

        self.delete_select = discord.ui.Select(
            placeholder="Delete a message from the pool", options=self.message_options(), row=1
        )
        self.delete_select.callback = self.delete_message
        self.add_item(self.delete_select)

        self.edit_select = discord.ui.Select(
            placeholder="Edit a message in the pool", options=self.message_options(), row=3
        )
        self.edit_select.callback = self.edit_message
        self.add_item(self.edit_select)

    def panel_embed(self) -> discord.Embed:
        if self.delay:
            interval = f"every **{self.delay} minutes**"
        else:
            interval = "*not set yet*"
        if self.messages:
            lines = [
                f"`#{msg_id}` {text.replace(chr(10), ' ')[:120]}"
                for msg_id, text in self.messages
            ]
            pool = "\n".join(lines)
            if len(pool) > 1024:
                pool = pool[:1020] + "..."
        else:
            pool = "*No messages yet.*"

        if self.next_run:
            next_post = f"<t:{int(self.next_run.timestamp())}:R>"
        else:
            next_post = "waiting for the first interval"

        embed = discord.Embed(
            title=self.panel_title,
            description=(
                f"**Channel:** <#{self.channel_id}>\n"
                f"**Interval:** {interval}\n"
                f"**Next post:** {next_post}\n"
                f"**Messages in the pool:** {len(self.messages)}\n\n"
                "Every interval the bot posts one random message from the pool. "
                "Pick a message below to edit or delete it."
            ),
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Pool", value=pool, inline=False)
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    async def pick_channel(self, interaction: discord.Interaction):
        self.channel_id = int(self.channel_select.values[0].id)
        self.reload()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def delete_message(self, interaction: discord.Interaction):
        msg_id = int(self.delete_select.values[0])
        if remove_auto_msg(msg_id) is None:
            return await interaction.response.send_message(
                f"Auto-message `#{msg_id}` was not found.", ephemeral=True
            )
        await audit.log_interaction(
            interaction, "Auto message deleted",
            [("Channel", f"<#{self.channel_id}>"), ("Message ID", f"#{msg_id}")],
        )
        self.reload()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def edit_message(self, interaction: discord.Interaction):
        msg_id = int(self.edit_select.values[0])
        text = next((text for mid, text in self.messages if mid == msg_id), None)
        if text is None:
            return await interaction.response.send_message(
                f"Auto-message `#{msg_id}` was not found.", ephemeral=True
            )
        await interaction.response.send_modal(AutoMessageEditModal(self, msg_id, text))

    @discord.ui.button(label="Add Message", style=discord.ButtonStyle.primary, row=2)
    async def add_message(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AutoMessageModal(self))

    @discord.ui.button(label="Change Interval", style=discord.ButtonStyle.secondary, row=2)
    async def change_interval(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AutoMessageIntervalModal(self))

    @discord.ui.button(label="Clear Pool", style=discord.ButtonStyle.danger, row=3)
    async def clear_pool(self, interaction: discord.Interaction, button: discord.ui.Button):
        removed = clear_auto_msg_pool(self.channel_id)
        if removed == 0:
            return await interaction.response.send_message(
                "The pool is already empty.", ephemeral=True
            )
        await audit.log_interaction(
            interaction, "Auto message pool cleared",
            [("Channel", f"<#{self.channel_id}>",), ("Removed", str(removed))],
        )
        self.reload()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)


@bot.tree.command(name="add_auto_msg", description="Open the panel for a channel's auto-message pool")
@staff_only()
async def add_auto_msg_panel(interaction: discord.Interaction):
    view = AutoMessagePanelView(interaction.user.id, interaction.channel.id)
    await interaction.response.send_message(embed=view.panel_embed(), view=view, ephemeral=True)


@bot.tree.command(name="set_auto_interval", description="Change recurring interval delay for a channel")
@staff_only()
@discord.app_commands.describe(channel="Target channel", delay_minutes="Interval delay in minutes")
async def set_auto_interval(interaction: discord.Interaction, channel: discord.TextChannel, delay_minutes: int):
    if delay_minutes < 1:
        return await interaction.response.send_message("Minimum interval is 1 minute.")

    next_run = (datetime.now() + timedelta(minutes=delay_minutes)).isoformat()
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO channel_schedules (channel_id, delay_minutes, next_run) VALUES (?, ?, ?) "
            "ON CONFLICT(channel_id) DO UPDATE SET delay_minutes = excluded.delay_minutes, next_run = excluded.next_run",
            (channel.id, delay_minutes, next_run)
        )
        conn.commit()

    await audit.log_interaction(
        interaction, "Auto message interval changed",
        [("Channel", channel.mention), ("Interval", f"`{delay_minutes}` minute(s)")],
    )
    await interaction.response.send_message(
        f"Auto-message interval for {channel.mention} has been changed to every {delay_minutes} minutes."
    )


@bot.tree.command(name="list_auto_msgs", description="View active recurring automated message pools")
@staff_only()
async def list_auto_msgs(interaction: discord.Interaction):
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        schedules = cursor.execute("SELECT channel_id, delay_minutes FROM channel_schedules").fetchall()

        if not schedules:
            return await interaction.response.send_message("There are no active auto-message schedules.")

        embed = discord.Embed(title="Active Automated Messages (Random Pool)", color=discord.Color.blue())
        for ch_id, delay in schedules:
            msgs = cursor.execute("SELECT id, message FROM auto_messages WHERE channel_id = ?", (ch_id,)).fetchall()
            if msgs:
                msg_list = "\n".join([f"- `[ID #{m_id}]` {msg}" for m_id, msg in msgs])
                embed.add_field(
                    name=f"Channel: <#{ch_id}> | Interval: every {delay} min",
                    value=msg_list if len(msg_list) <= 1024 else msg_list[:1020] + "...",
                    inline=False
                )

    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="delete_auto_msg", description="Delete an automated message from pool by ID")
@staff_only()
async def delete_auto_msg(interaction: discord.Interaction, msg_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        row = cursor.execute("SELECT channel_id FROM auto_messages WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            return await interaction.response.send_message(f"Auto-message ID `#{msg_id}` was not found.")

        ch_id = row[0]
        cursor.execute("DELETE FROM auto_messages WHERE id = ?", (msg_id,))

        remaining = cursor.execute("SELECT COUNT(*) FROM auto_messages WHERE channel_id = ?", (ch_id,)).fetchone()[0]
        if remaining == 0:
            cursor.execute("DELETE FROM channel_schedules WHERE channel_id = ?", (ch_id,))

        conn.commit()

    await audit.log_interaction(
        interaction, "Auto message deleted",
        [("Channel", f"<#{ch_id}>"), ("Message ID", f"#{msg_id}")],
    )
    await interaction.response.send_message(f"Deleted auto-message ID `#{msg_id}`.")


# ANNOUNCEMENTS
SAY_TYPE_PLAIN = "plain"
SAY_TYPE_EMBED = "embed"
MAX_SAY_LENGTH = 2500
DEFAULT_EMBED_COLOR = 0x5865F2
EMBED_COLOR_NAMES = {
    "blurple": 0x5865F2,
    "blue": 0x3498DB,
    "green": 0x57F287,
    "red": 0xED4245,
    "yellow": 0xFEE75C,
    "orange": 0xE67E22,
    "purple": 0x9B59B6,
    "pink": 0xEB459E,
    "white": 0xFFFFFF,
    "black": 0x010101,
}


def parse_embed_color(text: str):
    """Turn a hex code or color name into an int. Return None if it is not valid."""
    value = text.strip().lower()
    if value.startswith("#"):
        value = value[1:]
    if not value:
        return None
    if value in EMBED_COLOR_NAMES:
        return EMBED_COLOR_NAMES[value]
    if len(value) == 3:
        value = "".join(char * 2 for char in value)
    if len(value) != 6:
        return None
    try:
        return int(value, 16)
    except ValueError:
        return None


class SayContentModal(discord.ui.Modal, title="Write your message"):
    def __init__(self, panel: "SayPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        # Input dibuat di __init__ saja. Kalau ditaruh sebagai atribut kelas,
        # discord.py menambahkannya otomatis dan add_item kedua kali error.
        self.message_input = discord.ui.TextInput(
            label=f"Message (max {MAX_SAY_LENGTH} characters)",
            style=discord.TextStyle.paragraph,
            placeholder="Type the message to send as the bot...",
            default=panel.message or None,
            max_length=MAX_SAY_LENGTH,
        )
        self.add_item(self.message_input)

        self.image_input = discord.ui.TextInput(
            label="Image URL (optional)",
            placeholder="https://... (leave empty if not using an image)",
            default=panel.image_url or None,
            required=False,
            max_length=1000,
        )
        self.add_item(self.image_input)

        # Title dan color hanya muncul untuk type embed, dan keduanya opsional.
        self.title_input = None
        self.color_input = None
        if panel.message_type == SAY_TYPE_EMBED:
            self.title_input = discord.ui.TextInput(
                label="Embed title (optional)",
                placeholder="Leave empty for a title-less embed",
                default=panel.embed_title or None,
                required=False,
                max_length=256,
            )
            self.color_input = discord.ui.TextInput(
                label="Embed color (optional)",
                placeholder="#5865F2, 57F287 or a name such as blue",
                default=panel.embed_color or None,
                required=False,
                max_length=32,
            )
            self.add_item(self.title_input)
            self.add_item(self.color_input)

    async def on_submit(self, interaction: discord.Interaction):
        content = self.message_input.value.strip()
        if not content:
            return await interaction.response.send_message(
                "The message cannot be empty.", ephemeral=True
            )

        if self.panel.message_type == SAY_TYPE_EMBED:
            self.panel.embed_title = self.title_input.value.strip()
            color_text = self.color_input.value.strip()
            if color_text and parse_embed_color(color_text) is None:
                return await interaction.response.send_message(
                    "That color is not valid. Use a hex code like `#5865F2` or a name such as `blue`.",
                    ephemeral=True,
                )
            self.panel.embed_color = color_text

        self.panel.image_url = self.image_input.value.strip()
        self.panel.message = content
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


def _split_say_text(text: str, limit: int = 2000) -> list[str]:
    """Split long text into chunks that each fit in one Discord message."""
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


class SayPanelView(discord.ui.View):
    def __init__(self, author_id: int, default_channel_id: int, image=None):
        super().__init__(timeout=600)
        self.author_id = author_id
        self.channel_ids = [default_channel_id]
        self.message = ""
        self.message_type = SAY_TYPE_PLAIN
        self.embed_title = ""
        self.embed_color = ""
        self.image = image
        self.image_url = ""

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Channels to send the message to",
            channel_types=[
                discord.ChannelType.text,
                discord.ChannelType.news,
                discord.ChannelType.public_thread,
                discord.ChannelType.private_thread,
                discord.ChannelType.news_thread,
            ],
            default_values=[discord.Object(id=default_channel_id)],
            max_values=25,
            row=0,
        )
        self.channel_select.callback = self.pick_channel

        self.type_select = discord.ui.Select(
            placeholder="Message type",
            options=[
                discord.SelectOption(label="Plain message", value=SAY_TYPE_PLAIN,
                                     description="Send it as a normal text message", default=True),
                discord.SelectOption(label="Embed", value=SAY_TYPE_EMBED,
                                     description="Send it as a blue embed card"),
            ],
            row=1,
        )
        self.type_select.callback = self.pick_type

        self.add_item(self.channel_select)
        self.add_item(self.type_select)

    def resolve_color(self) -> int:
        if self.embed_color:
            parsed = parse_embed_color(self.embed_color)
            if parsed is not None:
                return parsed
        return DEFAULT_EMBED_COLOR

    def panel_embed(self) -> discord.Embed:
        preview = self.message if len(self.message) <= 900 else self.message[:900] + "..."
        lines = [
            f"**Channels:** {', '.join(f'<#{cid}>' for cid in self.channel_ids)}",
            f"**Type:** {'Plain message' if self.message_type == SAY_TYPE_PLAIN else 'Embed'}",
        ]
        if self.message_type == SAY_TYPE_EMBED:
            lines.append(f"**Title:** {self.embed_title or '*none*'}")
            lines.append(f"**Color:** `#{self.resolve_color():06X}`")
        image_text = self.image.filename if self.image is not None else self.image_url
        lines.append(f"**Image:** {image_text or '*none*'}")
        lines.append(f"**Message:** {preview if preview else '*not written yet*'}")
        lines.append("")
        lines.append(
            "Pick the channel and type below, then press **Write Message** "
            "and **Send Message**."
        )
        embed = discord.Embed(
            title="📨 Send a message",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This panel belongs to another moderator.", ephemeral=True
        )
        return False

    async def pick_channel(self, interaction: discord.Interaction):
        picked = [int(v.id) for v in self.channel_select.values]
        if picked:
            self.channel_ids = picked
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def pick_type(self, interaction: discord.Interaction):
        self.message_type = self.type_select.values[0]
        for option in self.type_select.options:
            option.default = option.value == self.message_type
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Write Message", style=discord.ButtonStyle.secondary, row=2)
    async def write(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SayContentModal(self))

    @discord.ui.button(label="Send Message", style=discord.ButtonStyle.primary, row=2)
    async def send(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.message:
            return await interaction.response.send_message(
                "Write the message first with **Write Message**.", ephemeral=True
            )

    @discord.ui.button(label="Clear", style=discord.ButtonStyle.secondary, row=2)
    async def clear(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.message = ""
        self.embed_title = ""
        self.embed_color = ""
        self.image = None
        self.image_url = ""
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

        await interaction.response.defer()

        image_raw = None
        image_name = None
        image_failed = False
        if self.image is not None:
            try:
                data = await self.image.read()
            except Exception:
                data = None
            if data and len(data) <= MAX_IMAGE_BYTES:
                image_name = make_image_filename(data, self.image.filename)
                image_raw = data if image_name else None
            image_failed = image_raw is None
        elif self.image_url:
            got = await fetch_image(self.image_url)
            if got:
                image_raw, image_name = got
            image_failed = image_raw is None
        if image_failed:
            done = discord.Embed(
                title="Message not sent",
                description="The image could not be loaded. Use a PNG, JPEG, GIF or WebP image.",
                color=discord.Color.red(),
            )
            return await interaction.edit_original_response(embed=done, view=None)

        sent = []
        failed = []
        for cid in self.channel_ids:
            channel = interaction.guild.get_channel_or_thread(cid)
            if channel is None:
                try:
                    channel = await interaction.guild.fetch_channel(cid)
                except Exception:
                    channel = None
            if channel is None:
                failed.append(f"<#{cid}> (channel no longer exists)")
                continue
            files = []
            if image_raw:
                files.append(discord.File(io.BytesIO(image_raw), filename=image_name))
            try:
                if self.message_type == SAY_TYPE_PLAIN:
                    for i, part in enumerate(_split_say_text(self.message)):
                        if i == 0 and files:
                            await channel.send(part, files=files)
                        else:
                            await channel.send(part)
                else:
                    embed = discord.Embed(
                        title=self.embed_title or None,
                        description=self.message,
                        color=self.resolve_color(),
                    )
                    if files:
                        embed.set_image(url=f"attachment://{image_name}")
                    await channel.send(embed=embed, files=files)
                sent.append(channel.mention)
            except discord.Forbidden:
                failed.append(f"{channel.mention} (no permission)")
            except discord.HTTPException as e:
                failed.append(f"{channel.mention} (`{e}`)")

        kind = "plain message" if self.message_type == SAY_TYPE_PLAIN else "embed"
        parts = []
        if sent:
            parts.append(f"Sent the {kind} to {', '.join(sent)} by {interaction.user.mention}.")
        if failed:
            parts.append("Failed in: " + "; ".join(failed))
        done = discord.Embed(
            title="Message sent" if sent and not failed else ("Message not sent" if failed and not sent else "Message partly sent"),
            description="\n".join(parts),
            color=discord.Color.green() if sent and not failed else (discord.Color.red() if failed and not sent else discord.Color.orange()),
        )
        await audit.log_interaction(
            interaction, "Message sent as the bot",
            [("Type", kind),
             ("Sent to", ", ".join(sent) if sent else "none"),
             ("Failed", "; ".join(failed) if failed else "none"),
             ("Message", self.message[:500])],
        )
        await interaction.edit_original_response(embed=done, view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.danger, row=2)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        done = discord.Embed(title="Message cancelled", color=discord.Color.red())
        await interaction.response.edit_message(embed=done, view=None)


@bot.tree.command(name="say", description="Open a panel to send a custom message to one or more channels")
@staff_only()
@app_commands.describe(image="Image to attach to the message (optional)")
async def say_custom(interaction: discord.Interaction, image: discord.Attachment = None):
    view = SayPanelView(interaction.user.id, interaction.channel.id, image=image)
    await interaction.response.send_message(embed=view.panel_embed(), view=view)


@bot.tree.command(name="send_image", description="Send an image file as an embed or a plain message, with optional text")
@staff_only()
@app_commands.describe(
    image="Image file to send (PNG, JPEG, GIF or WebP, max 8 MB)",
    channel="Channel or thread to send to (leave empty for this channel)",
    embed="Send the image inside an embed card (turn off to send it as a plain file)",
    caption="Optional text sent with the image",
)
async def send_image_command(
    interaction: discord.Interaction,
    image: discord.Attachment,
    channel: discord.TextChannel | discord.Thread = None,
    embed: bool = True,
    caption: str = None,
):
    target = channel or interaction.channel
    if not isinstance(target, (discord.TextChannel, discord.Thread)):
        return await interaction.response.send_message(
            "I can only send images to text channels and threads.", ephemeral=True
        )
    if image.size > MAX_IMAGE_BYTES:
        return await interaction.response.send_message(
            "That image is too large. The limit is 8 MB.", ephemeral=True
        )
    if caption and len(caption) > 2000:
        return await interaction.response.send_message(
            "The caption is too long. The limit is 2000 characters.", ephemeral=True
        )

    bot_member = getattr(target.guild, "me", None) if hasattr(target, "guild") else None
    if bot_member is not None and not target.permissions_for(bot_member).send_messages:
        return await interaction.response.send_message(
            f"I do not have permission to send messages in {target.mention}.", ephemeral=True
        )

    await interaction.response.defer(ephemeral=True)
    try:
        data = await image.read()
    except Exception:
        data = None
    name = make_image_filename(data, image.filename) if data else None
    if not name:
        return await interaction.followup.send(
            "The image could not be loaded. Use a PNG, JPEG, GIF or WebP image up to 8 MB.",
            ephemeral=True,
        )

    file = discord.File(io.BytesIO(data), filename=name)
    text = (caption or "").strip() or None
    try:
        if embed:
            card = discord.Embed(color=DEFAULT_EMBED_COLOR)
            if text:
                card.description = text
            card.set_image(url=f"attachment://{name}")
            await target.send(embed=card, file=file)
        else:
            await target.send(content=text, file=file)
    except discord.Forbidden:
        return await interaction.followup.send(
            f"I do not have permission to send messages in {target.mention}.", ephemeral=True
        )
    except discord.HTTPException as e:
        return await interaction.followup.send(
            f"The image could not be sent (`{e}`).", ephemeral=True
        )

    await audit.log_interaction(
        interaction, "Image sent as the bot",
        [("Channel", target.mention),
         ("Type", "embed" if embed else "plain message"),
         ("Caption", text[:200] if text else "none"),
         ("File", name)],
    )
    await interaction.followup.send(f"Sent the image to {target.mention}.", ephemeral=True)


@bot.tree.command(name="bot_actions_access", description="Allow or remove a member who can ask the bot to do tasks")
@staff_only()
@app_commands.describe(
    member="Member to allow or remove (leave empty to see the list)",
    remove="Remove the member's access instead of adding it",
)
async def bot_actions_access(
    interaction: discord.Interaction,
    member: discord.Member = None,
    remove: bool = False,
):
    guild_id = interaction.guild.id
    if member is None:
        ids = get_allowed_users(guild_id)
        if not ids:
            return await interaction.response.send_message(
                "No extra members are allowed yet. Members with Manage Messages can always use these tasks.",
                ephemeral=True,
            )
        lines = [f"- <@{uid}>" for uid in ids]
        return await interaction.response.send_message(
            "Allowed members:\n" + "\n".join(lines), ephemeral=True
        )
    if member.bot:
        return await interaction.response.send_message(
            "Bots cannot use these tasks.", ephemeral=True
        )
    if remove:
        changed = revoke_user(guild_id, member.id)
        msg = (
            f"Removed {member.mention} from the allowed list."
            if changed else f"{member.mention} was not on the allowed list."
        )
    else:
        changed = allow_user(guild_id, member.id)
        msg = (
            f"{member.mention} can now ask the bot to do tasks."
            if changed else f"{member.mention} is already allowed."
        )
    await audit.log_interaction(
        interaction, "Bot actions access changed",
        [("Member", f"{member.mention} (`{member.id}`)"),
         ("Action", "Removed" if remove else "Allowed"),
         ("Result", "Changed" if changed else "No change")],
    )
    await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="event_reference", description="View, set or clear the reference format for event announcements")
@staff_only()
@app_commands.describe(text="Reference text to save (leave empty to view; type 'clear' to clear)")
async def event_reference_command(interaction: discord.Interaction, text: str = None):
    guild_id = interaction.guild.id
    if text is None or not text.strip():
        ref = get_event_reference(guild_id)
        if not ref:
            return await interaction.response.send_message(
                "No reference format is set yet. Use `/send event-format <text>` to save one.",
                ephemeral=True,
            )
        preview = ref if len(ref) <= 1900 else ref[:1900] + "..."
        return await interaction.response.send_message(
            f"Current reference format:\n\n{preview}", ephemeral=True
        )
    if text.strip().lower() == "clear":
        clear_event_reference(guild_id)
        await audit.log_interaction(
            interaction, "Event reference cleared",
            [("Guild", str(guild_id))],
        )
        return await interaction.response.send_message(
            "Event reference format cleared.", ephemeral=True
        )
    set_event_reference(guild_id, text.strip())
    await audit.log_interaction(
        interaction, "Event reference set",
        [("Guild", str(guild_id)), ("Length", str(len(text.strip())))],
    )
    await interaction.response.send_message(
        "Saved the event reference format. The bot will follow it when hosting events.",
        ephemeral=True,
    )


@bot.tree.command(name="devlog", description="Send a formatted update / devlog announcement")
@staff_only()
async def devlog_command(interaction: discord.Interaction, version: str, title: str, changes: str, channel: discord.TextChannel):
    if not version.strip() or not title.strip() or not changes.strip():
        return await interaction.response.send_message(
            "Version, title and changes are all required.", ephemeral=True
        )

    bot_member = getattr(channel.guild, "me", None) if hasattr(channel, "guild") else None
    if bot_member is not None and not channel.permissions_for(bot_member).send_messages:
        return await interaction.response.send_message(
            f"I do not have permission to send messages in {channel.mention}.", ephemeral=True
        )

    # Defer first, so posting the embed never hits the 3 second interaction limit.
    await interaction.response.defer(ephemeral=True)
    embed = discord.Embed(title=f"Devlog [{version}]: {title}", description=changes, color=discord.Color.blue(), timestamp=discord.utils.utcnow())
    embed.set_footer(text=f"Posted by {interaction.user.display_name}")
    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        return await interaction.followup.send(
            f"I do not have permission to send messages in {channel.mention}.", ephemeral=True
        )
    except discord.HTTPException as e:
        return await interaction.followup.send(
            f"The devlog could not be posted (`{e}`).", ephemeral=True
        )
    await audit.log_interaction(
        interaction, "Devlog posted",
        [("Version", version), ("Title", title), ("Channel", channel.mention)],
    )
    await interaction.followup.send(f"Devlog posted to {channel.mention}.", ephemeral=True)


# FUN & UTILITY
# Die faces, so a six sided roll shows the real die next to the dice emoji.
DICE_FACES = ("\u2680", "\u2681", "\u2682", "\u2683", "\u2684", "\u2685")


@bot.tree.command(name="roll", description="Roll a random number or dice")
async def roll_command(interaction: discord.Interaction, max_value: int = 100):
    if max_value < 1:
        return await interaction.response.send_message("Max value must be >= 1.", ephemeral=True)
    result = random.randint(1, max_value)
    face = f" {DICE_FACES[result - 1]}" if max_value == 6 else ""
    await interaction.response.send_message(
        f"\U0001F3B2 **{interaction.user.display_name}** rolled **{result}** (1-{max_value}){face}"
    )


@bot.tree.command(name="coinflip", description="Flip a virtual coin")
async def coinflip_command(interaction: discord.Interaction):
    await interaction.response.send_message(f"{interaction.user.display_name} flipped: {random.choice(['Heads', 'Tails'])}")


@bot.tree.command(name="memory", description="View what the bot remembers about you")
async def memory_command(interaction: discord.Interaction):
    notes = _get_user_memories(interaction.user.id, 15)
    if not notes:
        await interaction.response.send_message("I don't have any saved notes about you yet.", ephemeral=True)
        return
    text = "\n".join(f"- {n}" for n in notes)
    if len(text) > 1900:
        text = text[:1900] + "…"
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="clear_memory", description="Clear what the bot remembers about you")
async def clear_memory_command(interaction: discord.Interaction):
    _clear_user_memories(interaction.user.id)
    await interaction.response.send_message("Your saved memory has been cleared.", ephemeral=True)


@bot.tree.command(name="rate", description="Rate anything on a scale of 0% to 100%")
async def rate_command(interaction: discord.Interaction, thing: str):
    await interaction.response.send_message(f"I rate {thing} a {random.randint(0, 100)}%")


@bot.tree.command(name="help", description="See every feature, command and panel")
async def help_command(interaction: discord.Interaction):
    await send_help(interaction)


@bot.tree.command(name="serverinfo", description="Learn about this server")
@app_commands.guild_only()
async def serverinfo_command(interaction: discord.Interaction):
    await interaction.response.send_message(build_server_text(interaction.guild))



@bot.tree.command(name="rank", description="Show the RoSchool student card of you or another member")
@app_commands.guild_only()
@discord.app_commands.describe(user="Select user (optional)")
async def rank_command(interaction: discord.Interaction, user: discord.Member = None):
    target_user = user or interaction.user
    if target_user.bot:
        return await interaction.response.send_message("Bots do not have a student card.", ephemeral=True)
    await interaction.response.defer() # Loading state karena generate gambar butuh waktu

    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT xp, level FROM levels WHERE user_id = ? AND guild_id = ?",
            (target_user.id, interaction.guild.id)).fetchone()
    current_xp, current_level = row if row else (0, 0)

    # Kolom Rank = role reward level tertinggi yang sedang dimiliki member.
    rank_name = "Newbie"
    for _, role_id in reversed(get_level_rewards(interaction.guild.id)):
        role = target_user.get_role(role_id)
        if role:
            rank_name = role.name
            break

    student_id = await get_student_id(target_user)
    if student_id is None:
        return await interaction.followup.send(
            f"{target_user.display_name} belum terdaftar. Daftar dulu di channel pendaftaran.",
            allowed_mentions=discord.AllowedMentions.none())
    image_buffer = await generate_rank_card(
        target_user, student_id, rank_name,
        current_level, current_xp, get_xp_for_level(current_level))

    # Kirim ke Discord sebagai pesan biasa (tanpa embed)
    file = discord.File(fp=image_buffer, filename="rank.png")
    await interaction.followup.send(file=file)


@bot.tree.command(name="achievements", description="See achievements and badge progress")
@app_commands.guild_only()
@app_commands.describe(member="Member to look at (default: you)")
async def achievements_command(interaction: discord.Interaction, member: discord.Member = None):
    await send_achievements(interaction, member)


@bot.tree.command(name="badge", description="Choose which badge shows on your rank card")
@app_commands.guild_only()
async def badge_command(interaction: discord.Interaction):
    await send_badge_panel(interaction)


@bot.tree.command(name="xp", description="Give XP to a member (moderator only)")
@staff_only()
@discord.app_commands.describe(user="Member who receives the XP", amount="Amount of XP to give")
async def xp_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    if user.bot:
        return await interaction.response.send_message(
            "Bots cannot receive XP.", ephemeral=True
        )
    if amount < 1:
        return await interaction.response.send_message(
            "Amount must be at least 1 XP.", ephemeral=True
        )

    with sqlite3.connect(DB_NAME) as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT xp, level FROM levels WHERE user_id = ? AND guild_id = ?",
            (user.id, interaction.guild.id)
        ).fetchone()

        old_xp, old_level = row if row else (0, 0)
        new_xp, new_level = apply_xp_gain(old_xp, old_level, amount)

        cursor.execute(
            "INSERT INTO levels (user_id, guild_id, xp, level) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id, guild_id) DO UPDATE SET xp = excluded.xp, level = excluded.level",
            (user.id, interaction.guild.id, new_xp, new_level)
        )
        conn.commit()

    await audit.log_interaction(
        interaction, "XP granted",
        [("Member", f"{user.mention} (`{user.id}`)"),
         ("Amount", f"+{amount:,} XP"),
         ("Level", f"`{old_level}` → `{new_level}`"),
         ("XP", f"`{old_xp}` → `{new_xp}`")],
    )
    await interaction.response.send_message(
        f"Gave **{amount:,} XP** to {user.mention}.\n"
        f"Now **Level {new_level}** with {new_xp:,} / {get_xp_for_level(new_level):,} XP.",
        ephemeral=True,
    )

    try:
        await grant_level_rewards(user, new_level)
    except Exception as e:
        print(f"Level reward failed for {user.id}: {e}")
        return

    for achievement in check_achievements(user.id, interaction.guild.id):
        await interaction.followup.send(format_unlock(achievement, user.mention), ephemeral=True)


async def send_mod_log(interaction: discord.Interaction, embed: discord.Embed):
    """Copy an audit embed to the server's mod-log channel, when one is set."""
    return await audit.send_mod_log(interaction.client, interaction.guild, embed)


async def log_setting_change(interaction: discord.Interaction, title: str, changes):
    """Log a setting change to the mod-log channel, when one is set."""
    return await audit.log_interaction(interaction, title, changes)


@bot.tree.command(name="bobux", description="Give Bobux to a member (moderator only)")
@staff_only()
@discord.app_commands.describe(user="Member who receives the Bobux", amount="Amount of Bobux to give")
async def bobux_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    if amount < 1:
        return await interaction.response.send_message(
            "Amount must be at least 1 Bobux.", ephemeral=True
        )
    if user.bot:
        return await interaction.response.send_message(
            "Bots cannot hold Bobux.", ephemeral=True
        )
    if user.id == interaction.user.id:
        return await interaction.response.send_message(
            "You cannot grant Bobux to yourself. Ask another moderator.", ephemeral=True
        )

    cap = get_guild_setting(interaction.guild.id, BOBUX_CAP_KEY, BOBUX_CAP_DEFAULT)
    is_owner = interaction.user.id == interaction.guild.owner_id
    if amount > cap and not is_owner:
        return await interaction.response.send_message(
            f"Maximum grant per call is **{format_coins(cap)}**. "
            "Only the server owner can exceed it.",
            ephemeral=True,
        )

    before, new_balance = add_balance(
        interaction.guild.id, user.id, amount, "mod_grant", interaction.user.id
    )
    await interaction.response.send_message(
        f"Gave **{format_coins(amount)}** to {user.mention}.\n"
        f"Now **{format_coins(new_balance)}** (was {format_coins(before)}).",
        ephemeral=True,
    )

    for achievement in check_achievements(user.id, interaction.guild.id):
        await interaction.followup.send(format_unlock(achievement, user.mention), ephemeral=True)

    audit = discord.Embed(
        title="Bobux Grant",
        color=discord.Color.orange(),
        timestamp=discord.utils.utcnow()
    )
    audit.add_field(name="Moderator", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=False)
    audit.add_field(name="Member", value=f"{user.mention} (`{user.id}`)", inline=False)
    audit.add_field(name="Amount", value=format_coins(amount), inline=True)
    audit.add_field(name="Balance", value=f"{format_coins(before)} → {format_coins(new_balance)}", inline=True)
    await send_mod_log(interaction, audit)


# ECONOMY
@bot.tree.command(name="balance", description="Show a member's coin balance")
@app_commands.guild_only()
@discord.app_commands.describe(user="Member to check (optional)")
async def balance_command(interaction: discord.Interaction, user: discord.Member = None):
    await send_balance(interaction, user or interaction.user)


@bot.tree.command(name="daily", description="Claim your daily coin reward")
@app_commands.guild_only()
async def daily_command(interaction: discord.Interaction):
    await send_daily(interaction)


@bot.tree.command(name="work", description="Work a shift to earn coins")
@app_commands.guild_only()
async def work_command(interaction: discord.Interaction):
    await send_work(interaction)


@bot.tree.command(name="pay", description="Send coins to another member")
@app_commands.guild_only()
@discord.app_commands.describe(user="Member who receives the coins", amount="Amount of coins to send")
async def pay_command(interaction: discord.Interaction, user: discord.Member, amount: int):
    await send_pay(interaction, user, amount)


@bot.tree.command(name="leaderboard", description="Show the richest members in this server")
@app_commands.guild_only()
async def leaderboard_command(interaction: discord.Interaction):
    await send_leaderboard(interaction)


@bot.tree.command(name="shop", description="Browse the server shop")
@app_commands.guild_only()
async def shop_command(interaction: discord.Interaction):
    if not await enforce_command_channel(interaction, "shop"):
        return
    await send_shop(interaction)


@bot.tree.command(name="buy", description="Buy an item from the shop")
@app_commands.guild_only()
@discord.app_commands.describe(item="Name of the item to buy")
async def buy_command(interaction: discord.Interaction, item: str):
    await send_buy(interaction, item)


@buy_command.autocomplete("item")
async def buy_item_autocomplete(
    interaction: discord.Interaction, current: str
) -> list:
    wanted = current.strip().lower()
    return [
        discord.app_commands.Choice(name=item["name"], value=item["id"])
        for item in get_shop_items()
        if wanted in item["name"].lower()
    ][:25]


@bot.tree.command(name="inventory", description="Show the items you own")
@app_commands.guild_only()
async def inventory_command(interaction: discord.Interaction):
    await send_inventory(interaction)


@bot.tree.command(name="set_item", description="Open a panel to create a new shop item")
@staff_only()
async def set_item_command(interaction: discord.Interaction):
    await send_set_item_panel(interaction)


@bot.tree.command(name="manage_item", description="Open a panel to change or remove a shop item")
@staff_only()
async def manage_item_command(interaction: discord.Interaction):
    await send_manage_item_panel(interaction)


@bot.tree.command(name="level_reward", description="Set the role a level gives, or remove that reward")
@staff_only()
@discord.app_commands.describe(
    level="Level that gives the role",
    role="Role to give; leave this empty to remove the reward for that level"
)
async def level_reward_command(interaction: discord.Interaction, level: int, role: discord.Role = None):
    if level < 1 or level > MAX_REWARD_LEVEL:
        return await interaction.response.send_message(
            f"The level must be between 1 and {MAX_REWARD_LEVEL}.", ephemeral=True
        )

    if role is None:
        if remove_level_reward(interaction.guild.id, level):
            await audit.log_interaction(
                interaction, "Level reward removed", [("Level", str(level))]
            )
            return await interaction.response.send_message(
                f"Removed the reward for **Level {level}**. Roles already given stay with the member.",
                ephemeral=True,
            )
        return await interaction.response.send_message(
            f"Level {level} has no reward to remove.", ephemeral=True
        )

    if role.is_default():
        return await interaction.response.send_message(
            "You cannot use @everyone as a reward role.", ephemeral=True
        )
    if role.managed:
        return await interaction.response.send_message(
            "That role belongs to an integration, so the bot cannot give it.", ephemeral=True
        )
    if role >= interaction.guild.me.top_role:
        return await interaction.response.send_message(
            "My role must be above that role in the server role list.", ephemeral=True
        )

    set_level_reward(interaction.guild.id, level, role.id)
    await audit.log_interaction(
        interaction, "Level reward saved",
        [("Level", str(level)), ("Role", role.mention)],
    )
    embed = discord.Embed(
        title="Level reward saved",
        description=f"Members who reach **Level {level}** now get {role.mention}.",
        color=discord.Color.green()
    )
    embed.set_footer(
        text="The role is given on the next level up. Use /levelreward list to see the list."
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="level_rewards", description="See the roles this server gives for levels")
@staff_only()
async def level_rewards_command(interaction: discord.Interaction):
    await send_level_rewards_panel(interaction)


@bot.tree.command(name="apply_level_rewards", description="Give level roles to members who already reached the level")
@staff_only()
async def apply_level_rewards_command(interaction: discord.Interaction):
    rewards = get_level_rewards(interaction.guild.id)
    if not rewards:
        return await interaction.response.send_message(
            "There are no level rewards yet. Add one with `/levelreward set`.", ephemeral=True
        )

    await interaction.response.defer(thinking=True)
    try:
        members, roles = await apply_rewards_to_members(interaction.guild)
    except Exception as e:
        print(f"Level reward sync failed in {interaction.guild.id}: {e}")
        return await interaction.followup.send(
            "The level rewards could not be applied. Try again in a moment.", ephemeral=True
        )

    if roles == 0:
        return await interaction.followup.send(
            f"Nothing to do: every member who reached a level already has the roles "
            f"from the {len(rewards)} reward(s).",
            ephemeral=True,
        )
    await audit.log_interaction(
        interaction, "Level rewards applied",
        [("Members", str(members)), ("Roles given", str(roles))],
    )
    await interaction.followup.send(
        f"Gave **{roles} role(s)** to **{members} member(s)** who had already reached their level.",
        ephemeral=True,
    )


@bot.tree.command(name="rank_setup", description="Set the rank tracks, tier roles, criteria and review channel")
@staff_only()
async def rank_setup_command(interaction: discord.Interaction):
    await send_rank_setup(interaction)


@bot.tree.command(name="rank_track_add", description="Add a role track with Newbie, Intermediate and Veteran tiers")
@staff_only()
@discord.app_commands.describe(
    name="Name of the role track, for example Artist",
    description="Short description shown in the picker",
    emoji="Emoji for the track (optional)",
)
async def rank_track_add_command(interaction: discord.Interaction, name: str, description: str = "", emoji: str = "🎨"):
    key, error = add_track(interaction.guild.id, name, description, emoji or "🎨")
    if error:
        return await interaction.response.send_message(error, ephemeral=True)
    await audit.log_interaction(
        interaction, "Rank track added",
        [("Track", f"`{key}`"), ("Name", name.strip()), ("Description", description)],
    )
    await interaction.response.send_message(
        f"Track **{name.strip()}** added (`{key}`) with three tiers: Newbie, Intermediate and Veteran. "
        "Set the roles with `/rankadmin setup` or `/rankadmin tier`.",
        ephemeral=True,
    )


@bot.tree.command(name="rank_track_remove", description="Remove a role track and its three tiers")
@staff_only()
@discord.app_commands.describe(track="Track to remove")
@discord.app_commands.autocomplete(track=track_autocomplete)
async def rank_track_remove_command(interaction: discord.Interaction, track: str):
    error = delete_track(interaction.guild.id, track)
    if error:
        return await interaction.response.send_message(error, ephemeral=True)
    await audit.log_interaction(
        interaction, "Rank track removed", [("Track", f"`{track}`")]
    )
    await interaction.response.send_message(f"Track `{track}` removed.", ephemeral=True)


@bot.tree.command(name="rank_tier_set", description="Set the role, name or requirements of one rank tier")
@staff_only()
@discord.app_commands.describe(
    track="Role track",
    tier="Rank tier",
    role="Role given for this tier (optional)",
    label="Name shown for this tier (optional)",
    criteria="What this tier needs (optional)",
)
@discord.app_commands.autocomplete(track=track_autocomplete)
@discord.app_commands.choices(tier=[
    discord.app_commands.Choice(name="Newbie", value="newbie"),
    discord.app_commands.Choice(name="Intermediate", value="intermediate"),
    discord.app_commands.Choice(name="Veteran", value="veteran"),
])
async def rank_tier_set_command(
    interaction: discord.Interaction, track: str, tier: str,
    role: discord.Role = None, label: str = None, criteria: str = None,
):
    if not any(t["track"] == track for t in get_tracks(interaction.guild.id)):
        return await interaction.response.send_message("That role track does not exist.", ephemeral=True)
    if role is None and label is None and criteria is None:
        return await interaction.response.send_message(
            "Give at least one of: role, label or criteria.", ephemeral=True
        )
    if role is not None:
        error = validate_rank_role(interaction.guild, role)
        if error:
            return await interaction.response.send_message(error, ephemeral=True)
    changes = {}
    if role is not None:
        changes["role_id"] = role.id
    if label is not None:
        label = label.strip()[:80]
        if not label:
            return await interaction.response.send_message("The label is empty.", ephemeral=True)
        changes["label"] = label
    if criteria is not None:
        criteria = criteria.strip()[:1000]
        if not criteria:
            return await interaction.response.send_message("The criteria is empty.", ephemeral=True)
        changes["criteria"] = criteria
    save_tier(interaction.guild.id, track, tier, **changes)
    await audit.log_interaction(
        interaction, "Rank tier updated",
        [("Track", f"`{track}`"), ("Tier", tier),
         ("Changes", ", ".join(f"{k}={v}" for k, v in changes.items()))],
    )
    await interaction.response.send_message(
        f"Updated **{tier.title()}** in track `{track}`.", ephemeral=True
    )


@bot.tree.command(name="rank_question_bank_set", description="Set interview questions for a track and tier")
@staff_only()
@discord.app_commands.describe(
    track="Role track",
    tier="Rank tier",
    questions="One question per line",
)
@discord.app_commands.autocomplete(track=track_autocomplete)
@discord.app_commands.choices(tier=[
    discord.app_commands.Choice(name="Newbie", value="newbie"),
    discord.app_commands.Choice(name="Intermediate", value="intermediate"),
    discord.app_commands.Choice(name="Veteran", value="veteran"),
])
async def rank_question_bank_set_command(
    interaction: discord.Interaction, track: str, tier: str, questions: str,
):
    if not any(t["track"] == track for t in get_tracks(interaction.guild.id)):
        return await interaction.response.send_message("That role track does not exist.", ephemeral=True)
    qs = [line.strip() for line in (questions or "").splitlines() if line.strip()]
    error = save_track_questions(interaction.guild.id, track, tier, qs)
    if error:
        return await interaction.response.send_message(error, ephemeral=True)
    await audit.log_interaction(
        interaction, "Rank question bank updated",
        [("Track", f"`{track}`"), ("Tier", tier), ("Questions", str(len(qs)))],
    )
    await interaction.response.send_message(
        f"Saved {len(qs)} questions for **{tier.title()}** in track `{track}`.",
        ephemeral=True,
    )


@bot.tree.command(name="rank_question_bank_clear", description="Remove saved interview questions for a track and tier")
@staff_only()
@discord.app_commands.describe(
    track="Role track",
    tier="Rank tier (optional; leave empty to clear the whole track)",
)
@discord.app_commands.autocomplete(track=track_autocomplete)
@discord.app_commands.choices(tier=[
    discord.app_commands.Choice(name="Newbie", value="newbie"),
    discord.app_commands.Choice(name="Intermediate", value="intermediate"),
    discord.app_commands.Choice(name="Veteran", value="veteran"),
])
async def rank_question_bank_clear_command(
    interaction: discord.Interaction, track: str, tier: str = None,
):
    if not any(t["track"] == track for t in get_tracks(interaction.guild.id)):
        return await interaction.response.send_message("That role track does not exist.", ephemeral=True)
    error = clear_track_questions(interaction.guild.id, track, tier)
    if error:
        return await interaction.response.send_message(error, ephemeral=True)
    await audit.log_interaction(
        interaction, "Rank question bank cleared",
        [("Track", f"`{track}`"), ("Tier", tier or "all")],
    )
    await interaction.response.send_message(
        f"Cleared saved questions for `{track}`" + (f" / {tier}" if tier else "") + ".",
        ephemeral=True,
    )


@bot.tree.command(name="rank_question_bank_view", description="Show saved interview questions for a track")
@staff_only()
@discord.app_commands.describe(track="Role track", tier="Rank tier (optional)")
@discord.app_commands.autocomplete(track=track_autocomplete)
@discord.app_commands.choices(tier=[
    discord.app_commands.Choice(name="Newbie", value="newbie"),
    discord.app_commands.Choice(name="Intermediate", value="intermediate"),
    discord.app_commands.Choice(name="Veteran", value="veteran"),
])
async def rank_question_bank_view_command(
    interaction: discord.Interaction, track: str, tier: str = None,
):
    if not any(t["track"] == track for t in get_tracks(interaction.guild.id)):
        return await interaction.response.send_message("That role track does not exist.", ephemeral=True)
    saved = get_track_questions(interaction.guild.id, track) or {}
    if tier:
        qs = saved.get(tier) or []
        text = "\n".join(f"{i + 1}. {q}" for i, q in enumerate(qs)) or "*none*"
        return await interaction.response.send_message(
            f"**{tier.title()}** questions for `{track}`:\n{text}", ephemeral=True
        )
    lines = []
    for t in TIER_KEYS:
        qs = saved.get(t) or []
        lines.append(f"**{t.title()}** ({len(qs)}): " + ("; ".join(qs) if qs else "*none*")[:300])
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


@bot.tree.command(name="ticket_setup", description="Open the panel for ticket topics, staff roles and log channels")
@staff_only()
async def ticket_setup_command(interaction: discord.Interaction):
    await send_ticket_setup(interaction)


@bot.tree.command(name="ticket_add", description="Add a new button topic to the ticket panel")
@staff_only()
@discord.app_commands.describe(
    name="Topic name shown on the button",
    description="Short description shown in the ticket thread",
    emoji="Emoji for the button (optional)",
    kind="What the button opens",
)
@discord.app_commands.choices(kind=[
    discord.app_commands.Choice(name="Private ticket", value="ticket"),
    discord.app_commands.Choice(name="Rank application", value="rank"),
])
async def ticket_add_command(
    interaction: discord.Interaction, name: str, description: str = "",
    emoji: str = "🎟️", kind: discord.app_commands.Choice[str] = None,
):
    key, error = add_topic(
        interaction.guild.id, name, description, emoji or "🎟️",
        kind.value if kind else "ticket",
    )
    if error:
        return await interaction.response.send_message(error, ephemeral=True)
    await audit.log_interaction(
        interaction, "Ticket topic added",
        [("Topic", f"`{key}`"), ("Name", name.strip()), ("Kind", kind.value if kind else "ticket")],
    )
    await interaction.response.send_message(
        f"Topic **{name.strip()}** added (`{key}`). Post the panel again with `/ticket post`.",
        ephemeral=True,
    )


@bot.tree.command(name="ticket_remove", description="Remove a topic from the ticket panel")
@staff_only()
@discord.app_commands.describe(topic="Topic to remove")
@discord.app_commands.autocomplete(topic=topic_autocomplete)
async def ticket_remove_command(interaction: discord.Interaction, topic: str):
    if not any(t["key"] == topic for t in get_topics(interaction.guild.id)):
        return await interaction.response.send_message("That topic does not exist.", ephemeral=True)
    delete_topic(interaction.guild.id, topic)
    await audit.log_interaction(
        interaction, "Ticket topic removed", [("Topic", f"`{topic}`")]
    )
    await interaction.response.send_message(f"Topic `{topic}` removed.", ephemeral=True)


@bot.tree.command(name="ticket_post", description="Post the ticket panel in a channel")
@staff_only()
@discord.app_commands.describe(channel="Channel for the panel (leave empty for this channel)")
async def ticket_post_command(interaction: discord.Interaction, channel: discord.TextChannel = None):
    target = channel or interaction.channel
    if not hasattr(target, "send"):
        return await interaction.response.send_message(
            "Use this command in a text channel, or pick one.", ephemeral=True
        )
    bot_member = getattr(target.guild, "me", None) if hasattr(target, "guild") else None
    if bot_member is not None and not target.permissions_for(bot_member).send_messages:
        return await interaction.response.send_message(
            f"I do not have permission to send messages in {target.mention}.", ephemeral=True
        )
    await interaction.response.defer(ephemeral=True, thinking=True)
    message, error = await post_ticket_panel(interaction.client, interaction.guild, target)
    if error:
        return await interaction.followup.send(error, ephemeral=True)
    await interaction.followup.send(f"Ticket panel posted in {target.mention}.", ephemeral=True)


@bot.tree.command(name="blackjack", description="Play blackjack against the dealer with Bobux")
@app_commands.guild_only()
@discord.app_commands.describe(
    bet=f"Bobux to bet ({BLACKJACK_MIN_BET:,} - {BLACKJACK_MAX_BET:,})"
)
async def blackjack_command(interaction: discord.Interaction, bet: int):
    await send_blackjack(interaction, bet)


@bot.tree.command(name="rps", description="Play rock-paper-scissors against the bot with Bobux")
@app_commands.guild_only()
@discord.app_commands.describe(
    bet=f"Bobux to bet ({RPS_MIN_BET:,} - {RPS_MAX_BET:,})"
)
async def rps_command(interaction: discord.Interaction, bet: int):
    await send_rps(interaction, bet)


@bot.tree.command(name="trivia", description="Schedule and run an automatic trivia event (moderator only)")
@staff_only()
async def trivia_command(interaction: discord.Interaction):
    await send_trivia_panel(interaction)


@bot.tree.command(name="welcome", description="Set the welcome message for new members (moderator only)")
@staff_only()
async def welcome_command(interaction: discord.Interaction):
    await send_welcome_panel(interaction)


@bot.tree.command(name="goodbye", description="Set the goodbye message for members who leave (moderator only)")
@staff_only()
async def goodbye_command(interaction: discord.Interaction):
    await send_goodbye_panel(interaction)


# ECONOMY CONFIG PANEL
ECONOMY_CONFIG_FIELDS = (
    {
        "key": WORK_COOLDOWN_KEY, "label": "Work cooldown",
        "field": "Work cooldown in minutes", "unit": "minute(s)",
        "default": WORK_COOLDOWN_MINUTES, "max": MAX_WORK_COOLDOWN_MINUTES, "off": True,
    },
    {
        "key": WORK_MIN_KEY, "label": "Minimum work income",
        "field": "Minimum income per shift",
        "default": WORK_MIN, "max": MAX_WORK_INCOME, "coins": True,
    },
    {
        "key": WORK_MAX_KEY, "label": "Maximum work income",
        "field": "Maximum income per shift",
        "default": WORK_MAX, "max": MAX_WORK_INCOME, "coins": True,
    },
    {
        "key": BOBUX_CAP_KEY, "label": "`/give bobux` grant cap",
        "field": "Bobux grant cap",
        "default": BOBUX_CAP_DEFAULT, "max": MAX_TRANSFER, "minimum": 1, "coins": True,
    },
)


def get_economy_values(guild_id: int) -> dict:
    cooldown, work_min, work_max = get_work_config(guild_id)
    return {
        WORK_COOLDOWN_KEY: cooldown,
        WORK_MIN_KEY: work_min,
        WORK_MAX_KEY: work_max,
        BOBUX_CAP_KEY: get_guild_setting(guild_id, BOBUX_CAP_KEY, BOBUX_CAP_DEFAULT),
    }


def format_economy_value(spec: dict, value: int) -> str:
    if value == 0 and spec.get("off"):
        return "**Off** (0)"
    if spec.get("coins"):
        return f"**{format_coins(value)}**"
    return f"**{value} {spec['unit']}**"


def describe_economy_change(spec: dict, before: int, after: int) -> str:
    if spec.get("coins"):
        return f"`{format_coins(before)}` → `{format_coins(after)}`"
    return f"`{before}` → `{after} {spec['unit']}`"


class EconomyConfigModal(discord.ui.Modal, title="Economy settings"):
    def __init__(self, panel: "EconomyConfigPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.inputs = []
        values = get_economy_values(panel.guild_id)
        for spec in ECONOMY_CONFIG_FIELDS:
            field = discord.ui.TextInput(
                label=spec["field"],
                default=str(values[spec["key"]]),
                required=False,
                max_length=7,
            )
            self.inputs.append(field)
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        new_values = {}
        for spec, field in zip(ECONOMY_CONFIG_FIELDS, self.inputs):
            text = field.value.strip()
            if not text:
                continue
            if not text.isdigit() or int(text) > spec["max"]:
                return await interaction.response.send_message(
                    f"**{spec['field']}** must be a whole number from 0 to {spec['max']:,}.",
                    ephemeral=True
                )
            value = int(text)
            if spec.get("minimum") and value < spec["minimum"]:
                return await interaction.response.send_message(
                    f"**{spec['field']}** must be at least {spec['minimum']:,}.",
                    ephemeral=True
                )
            new_values[spec["key"]] = value

        before = get_economy_values(self.panel.guild_id)
        error = update_work_config(
            self.panel.guild_id,
            new_values.get(WORK_COOLDOWN_KEY),
            new_values.get(WORK_MIN_KEY),
            new_values.get(WORK_MAX_KEY),
            new_values.get(BOBUX_CAP_KEY),
        )
        if error:
            return await interaction.response.send_message(error, ephemeral=True)

        after = get_economy_values(self.panel.guild_id)
        changes = [
            (spec["label"], describe_economy_change(spec, before[spec["key"]], after[spec["key"]]))
            for spec in ECONOMY_CONFIG_FIELDS if before[spec["key"]] != after[spec["key"]]
        ]
        if changes:
            await log_setting_change(interaction, "Economy settings changed", changes)

        self.panel.confirm_reset = False
        self.panel.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class EconomyConfigPanelView(OwnerPanelView):
    """Setup panel for the work cooldown, work income and the /give bobux cap."""

    panel_title = "💰 Economy settings"

    def __init__(self, author_id: int, guild_id: int):
        super().__init__(author_id, close_row=1)
        self.guild_id = guild_id
        self.confirm_reset = False
        self.refresh_buttons()

    def panel_embed(self) -> discord.Embed:
        values = get_economy_values(self.guild_id)
        lines = [
            f"**{spec['label']}:** {format_economy_value(spec, values[spec['key']])}"
            for spec in ECONOMY_CONFIG_FIELDS
        ]
        text = "\n".join(lines)
        text += (
            "\n\nEvery member gets the work income on `/coins work`. A cooldown of **0** turns it off. "
            "Only the server owner can give more than the `/give bobux` cap in one call."
        )
        if self.confirm_reset:
            text += "\n\n**Press Confirm reset again to restore the default values.**"
        embed = discord.Embed(
            title=self.panel_title,
            description=text,
            color=discord.Color.gold(),
        )
        embed.set_footer(
            text="Only this moderator can use this panel. Every change is sent to the mod-log channel."
        )
        return embed

    def refresh_buttons(self):
        self.reset_button.label = "Confirm reset" if self.confirm_reset else "Reset to Defaults"
        self.reset_button.style = (
            discord.ButtonStyle.danger if self.confirm_reset else discord.ButtonStyle.secondary
        )

    @discord.ui.button(label="Change Values", style=discord.ButtonStyle.primary)
    async def change_values(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirm_reset = False
        self.refresh_buttons()
        await interaction.response.send_modal(EconomyConfigModal(self))

    @discord.ui.button(label="Back to Settings", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Reset to Defaults", style=discord.ButtonStyle.secondary)
    async def reset_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.confirm_reset:
            self.confirm_reset = True
            self.refresh_buttons()
            return await interaction.response.edit_message(
                embed=self.panel_embed(), view=self
            )

        before = get_economy_values(self.guild_id)
        error = update_work_config(
            self.guild_id, WORK_COOLDOWN_MINUTES, WORK_MIN, WORK_MAX, BOBUX_CAP_DEFAULT
        )
        self.confirm_reset = False
        self.refresh_buttons()
        if error:
            return await interaction.response.send_message(error, ephemeral=True)

        after = get_economy_values(self.guild_id)
        changes = [
            (spec["label"], describe_economy_change(spec, before[spec["key"]], after[spec["key"]]))
            for spec in ECONOMY_CONFIG_FIELDS if before[spec["key"]] != after[spec["key"]]
        ] or [("Result", "All values were already at their defaults.")]
        await log_setting_change(interaction, "Economy settings reset", changes)
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)


def apply_xp_gain(current_xp, current_level, amount):
    # Tambahkan XP; kalau melewati batas level, naikkan level dan sisakan kelebihannya
    new_xp = current_xp + amount
    new_level = current_level
    while new_xp >= get_xp_for_level(new_level):
        new_xp -= get_xp_for_level(new_level)
        new_level += 1
    return new_xp, new_level


def get_xp_for_level(level):
    # Rumus XP: Semakin tinggi level, semakin banyak XP yang dibutuhkan
    return 100 * (level ** 2) + 100

# ROLE PICKER
class RoleSelectMenu(discord.ui.Select):
    def __init__(self, roles: list[discord.Role] = None):
        if roles:
            options = [discord.SelectOption(label=r.name, value=str(r.id), description=f"Toggle {r.name}") for r in roles]
        else:
            options = [discord.SelectOption(label="Placeholder", value="0")]
        super().__init__(
            placeholder="Click here to select your roles",
            min_values=0,
            max_values=len(options),
            options=options,
            custom_id="dropdown_role_picker"
        )

    async def callback(self, interaction: discord.Interaction):
        selected = set(map(int, self.values))
        all_opts = set()
        if interaction.message and interaction.message.components:
            for row in interaction.message.components:
                for child in row.children:
                    if hasattr(child, "options"):
                        for opt in child.options:
                            if opt.value.isdigit() and int(opt.value) != 0:
                                all_opts.add(int(opt.value))
        if not all_opts:
            all_opts = {int(opt.value) for opt in self.options if opt.value.isdigit() and int(opt.value) != 0}

        to_add = [r for r_id in selected if (r := interaction.guild.get_role(r_id)) and r not in interaction.user.roles]
        to_rem = [r for r_id in (all_opts - selected) if (r := interaction.guild.get_role(r_id)) and r in interaction.user.roles]
        # Defer first, so the role update never hits the 3 second interaction limit.
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if to_add:
                await interaction.user.add_roles(*to_add)
            if to_rem:
                await interaction.user.remove_roles(*to_rem)
            await interaction.followup.send("Roles updated successfully.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "Failed to update roles. Make sure the bot's role is positioned ABOVE the target role and has 'Manage Roles' permission.",
                ephemeral=True
            )
        except Exception as e:
            await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)


class RolePickerDropdownView(discord.ui.View):
    def __init__(self, roles: list[discord.Role] = None):
        super().__init__(timeout=None)
        self.add_item(RoleSelectMenu(roles))


class RolePickerSetupRoleSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(placeholder="1. Select the roles to include (max 25)", min_values=1, max_values=25)

    async def callback(self, interaction: discord.Interaction):
        # Reject roles the bot cannot assign (managed roles or roles above the bot).
        bot_member = interaction.guild.me
        invalid = []
        for role in self.values:
            if role.managed:
                invalid.append(f"{role.name} (managed role)")
            elif bot_member is not None and role >= bot_member.top_role:
                invalid.append(f"{role.name} (above the bot's top role)")
        if invalid:
            return await interaction.response.send_message(
                "These roles cannot be used in a role picker: " + ", ".join(invalid) + ".",
                ephemeral=True,
            )
        self.view.selected_roles = list(self.values)
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(
            f"Selected {len(self.values)} role(s). Click **Send Role Picker** when ready.",
            ephemeral=True,
        )

class RolePickerSetupChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="2. Select the destination channel",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.target_channel_id = self.values[0].id
        await interaction.response.defer(ephemeral=True, thinking=True)
        ch = self.values[0]
        await interaction.followup.send(
            f"Destination channel set to {ch.mention}.", ephemeral=True
        )

class RolePickerSetupView(discord.ui.View):
    def __init__(self, title: str, description: str, image_url: str = None, author_id: int = None):
        super().__init__(timeout=300)
        self.embed_title = title
        self.embed_description = description
        self.image_url = image_url
        self.author_id = author_id
        self.selected_roles: list[discord.Role] = []
        self.target_channel_id: int = None

        self.add_item(RolePickerSetupRoleSelect())
        self.add_item(RolePickerSetupChannelSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.author_id is None or interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This role picker setup belongs to another moderator.", ephemeral=True
        )
        return False

    @discord.ui.button(label="Send Role Picker", style=discord.ButtonStyle.success, row=2)
    async def publish_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_roles:
            return await interaction.response.send_message(
                "Select at least 1 role first in the first dropdown.", ephemeral=True
            )
        if not self.target_channel_id:
            return await interaction.response.send_message(
                "Select a destination channel first in the second dropdown.", ephemeral=True
            )

        bot_member = interaction.guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            return await interaction.response.send_message(
                "The bot needs the **Manage Roles** permission to run a role picker.",
                ephemeral=True,
            )
        invalid = [r.name for r in self.selected_roles
                   if r.managed or (bot_member is not None and r >= bot_member.top_role)]
        if invalid:
            return await interaction.response.send_message(
                "These roles can no longer be used: " + ", ".join(invalid) + ".",
                ephemeral=True,
            )

        target_ch = interaction.guild.get_channel(self.target_channel_id)
        if not target_ch:
            try:
                target_ch = await interaction.guild.fetch_channel(self.target_channel_id)
            except Exception as e:
                return await interaction.response.send_message(
                    f"Failed to access the destination channel: `{e}`", ephemeral=True
                )

        # Answer first, so posting the panel + audit log never hits the 3 second limit.
        await interaction.response.defer()

        embed = discord.Embed(title=self.embed_title, description=self.embed_description, color=discord.Color.blue())
        if self.image_url:
            embed.set_image(url=self.image_url)

        try:
            await target_ch.send(embed=embed, view=RolePickerDropdownView(self.selected_roles))
        except discord.Forbidden:
            return await interaction.followup.send(
                f"The bot does not have permission to send messages in {target_ch.mention}.", ephemeral=True
            )
        except Exception as e:
            return await interaction.followup.send(f"Error while sending: `{e}`", ephemeral=True)

        done_embed = discord.Embed(
            title="Role Picker Created Successfully",
            description=f"The role picker panel has been sent to {target_ch.mention} with {len(self.selected_roles)} role options.",
            color=discord.Color.green()
        )
        await interaction.edit_original_response(embed=done_embed, view=None)
        await audit.log_interaction(
            interaction, "Role picker panel posted",
            [("Channel", target_ch.mention),
             ("Roles", ", ".join(role.mention for role in self.selected_roles)),
             ("Title", self.embed_title)],
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=2)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        cancel_embed = discord.Embed(title="Role Picker Creation Cancelled", color=discord.Color.red())
        await interaction.response.edit_message(embed=cancel_embed, view=None)


class RolePickerModal(discord.ui.Modal, title="Setup Role Picker"):
    def __init__(self):
        super().__init__(timeout=600)
        self.title_input = discord.ui.TextInput(
            label="Title", placeholder="Example: Choose Your Role", required=True, max_length=100
        )
        self.desc_input = discord.ui.TextInput(
            label="Description", style=discord.TextStyle.paragraph,
            placeholder="Explain the function of each role here...", required=True, max_length=2000
        )
        self.image_input = discord.ui.TextInput(
            label="Image URL (Optional)", placeholder="https://... (leave empty if not using an image)",
            required=False, max_length=300
        )
        self.add_item(self.title_input)
        self.add_item(self.desc_input)
        self.add_item(self.image_input)

    async def on_submit(self, interaction: discord.Interaction):
        img_url = self.image_input.value.strip() or None
        preview_embed = discord.Embed(
            title="Step 2: Select Roles & Destination Channel",
            description=(
                f"Title: {self.title_input.value}\n"
                f"Description: {self.desc_input.value[:200]}{'...' if len(self.desc_input.value) > 200 else ''}\n\n"
                "Please select the list of roles (maximum 25) and the destination channel using the dropdown menus below, then click Send Role Picker."
            ),
            color=discord.Color.blue()
        )
        view = RolePickerSetupView(
            self.title_input.value, self.desc_input.value, img_url,
            author_id=interaction.user.id,
        )
        await interaction.response.send_message(embed=preview_embed, view=view, ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        # Without a reply here, Discord only shows "The application did not respond".
        if await _log_ui_error(interaction, error):
            return
        print(f"Role picker modal failed: {error_log_text(error)}")
        traceback.print_exception(type(error), error, error.__traceback__)
        msg = "Something went wrong while opening the role picker. Check the bot logs."
        await reply_interaction_message(interaction, msg)


@bot.tree.command(name="rolepicker", description="Create a role picker embed with interactive form & dropdown")
@staff_only()
async def rolepicker_command(interaction: discord.Interaction):
    await interaction.response.send_modal(RolePickerModal())


# CLUB SYSTEM
CLUB_ROLE_SELECT_ID = "club_role_select"


class ClubRoleSelectMenu(discord.ui.Select):
    def __init__(self, roles: list[discord.Role] = None):
        if roles:
            options = [discord.SelectOption(label=r.name, value=str(r.id), description=f"Toggle {r.name}") for r in roles[:25]]
        else:
            options = [discord.SelectOption(label="Placeholder", value="0")]
        super().__init__(
            placeholder="Click here to select your roles",
            min_values=0,
            max_values=len(options),
            options=options,
            custom_id=CLUB_ROLE_SELECT_ID,
        )

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        # Only roles saved with /clubrole can be given here, even if a posted
        # message still shows an older role list.
        fixed = set(get_club_roles(guild.id))
        selected = {int(v) for v in self.values if v.isdigit()} & fixed
        offered = set()
        if interaction.message and interaction.message.components:
            for row in interaction.message.components:
                for child in row.children:
                    if hasattr(child, "options"):
                        for opt in child.options:
                            if opt.value.isdigit() and int(opt.value) != 0:
                                offered.add(int(opt.value))
        offered = (offered or selected) & fixed

        member = interaction.user
        to_add = [r for r_id in selected if (r := guild.get_role(r_id)) and r not in member.roles]
        to_rem = [r for r_id in offered - selected if (r := guild.get_role(r_id)) and r in member.roles]
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if to_add:
                await member.add_roles(*to_add)
            if to_rem:
                await member.remove_roles(*to_rem)
            await interaction.followup.send("Roles updated successfully.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "Failed to update roles. Make sure the bot's role is positioned ABOVE the target role and has 'Manage Roles' permission.",
                ephemeral=True,
            )
        except Exception as e:
            await interaction.followup.send(f"An error occurred: {e}", ephemeral=True)


class ClubRoleDropdownView(discord.ui.View):
    def __init__(self, roles: list[discord.Role] = None):
        super().__init__(timeout=None)
        self.add_item(ClubRoleSelectMenu(roles))


def is_club_panel_message(message: discord.Message) -> bool:
    """True if a bot message holds a club role dropdown."""
    if bot.user is None or message.author.id != bot.user.id:
        return False
    for row in message.components:
        for child in getattr(row, "children", []):
            if getattr(child, "custom_id", None) == CLUB_ROLE_SELECT_ID:
                return True
    return False


async def discover_club_panels(guild: discord.Guild):
    """Find old club panels in channel history and save them once per server."""
    me = guild.me
    if me is not None:
        for channel in guild.text_channels:
            perms = channel.permissions_for(me)
            if not (perms.view_channel and perms.read_message_history):
                continue
            try:
                async for message in channel.history(limit=200):
                    if is_club_panel_message(message):
                        add_club_panel(guild.id, channel.id, message.id)
            except discord.HTTPException:
                continue
    mark_club_panels_scanned(guild.id)


async def refresh_club_panels(guild: discord.Guild, roles: list[discord.Role]):
    """Rebuild the role dropdown on every saved club panel. Return (updated, failed)."""
    if not is_club_panels_scanned(guild.id):
        await discover_club_panels(guild)
    updated = 0
    failed = 0
    for channel_id, message_id in get_club_panels(guild.id):
        channel = guild.get_channel(channel_id)
        if channel is None:
            try:
                channel = await guild.fetch_channel(channel_id)
            except discord.NotFound:
                remove_club_panel(channel_id, message_id)
                continue
            except discord.HTTPException:
                failed += 1
                continue
        try:
            message = await channel.fetch_message(message_id)
        except discord.NotFound:
            remove_club_panel(channel_id, message_id)
            continue
        except discord.HTTPException:
            failed += 1
            continue
        try:
            await message.edit(view=ClubRoleDropdownView(roles))
            updated += 1
        except discord.HTTPException:
            failed += 1
    return updated, failed


class ClubSetupChannelSelect(discord.ui.ChannelSelect):
    def __init__(self):
        super().__init__(
            placeholder="Select the destination channel",
            channel_types=[discord.ChannelType.text],
            min_values=1,
            max_values=1,
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.target_channel_id = self.values[0].id
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(
            f"Destination channel set to {self.values[0].mention}. Click **Send Club** when ready.",
            ephemeral=True,
        )


class ClubSetupView(discord.ui.View):
    def __init__(self, guild_id: int, title: str, description: str,
                 image_path: str = None, author_id: int = None):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.embed_title = title
        self.embed_description = description
        self.image_path = image_path
        self.author_id = author_id
        self.target_channel_id = None
        self.add_item(ClubSetupChannelSelect())

    def preview_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=self.embed_title,
            description=self.embed_description,
            color=discord.Color.blue(),
        )
        if self.image_path:
            embed.set_image(url=f"attachment://{os.path.basename(self.image_path)}")
            embed.set_footer(text="Select a destination channel, then click Send Club.")
        else:
            embed.set_footer(text="No image. Select a destination channel, then click Send Club.")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if self.author_id is None or interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This club setup belongs to another moderator.", ephemeral=True
        )
        return False

    @discord.ui.button(label="Send Club", style=discord.ButtonStyle.success, row=2)
    async def publish_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.target_channel_id:
            return await interaction.response.send_message(
                "Select a destination channel first in the dropdown.", ephemeral=True
            )

        bot_member = interaction.guild.me
        if bot_member is None or not bot_member.guild_permissions.manage_roles:
            return await interaction.response.send_message(
                "The bot needs the **Manage Roles** permission to run a club role dropdown.",
                ephemeral=True,
            )
        roles = [interaction.guild.get_role(r_id) for r_id in get_club_roles(interaction.guild.id)]
        roles = [r for r in roles if r is not None]
        if not roles:
            return await interaction.response.send_message(
                "No club roles are set yet. Run `/clubrole` first to choose the roles for the dropdown.",
                ephemeral=True,
            )
        invalid = [r.name for r in roles if r.managed or r >= bot_member.top_role]
        if invalid:
            return await interaction.response.send_message(
                "These club roles cannot be assigned: " + ", ".join(invalid)
                + ". Fix them with `/clubrole` or move the bot's role higher.",
                ephemeral=True,
            )

        target_ch = interaction.guild.get_channel(self.target_channel_id)
        if not target_ch:
            try:
                target_ch = await interaction.guild.fetch_channel(self.target_channel_id)
            except Exception as e:
                return await interaction.response.send_message(
                    f"Failed to access the destination channel: `{e}`", ephemeral=True
                )

        await interaction.response.defer()

        embed = discord.Embed(title=self.embed_title, description=self.embed_description, color=discord.Color.blue())
        kwargs = {}
        if self.image_path and os.path.isfile(self.image_path):
            name = os.path.basename(self.image_path)
            embed.set_image(url=f"attachment://{name}")
            kwargs["file"] = discord.File(self.image_path, filename=name)
        try:
            panel_msg = await target_ch.send(embed=embed, view=ClubRoleDropdownView(roles), **kwargs)
            add_club_panel(interaction.guild.id, panel_msg.channel.id, panel_msg.id)
        except discord.Forbidden:
            return await interaction.followup.send(
                f"The bot does not have permission to send messages in {target_ch.mention}.", ephemeral=True
            )
        except Exception as e:
            return await interaction.followup.send(f"Error while sending: `{e}`", ephemeral=True)

        done_embed = discord.Embed(
            title="Club Created Successfully",
            description=f"The club panel has been sent to {target_ch.mention} with {len(roles)} role options.",
            color=discord.Color.green(),
        )
        await interaction.edit_original_response(embed=done_embed, view=None, attachments=[])
        await audit.log_interaction(
            interaction, "Club panel posted",
            [("Channel", target_ch.mention),
             ("Roles", ", ".join(role.mention for role in roles)),
             ("Title", self.embed_title),
             ("Image", os.path.basename(self.image_path) if self.image_path else "none")],
        )

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, row=2)
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        cancel_embed = discord.Embed(title="Club Creation Cancelled", color=discord.Color.red())
        await interaction.response.edit_message(embed=cancel_embed, view=None, attachments=[])


class ClubSetupModal(discord.ui.Modal, title="Setup Club"):
    def __init__(self, image: discord.Attachment = None):
        super().__init__(timeout=600)
        self.image = image
        self.title_input = discord.ui.TextInput(
            label="Title", placeholder="Example: Anime Club", required=True, max_length=100
        )
        self.desc_input = discord.ui.TextInput(
            label="Description", style=discord.TextStyle.paragraph,
            placeholder="Write the club description here...", required=True, max_length=2000
        )
        self.add_item(self.title_input)
        self.add_item(self.desc_input)

    async def on_submit(self, interaction: discord.Interaction):
        title = self.title_input.value.strip()
        description = self.desc_input.value.strip()
        if not title or not description:
            return await interaction.response.send_message(
                "Title and description cannot be empty.", ephemeral=True
            )

        image_path = None
        if self.image is not None:
            if self.image.size > MAX_IMAGE_BYTES:
                return await interaction.response.send_message(
                    "That image is too large. The limit is 8 MB.", ephemeral=True
                )
            try:
                data = await self.image.read()
            except Exception:
                data = None
            name = make_image_filename(data, self.image.filename) if data else None
            if not name:
                return await interaction.response.send_message(
                    "The image could not be loaded. Use a PNG, JPEG, GIF or WebP image up to 8 MB.",
                    ephemeral=True,
                )
            image_path = save_club_image(interaction.guild.id, data, name)

        view = ClubSetupView(
            interaction.guild.id, title, description, image_path,
            author_id=interaction.user.id,
        )
        kwargs = {}
        if image_path:
            kwargs["file"] = discord.File(image_path, filename=os.path.basename(image_path))
        await interaction.response.send_message(
            embed=view.preview_embed(), view=view, ephemeral=True, **kwargs
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        if await _log_ui_error(interaction, error):
            return
        print(f"Club setup modal failed: {error_log_text(error)}")
        traceback.print_exception(type(error), error, error.__traceback__)
        msg = "Something went wrong while opening the club setup. Check the bot logs."
        await reply_interaction_message(interaction, msg)


@bot.tree.command(name="club_setup", description="Create a club panel with a fixed role dropdown")
@staff_only()
@app_commands.describe(image="Club image from your device (PNG, JPEG, GIF or WebP, max 8 MB)")
async def club_setup_command(interaction: discord.Interaction, image: discord.Attachment = None):
    await interaction.response.send_modal(ClubSetupModal(image))


class ClubRoleSetupSelect(discord.ui.RoleSelect):
    def __init__(self):
        super().__init__(
            placeholder="Select the roles for the club dropdown (max 25)",
            min_values=0,
            max_values=25,
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_role_ids = [role.id for role in self.values]
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.followup.send(
            f"Selected {len(self.values)} role(s). Click **Save Roles** to save the club roles.",
            ephemeral=True,
        )


class ClubRoleSetupView(discord.ui.View):
    def __init__(self, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.guild_id = guild_id
        self.author_id = author_id
        self.selected_role_ids = get_club_roles(guild_id)
        self.add_item(ClubRoleSetupSelect())

    def panel_embed(self, guild: discord.Guild) -> discord.Embed:
        roles = [guild.get_role(r_id) for r_id in get_club_roles(self.guild_id)]
        current = ", ".join(r.mention for r in roles if r) or "*none yet*"
        return discord.Embed(
            title="Club role setup",
            description=(
                "Select up to 25 roles for the fixed dropdown on every club panel, then click **Save Roles**.\n"
                f"\n**Current club roles:** {current}"
            ),
            color=discord.Color.blue(),
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This club role setup belongs to another moderator.", ephemeral=True
        )
        return False

    @discord.ui.button(label="Save Roles", style=discord.ButtonStyle.success, row=1)
    async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        roles = [interaction.guild.get_role(r_id) for r_id in self.selected_role_ids]
        roles = [r for r in roles if r is not None]
        bot_member = interaction.guild.me
        invalid = [r.name for r in roles if r.managed or (bot_member is not None and r >= bot_member.top_role)]
        if invalid:
            return await interaction.response.send_message(
                "These roles cannot be used in a club dropdown: " + ", ".join(invalid) + ".",
                ephemeral=True,
            )
        set_club_roles(self.guild_id, [r.id for r in roles])
        await interaction.response.defer()
        updated, failed = await refresh_club_panels(interaction.guild, roles)
        done_embed = discord.Embed(
            title="Club Roles Saved",
            description=(
                ("Saved " + str(len(roles)) + " role(s): " + ", ".join(r.mention for r in roles))
                if roles else "All club roles were cleared. The club dropdown has no options now."
            ) + club_panel_update_note(updated, failed),
            color=discord.Color.green(),
        )
        await interaction.edit_original_response(embed=done_embed, view=None)
        await audit.log_interaction(
            interaction, "Club roles saved",
            [("Roles", ", ".join(role.mention for role in roles) or "none"),
             ("Panels updated", str(updated)),
             ("Panels not updated", str(failed))],
        )

    @discord.ui.button(label="Clear", style=discord.ButtonStyle.danger, row=1)
    async def clear_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        set_club_roles(self.guild_id, [])
        await interaction.response.defer()
        updated, failed = await refresh_club_panels(interaction.guild, [])
        done_embed = discord.Embed(
            title="Club Roles Cleared",
            description="All club roles were cleared. The club dropdown has no options now."
            + club_panel_update_note(updated, failed),
            color=discord.Color.red(),
        )
        await interaction.edit_original_response(embed=done_embed, view=None)
        await audit.log_interaction(
            interaction, "Club roles cleared",
            [("Roles", "none"),
             ("Panels updated", str(updated)),
             ("Panels not updated", str(failed))],
        )


def club_panel_update_note(updated: int, failed: int) -> str:
    note = ""
    if updated:
        note += f"\nUpdated {updated} club panel(s) to use this role list."
    if failed:
        note += f"\nCould not update {failed} club panel(s). Check the bot's permissions."
    return note


@bot.tree.command(name="clubrole", description="Choose the fixed roles shown in every club dropdown")
@staff_only()
async def clubrole_command(interaction: discord.Interaction):
    view = ClubRoleSetupView(interaction.guild.id, interaction.user.id)
    await interaction.response.send_message(embed=view.panel_embed(interaction.guild), view=view, ephemeral=True)


# MARKETPLACE SETUP & MODERATION
@bot.tree.command(name="setup_market", description="Open the steps to set up the marketplace panel")
@staff_only()
async def setup_market_command(interaction: discord.Interaction):
    view = MarketSetupPanelView(interaction.user.id)
    await interaction.response.send_message(embed=view.panel_embed(), view=view, ephemeral=True)


@bot.tree.command(name="marketplaceban", description="Ban a user from accessing Marketplace channels")
@staff_only()
@discord.app_commands.describe(user="Target user to ban", reason="Reason for marketplace ban")
async def marketplaceban_command(interaction: discord.Interaction, user: discord.Member, reason: str = "Violation of marketplace rules"):
    bot_member = interaction.guild.me
    if bot_member is None or not bot_member.guild_permissions.manage_channels:
        return await interaction.response.send_message(
            "I need the Manage Channels permission to change marketplace access.",
            ephemeral=True,
        )

    await interaction.response.defer(ephemeral=True)
    lfd_id = get_setting("LFD_CHANNEL_ID")
    fhd_id = get_setting("FHD_CHANNEL_ID")

    for ch_id in [lfd_id, fhd_id]:
        if ch_id:
            ch = interaction.guild.get_channel(ch_id)
            if not ch:
                try:
                    ch = await interaction.guild.fetch_channel(ch_id)
                except Exception:
                    pass
            if ch:
                try:
                    await ch.set_permissions(user, view_channel=False)
                except discord.Forbidden:
                    pass

    try:
        embed = discord.Embed(
            title="Marketplace Access Revoked",
            description="You have been restricted from viewing and posting in the Marketplace channels.",
            color=discord.Color.red(),
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="Reason", value=reason, inline=False)
        await user.send(embed=embed)
    except Exception:
        pass

    await audit.log_interaction(
        interaction, "Marketplace access revoked",
        [("Member", f"{user.mention} (`{user.id}`)"), ("Reason", reason)],
    )
    await interaction.followup.send(
        f"{user.mention} has been banned from the Marketplace channels.\nReason: {reason}",
        ephemeral=True,
    )


@bot.tree.command(name="postremove", description="Remove a marketplace post by ID with a reason prompt")
@staff_only()
@discord.app_commands.describe(post_id="ID of the post to remove")
async def postremove_command(interaction: discord.Interaction, post_id: int):
    await interaction.response.send_modal(RemovePostModal(post_id))


@bot.tree.command(name="marketplaceunban", description="Restore a user's access to the Marketplace channels")
@staff_only()
@discord.app_commands.describe(user="Target user to unban")
async def marketplaceunban_command(interaction: discord.Interaction, user: discord.Member):
    await interaction.response.defer()
    lfd_id = get_setting("LFD_CHANNEL_ID")
    fhd_id = get_setting("FHD_CHANNEL_ID")

    for ch_id in [lfd_id, fhd_id]:
        if ch_id:
            ch = interaction.guild.get_channel(ch_id)
            if not ch:
                try:
                    ch = await interaction.guild.fetch_channel(ch_id)
                except Exception:
                    pass
            if ch:
                await ch.set_permissions(user, view_channel=None)

    try:
        embed = discord.Embed(
            title="Marketplace Access Restored",
            description="You can view and post in the Marketplace channels again.",
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow()
        )
        await user.send(embed=embed)
    except Exception:
        pass

    await audit.log_interaction(
        interaction, "Marketplace access restored",
        [("Member", f"{user.mention} (`{user.id}`)")],
    )
    await interaction.followup.send(
        f"{user.display_name} can access the Marketplace channels again.",
        allowed_mentions=discord.AllowedMentions.none(),
    )


@bot.tree.command(name="mypost", description="View, edit, renew, or close your own marketplace listings")
async def mypost_command(interaction: discord.Interaction):
    await send_my_posts(interaction)


async def market_skill_autocomplete(
    interaction: discord.Interaction, current: str
) -> list[discord.app_commands.Choice[str]]:
    """Pilihan skill mengikuti daftar yang disimpan lewat /marketadmin setup."""
    current = current.lower()
    return [
        discord.app_commands.Choice(name=name, value=name)
        for name in market_skill_names()
        if current in name.lower()
    ][:25]


@bot.tree.command(name="market_search", description="Search live marketplace listings")
@discord.app_commands.describe(
    skill="Filter by skill / role",
    listing_type="Filter by listing type",
    keyword="Search in the title and description"
)
@discord.app_commands.choices(
    listing_type=[discord.app_commands.Choice(name=t, value=t) for t in LISTING_TYPES]
)
@discord.app_commands.autocomplete(skill=market_skill_autocomplete)
async def market_search_command(interaction: discord.Interaction, skill: str = None, listing_type: str = None, keyword: str = None):
    await send_market_search(interaction, skill, listing_type, keyword)


# CONFIG
SETTING_TARGETS = (
    {"key": "POST_REVIEW_CHANNEL_ID", "label": "Post Review Channel", "guild_scoped": False},
    {"key": "LFD_CHANNEL_ID", "label": "LFD Channel (Sell Services)", "guild_scoped": False},
    {"key": "FHD_CHANNEL_ID", "label": "FHD Channel (Buy / Hire)", "guild_scoped": False},
    {"key": LEADERBOARD_CHANNEL_KEY, "label": "Leaderboard Channel", "guild_scoped": True},
    {"key": SHOP_CHANNEL_KEY, "label": "Shop Channel", "guild_scoped": True},
    {"key": MOD_LOG_CHANNEL_KEY, "label": "Mod Log Channel", "guild_scoped": True},
    {"key": HONEYPOT_CHANNEL_KEY, "label": "Honeypot Channel", "guild_scoped": True},
    {"key": TRIVIA_REMINDER_CHANNEL_KEY, "label": "Trivia Reminder Channel", "guild_scoped": True},
    {"key": RANK_REVIEW_CHANNEL_KEY, "label": "Rank Application Review Channel", "guild_scoped": True},
    {"key": antiraid.ANTI_RAID_CHANNEL_KEY, "label": "Anti-Raid Announcement Channel", "guild_scoped": True},
)


def get_setting_target_value(guild_id: int, spec: dict) -> int:
    if spec["guild_scoped"]:
        return get_guild_setting(guild_id, spec["key"])
    return get_setting(spec["key"])


def format_setting_value(value: int) -> str:
    return f"<#{value}>" if value else "Not Set"


def channel_settings_summary(guild_id: int) -> str:
    values = {spec["key"]: get_setting_target_value(guild_id, spec) for spec in SETTING_TARGETS}

    def status(key, empty="Not Set"):
        value = values.get(key)
        return f"<#{value}>" if value else empty

    return (
        "Post Review Channel\n"
        f"Channels: {status('POST_REVIEW_CHANNEL_ID')}\n\n"
        "LFD Channel (Sell Services)\n"
        f"Channels: {status('LFD_CHANNEL_ID')}\n\n"
        "FHD Channel (Buy / Hire)\n"
        f"Channels: {status('FHD_CHANNEL_ID')}\n\n"
        "Leaderboard Channel (/coins leaderboard)\n"
        f"Channels: {status(LEADERBOARD_CHANNEL_KEY, 'Not Set (allowed everywhere)')}\n\n"
        "Shop Channel (/shop browse, /shop buy)\n"
        f"Channels: {status(SHOP_CHANNEL_KEY, 'Not Set (allowed everywhere)')}\n\n"
        "Mod Log Channel (full moderator audit log)\n"
        f"Channels: {status(MOD_LOG_CHANNEL_KEY, 'Not Set (no audit log)')}\n\n"
        "Honeypot Channel (auto-ban spammers)\n"
        f"Channels: {status(HONEYPOT_CHANNEL_KEY, 'Not Set (disabled)')}\n\n"
        "Trivia Reminder Channel (/manage trivia reminder)\n"
        f"Channels: {status(TRIVIA_REMINDER_CHANNEL_KEY, 'Not Set (event channel)')}\n\n"
        "Rank Application Review Channel (/rankadmin setup)\n"
        f"Channels: {status(RANK_REVIEW_CHANNEL_KEY, 'Not Set (application thread)')}\n\n"
        "Anti-Raid Announcement Channel\n"
        f"Channels: {status(antiraid.ANTI_RAID_CHANNEL_KEY, 'Not Set (no announcement)')}"
    )


def build_settings_summary(guild_id: int) -> str:
    return (
        f"{channel_settings_summary(guild_id)}\n\n"
        "Posting Limits (press **Marketplace Limits** below)\n"
        f"{format_market_limits()}\n\n"
        "Economy (press **Economy** below)\n"
        f"{format_work_config(guild_id)}\n"
        f"Bobux grant cap: {format_bobux_cap(guild_id)}\n\n"
        "Auto-Mod (press **Auto-Mod** below)\n"
        f"{format_automod_summary(guild_id)}"
    )


def format_automod_summary(guild_id: int) -> str:
    cfg = automod.get_config(guild_id)
    return (
        f"Status: {'On' if cfg['enabled'] else 'Off'}\n"
        f"Flood limit: {cfg['flood_limit']} messages / "
        f"{automod.FLOOD_WINDOW_SECONDS} seconds\n"
        f"Timeout: {cfg['timeout_minutes']} minute(s)\n"
        f"Extra blocked domains: {len(cfg['extra_domains'])}"
    )


class ChannelSettingsPanelView(OwnerPanelView):
    """Pick a channel setting and the channel it should use."""

    panel_title = "📌 Channel settings"
    hint = "Pick the setting, then pick a channel below to save it."

    def __init__(self, author_id: int, guild_id: int):
        super().__init__(author_id, close_row=2)
        self.guild_id = guild_id
        self.target = SETTING_TARGETS[0]["key"]

        self.target_select = discord.ui.Select(
            placeholder="Setting to change",
            options=[
                discord.SelectOption(label=spec["label"], value=spec["key"])
                for spec in SETTING_TARGETS
            ],
            row=0,
        )
        self.target_select.callback = self.pick_target
        self.add_item(self.target_select)

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Pick a channel to save it",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            row=1,
        )
        self.channel_select.callback = self.assign_channel
        self.add_item(self.channel_select)
        self.refresh_clear_button()

    def current_spec(self) -> dict:
        return next(spec for spec in SETTING_TARGETS if spec["key"] == self.target)

    def summary(self) -> str:
        return channel_settings_summary(self.guild_id)

    def panel_embed(self) -> discord.Embed:
        spec = self.current_spec()
        current = format_setting_value(get_setting_target_value(self.guild_id, spec))
        embed = discord.Embed(
            title=self.panel_title,
            description=(
                f"{self.summary()}\n\n"
                f"**Selected setting:** {spec['label']}\n"
                f"**Current value:** {current}\n\n"
                f"{self.hint}"
            ),
            color=discord.Color.dark_theme(),
        )
        embed.set_footer(
            text="Only this moderator can use this panel. Every change is sent to the mod-log channel."
        )
        return embed

    def refresh_clear_button(self):
        self.clear_button.disabled = not self.current_spec()["guild_scoped"]

    async def pick_target(self, interaction: discord.Interaction):
        self.target = self.target_select.values[0]
        self.refresh_clear_button()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def assign_channel(self, interaction: discord.Interaction):
        spec = self.current_spec()
        channel_id = int(self.channel_select.values[0].id)
        # Defer first, so deleting the old honeypot message and posting a new one
        # never hits the 3 second interaction limit.
        await interaction.response.defer()
        old_hp_channel_id = 0
        old_hp_msg_id = 0
        if spec["key"] == HONEYPOT_CHANNEL_KEY:
            old_hp_channel_id = get_guild_setting(self.guild_id, HONEYPOT_CHANNEL_KEY)
            old_hp_msg_id = get_guild_setting(self.guild_id, HONEYPOT_MESSAGE_KEY)
        if spec["guild_scoped"]:
            set_guild_setting(self.guild_id, spec["key"], channel_id)
        else:
            set_setting(spec["key"], channel_id)
        if spec["key"] == HONEYPOT_CHANNEL_KEY:
            if old_hp_msg_id:
                old_hp_channel = interaction.guild.get_channel(old_hp_channel_id) if interaction.guild else None
                if old_hp_channel is not None:
                    try:
                        old_hp_msg = await old_hp_channel.fetch_message(old_hp_msg_id)
                        await old_hp_msg.delete()
                    except (discord.HTTPException, discord.NotFound):
                        pass
            hp_channel = interaction.guild.get_channel(channel_id) if interaction.guild else None
            if hp_channel is not None:
                hp_count = get_guild_setting(self.guild_id, HONEYPOT_BAN_COUNT_KEY)
                hp_embed = discord.Embed(
                    description=(
                        "# 🚨 DO NOT POST IN THIS CHANNEL 🚨\n"
                        "**This is a monitored spam-trap channel.**\n"
                        "Any message sent here triggers an automatic **BAN**.\n"
                        f"**bans triggered:** {hp_count}"
                    ),
                    color=discord.Color.red(),
                )
                try:
                    hp_msg = await hp_channel.send(embed=hp_embed)
                    set_guild_setting(self.guild_id, HONEYPOT_MESSAGE_KEY, hp_msg.id)
                except discord.HTTPException:
                    pass
        await log_setting_change(
            interaction, "Server setting changed",
            [(spec["label"], f"Set to <#{channel_id}>")]
        )
        await interaction.edit_original_response(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Back to Settings", style=discord.ButtonStyle.secondary, row=3)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Clear Setting", style=discord.ButtonStyle.secondary, row=2)
    async def clear_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        spec = self.current_spec()
        if not spec["guild_scoped"]:
            return await interaction.response.send_message(
                "This setting needs a channel. Pick a guild-scoped setting to clear one.",
                ephemeral=True
            )
        await interaction.response.defer()
        if spec["key"] == HONEYPOT_CHANNEL_KEY:
            old_msg_id = get_guild_setting(self.guild_id, HONEYPOT_MESSAGE_KEY)
            old_channel_id = get_guild_setting(self.guild_id, HONEYPOT_CHANNEL_KEY)
            if old_msg_id and old_channel_id:
                old_channel = interaction.guild.get_channel(old_channel_id) if interaction.guild else None
                if old_channel is not None:
                    try:
                        old_msg = await old_channel.fetch_message(old_msg_id)
                        await old_msg.delete()
                    except (discord.HTTPException, discord.NotFound):
                        pass
            set_guild_setting(self.guild_id, HONEYPOT_MESSAGE_KEY, 0)
        set_guild_setting(self.guild_id, spec["key"], 0)
        await log_setting_change(
            interaction, "Server setting cleared", [(spec["label"], "Cleared")]
        )
        await interaction.edit_original_response(embed=self.panel_embed(), view=self)


class SettingsPanelView(OwnerPanelView):
    """One panel for every server setting: channels, posting limits and economy."""

    panel_title = "⚙️ Server settings"

    def __init__(self, author_id: int, guild_id: int):
        super().__init__(author_id, close_row=3)
        self.guild_id = guild_id
        self.refresh_auto_reply_button()

    def auto_reply_status(self) -> str:
        if not AI_ENABLED:
            return "Off (no AI provider is configured)"
        return "On" if auto_reply_enabled(self.guild_id) else "Off"

    def refresh_auto_reply_button(self):
        on = AI_ENABLED and auto_reply_enabled(self.guild_id)
        self.auto_reply_button.label = f"Auto-Reply: {'On' if on else 'Off'}"
        self.auto_reply_button.style = (
            discord.ButtonStyle.success if on else discord.ButtonStyle.secondary
        )

    def panel_embed(self) -> discord.Embed:
        embed = discord.Embed(
            title=self.panel_title,
            description=(
                f"{build_settings_summary(self.guild_id)}\n"
                f"**AI auto-reply:** {self.auto_reply_status()}\n\n"
                "Pick a section below. Every change is sent to the mod-log channel."
            ),
            color=discord.Color.dark_theme(),
        )
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    @discord.ui.button(label="Auto-Reply: Off", style=discord.ButtonStyle.secondary, row=3)
    async def auto_reply_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        new_state = not auto_reply_enabled(self.guild_id)
        if new_state and not AI_ENABLED:
            return await interaction.response.send_message(
                "Auto-reply needs an AI provider. Set GROQ_API_KEY or GEMINI_API_KEY "
                "on the bot host, restart the bot, then press this button again.",
                ephemeral=True,
            )
        set_auto_reply_enabled(self.guild_id, new_state)
        await log_setting_change(
            interaction, "AI auto-reply changed",
            [("Auto-reply", "On" if new_state else "Off")],
        )
        self.refresh_auto_reply_button()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Channel Settings", style=discord.ButtonStyle.primary, row=2)
    async def channel_settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = ChannelSettingsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Marketplace Limits", style=discord.ButtonStyle.primary, row=2)
    async def posting_limits(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = MarketLimitsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Economy", style=discord.ButtonStyle.primary, row=2)
    async def economy_settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = EconomyConfigPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Auto-Mod", style=discord.ButtonStyle.primary, row=2)
    async def automod_settings(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = AutoModPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)


@bot.tree.command(name="settings", description="Open the panel for every server setting")
@staff_only()
async def settings_command(interaction: discord.Interaction):
    view = SettingsPanelView(interaction.user.id, interaction.guild.id)
    await interaction.response.send_message(embed=view.panel_embed(), view=view, ephemeral=True)


# MARKETPLACE LIMITS PANEL
MARKET_LIMIT_FIELDS = (
    {
        "key": "POST_COOLDOWN_HOURS", "label": "Cooldown between listings",
        "unit": "hour(s)", "default": DEFAULT_COOLDOWN_HOURS, "max": 8760,
        "field": "Cooldown in hours", "placeholder": "24. Use 0 to disable.",
    },
    {
        "key": "MAX_ACTIVE_POSTS", "label": "Max pending + live listings per user",
        "unit": "listing(s)", "default": DEFAULT_MAX_ACTIVE_POSTS, "max": 100,
        "field": "Max active listings", "placeholder": "3. Use 0 to disable.",
    },
    {
        "key": "POST_EXPIRY_DAYS", "label": "Live listing lifetime",
        "unit": "day(s)", "default": DEFAULT_EXPIRY_DAYS, "max": 3650,
        "field": "Expiry in days", "placeholder": "14. Use 0 to keep listings forever.",
    },
)


def get_market_limit_value(spec: dict) -> int:
    return get_setting(spec["key"], spec["default"])


def format_market_limit(spec: dict) -> str:
    value = get_market_limit_value(spec)
    if value == 0:
        return "**Off** (0)"
    return f"**{value} {spec['unit']}**"


class MarketLimitsModal(discord.ui.Modal, title="Marketplace posting limits"):
    def __init__(self, panel: "MarketLimitsPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        self.inputs = []
        for spec in MARKET_LIMIT_FIELDS:
            field = discord.ui.TextInput(
                label=spec["field"],
                placeholder=spec["placeholder"],
                default=str(get_market_limit_value(spec)),
                required=False,
                max_length=5,
            )
            self.inputs.append(field)
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        new_values = []
        for spec, field in zip(MARKET_LIMIT_FIELDS, self.inputs):
            text = field.value.strip()
            if not text:
                new_values.append(None)
                continue
            if not text.isdigit() or int(text) > spec["max"]:
                return await interaction.response.send_message(
                    f"**{spec['field']}** must be a whole number from 0 to {spec['max']}.",
                    ephemeral=True
                )
            new_values.append(int(text))

        changes = []
        for spec, value in zip(MARKET_LIMIT_FIELDS, new_values):
            if value is None:
                continue
            before = get_market_limit_value(spec)
            if before == value:
                continue
            set_setting(spec["key"], value)
            changes.append((spec["label"], f"`{before}` → `{value}` {spec['unit']}"))

        if changes:
            await log_setting_change(interaction, "Marketplace limits changed", changes)

        self.panel.confirm_reset = False
        self.panel.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class MarketLimitsPanelView(OwnerPanelView):
    """Setup panel for marketplace posting limits. Only the caller can use it."""

    panel_title = "🛒 Marketplace posting limits"

    def __init__(self, author_id: int, guild_id: int = None):
        super().__init__(author_id, close_row=1)
        self.guild_id = guild_id
        self.confirm_reset = False

    def panel_embed(self) -> discord.Embed:
        lines = [
            f"**{spec['label']}:** {format_market_limit(spec)}"
            for spec in MARKET_LIMIT_FIELDS
        ]
        text = "\n".join(lines)
        text += (
            "\n\nA value of **0** turns that limit off. "
            "Press **Change Limits** to edit all three values at once. "
            "These defaults apply to every member who has no role override. "
            "Use `/marketadmin role-limits` to set different limits for a role."
        )
        if self.confirm_reset:
            text += "\n\n**Press Confirm reset again to restore the default values.**"
        embed = discord.Embed(
            title="🛒 Marketplace posting limits",
            description=text,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Only this moderator can use this panel.")
        return embed

    def refresh_buttons(self):
        self.reset_button.label = "Confirm reset" if self.confirm_reset else "Reset to Defaults"
        self.reset_button.style = (
            discord.ButtonStyle.danger if self.confirm_reset else discord.ButtonStyle.secondary
        )

    @discord.ui.button(label="Change Limits", style=discord.ButtonStyle.primary)
    async def change_limits(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.confirm_reset = False
        self.refresh_buttons()
        await interaction.response.send_modal(MarketLimitsModal(self))

    @discord.ui.button(label="Back to Settings", style=discord.ButtonStyle.secondary, row=2)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.guild_id is None:
            return await interaction.response.send_message(
                "Run `/settings` to open the full settings panel.", ephemeral=True
            )
        view = SettingsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)

    @discord.ui.button(label="Reset to Defaults", style=discord.ButtonStyle.secondary)
    async def reset_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.confirm_reset:
            self.confirm_reset = True
            self.refresh_buttons()
            return await interaction.response.edit_message(
                embed=self.panel_embed(), view=self
            )
        before = {spec["key"]: get_market_limit_value(spec) for spec in MARKET_LIMIT_FIELDS}
        for spec in MARKET_LIMIT_FIELDS:
            set_setting(spec["key"], spec["default"])
        changes = [
            (spec["label"], f"`{before[spec['key']]}` → `{spec['default']}` {spec['unit']}")
            for spec in MARKET_LIMIT_FIELDS if before[spec["key"]] != spec["default"]
        ] or [("Result", "All limits were already at their default values.")]
        await log_setting_change(interaction, "Marketplace limits reset", changes)
        self.confirm_reset = False
        self.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)


# AUTO-MOD PANEL
class AutoModLimitsModal(discord.ui.Modal, title="Auto-Mod limits"):
    def __init__(self, panel: "AutoModPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        cfg = automod.get_config(panel.guild_id)
        self.flood_input = discord.ui.TextInput(
            label=f"Flood limit (messages per {automod.FLOOD_WINDOW_SECONDS} seconds)",
            default=str(cfg["flood_limit"]),
            required=True,
            max_length=2,
        )
        self.timeout_input = discord.ui.TextInput(
            label="Timeout duration in minutes",
            default=str(cfg["timeout_minutes"]),
            required=True,
            max_length=5,
        )
        self.add_item(self.flood_input)
        self.add_item(self.timeout_input)

    async def on_submit(self, interaction: discord.Interaction):
        flood_text = self.flood_input.value.strip()
        timeout_text = self.timeout_input.value.strip()
        if not flood_text.isdigit() or not (
            automod.MIN_FLOOD_LIMIT <= int(flood_text) <= automod.MAX_FLOOD_LIMIT
        ):
            return await interaction.response.send_message(
                f"**Flood limit** must be a whole number from {automod.MIN_FLOOD_LIMIT} "
                f"to {automod.MAX_FLOOD_LIMIT}.",
                ephemeral=True,
            )
        if not timeout_text.isdigit() or not (
            automod.MIN_TIMEOUT_MINUTES <= int(timeout_text) <= automod.MAX_TIMEOUT_MINUTES
        ):
            return await interaction.response.send_message(
                f"**Timeout** must be a whole number of minutes from "
                f"{automod.MIN_TIMEOUT_MINUTES} to {automod.MAX_TIMEOUT_MINUTES:,}.",
                ephemeral=True,
            )

        before = automod.get_config(self.panel.guild_id)
        automod.update_config(
            self.panel.guild_id,
            flood_limit=int(flood_text),
            timeout_minutes=int(timeout_text),
        )
        after = automod.get_config(self.panel.guild_id)
        changes = []
        if before["flood_limit"] != after["flood_limit"]:
            changes.append((
                "Flood limit",
                f"`{before['flood_limit']}` → `{after['flood_limit']}` messages / "
                f"{automod.FLOOD_WINDOW_SECONDS} seconds",
            ))
        if before["timeout_minutes"] != after["timeout_minutes"]:
            changes.append((
                "Timeout",
                f"`{before['timeout_minutes']}` → `{after['timeout_minutes']}` minute(s)",
            ))
        if changes:
            await log_setting_change(interaction, "Auto-Mod settings changed", changes)
        self.panel.refresh_buttons()
        await interaction.response.edit_message(
            embed=self.panel.panel_embed(), view=self.panel
        )


class AutoModDomainsModal(discord.ui.Modal, title="Auto-Mod extra blocked domains"):
    def __init__(self, panel: "AutoModPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        domains = automod.get_extra_domains(panel.guild_id)
        self.domains_input = discord.ui.TextInput(
            label="Domains (one per line or comma separated)",
            style=discord.TextStyle.paragraph,
            default="\n".join(domains),
            required=False,
            max_length=2000,
        )
        self.add_item(self.domains_input)

    async def on_submit(self, interaction: discord.Interaction):
        domains, invalid = automod.parse_domains_text(self.domains_input.value)
        if invalid:
            return await interaction.response.send_message(
                "Invalid domain(s): " + ", ".join(f"`{token}`" for token in invalid[:10]),
                ephemeral=True,
            )
        before = automod.get_extra_domains(self.panel.guild_id)
        automod.set_extra_domains(self.panel.guild_id, domains)
        after = automod.get_extra_domains(self.panel.guild_id)
        if before == after:
            changes = [("Result", "No domains changed.")]
        else:
            changes = [(
                "Extra blocked domains",
                f"`{', '.join(before) or 'None'}` → `{', '.join(after) or 'None'}`",
            )]
        await log_setting_change(interaction, "Auto-Mod settings changed", changes)
        self.panel.refresh_buttons()
        await interaction.response.edit_message(
            embed=self.panel.panel_embed(), view=self.panel
        )


class AutoModPanelView(OwnerPanelView):
    """Setup panel for automatic spam and dangerous-link moderation."""

    panel_title = "🛡️ Auto-Mod"

    def __init__(self, author_id: int, guild_id: int):
        super().__init__(author_id, close_row=4)
        self.guild_id = guild_id

        self.channel_select = discord.ui.ChannelSelect(
            placeholder="Pick channels to exclude (replaces the list)",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
            min_values=1,
            max_values=25,
            row=0,
        )
        self.channel_select.callback = self.pick_channels
        self.add_item(self.channel_select)

        self.role_select = discord.ui.RoleSelect(
            placeholder="Pick roles to exclude (replaces the list)",
            min_values=1,
            max_values=25,
            row=1,
        )
        self.role_select.callback = self.pick_roles
        self.add_item(self.role_select)
        self.refresh_buttons()

    def panel_embed(self) -> discord.Embed:
        cfg = automod.get_config(self.guild_id)
        text = automod.describe_config(cfg)
        text += (
            "\n\nAdministrators and members with Manage Messages are always exempt. "
            "Pick channels or roles below to replace the excluded lists. "
            "Spam gets deleted, a timeout and a mod-log entry. Dangerous links get "
            "deleted, a reply and a mod-log entry."
        )
        embed = discord.Embed(
            title=self.panel_title,
            description=text,
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text="Only this moderator can use this panel. Every change is sent to the mod-log channel."
        )
        return embed

    def refresh_buttons(self):
        cfg = automod.get_config(self.guild_id)
        if cfg["enabled"]:
            self.toggle_button.label = "Turn Off"
            self.toggle_button.style = discord.ButtonStyle.danger
        else:
            self.toggle_button.label = "Turn On"
            self.toggle_button.style = discord.ButtonStyle.success

    @staticmethod
    def _format_ids(ids, kind: str) -> str:
        if not ids:
            return "None"
        prefix = "#" if kind == "channel" else "@&"
        return ", ".join(f"<{prefix}{item}>" if kind == "role" else f"<#{item}>" for item in ids)

    async def pick_channels(self, interaction: discord.Interaction):
        before = automod.get_config(self.guild_id)["excluded_channels"]
        selected = [int(value.id) for value in self.channel_select.values]
        automod.update_config(self.guild_id, excluded_channels=selected)
        await log_setting_change(
            interaction, "Auto-Mod settings changed",
            [("Excluded channels", f"{self._format_ids(before, 'channel')} → {self._format_ids(selected, 'channel')}")],
        )
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    async def pick_roles(self, interaction: discord.Interaction):
        before = automod.get_config(self.guild_id)["excluded_roles"]
        selected = [int(value.id) for value in self.role_select.values]
        automod.update_config(self.guild_id, excluded_roles=selected)
        await log_setting_change(
            interaction, "Auto-Mod settings changed",
            [("Excluded roles", f"{self._format_ids(before, 'role')} → {self._format_ids(selected, 'role')}")],
        )
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Turn Off", style=discord.ButtonStyle.danger, row=2)
    async def toggle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = automod.get_config(self.guild_id)
        new_state = not cfg["enabled"]
        automod.update_config(self.guild_id, enabled=new_state)
        await log_setting_change(
            interaction, "Auto-Mod settings changed",
            [("Status", "On" if new_state else "Off")],
        )
        self.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Change Limits", style=discord.ButtonStyle.primary, row=2)
    async def limits_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AutoModLimitsModal(self))

    @discord.ui.button(label="Extra Domains", style=discord.ButtonStyle.secondary, row=2)
    async def domains_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AutoModDomainsModal(self))

    @discord.ui.button(label="Clear Exclusions", style=discord.ButtonStyle.secondary, row=3)
    async def clear_exclusions(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = automod.get_config(self.guild_id)
        if not cfg["excluded_channels"] and not cfg["excluded_roles"]:
            return await interaction.response.send_message(
                "No excluded channels or roles.", ephemeral=True
            )
        automod.update_config(self.guild_id, excluded_channels=[], excluded_roles=[])
        await log_setting_change(
            interaction, "Auto-Mod settings changed",
            [("Exclusions", "Cleared all excluded channels and roles")],
        )
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Back to Settings", style=discord.ButtonStyle.secondary, row=3)
    async def back_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = SettingsPanelView(self.author_id, self.guild_id)
        await interaction.response.edit_message(embed=view.panel_embed(), view=view)


@bot.tree.command(name="automod_blocklist", description="View, add, or remove Auto-Mod blocked domains")
@app_commands.describe(
    action="View the blocklist, add a domain, or remove a domain",
    domain="Domain to add or remove (for Add and Remove)",
)
@app_commands.choices(action=[
    app_commands.Choice(name="View", value="view"),
    app_commands.Choice(name="Add", value="add"),
    app_commands.Choice(name="Remove", value="remove"),
])
@staff_only()
async def automod_blocklist_command(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    domain: str = None,
):
    act = action.value
    description = "Pick **Add** or **Remove** and give a domain."
    if act in ("add", "remove"):
        if not domain:
            return await interaction.response.send_message(
                "Give a domain. Example: `/manage blocklist action:Add domain:example.com`.",
                ephemeral=True,
            )
        if act == "add":
            ok, description, clean = automod.add_blocked_domain(interaction.guild.id, domain)
        else:
            ok, description, clean = automod.remove_blocked_domain(interaction.guild.id, domain)
        if not ok:
            return await interaction.response.send_message(description, ephemeral=True)
        extra_now = automod.get_extra_domains(interaction.guild.id)
        await audit.log_interaction(
            interaction, "Auto-Mod blocklist changed",
            [
                ("Action", "Add" if act == "add" else "Remove"),
                ("Domain", f"`{clean}`"),
                ("Extra domains", ", ".join(f"`{d}`" for d in extra_now) or "None"),
            ],
        )

    extra = automod.get_extra_domains(interaction.guild.id)
    embed = discord.Embed(
        title="Auto-Mod blocklist",
        description=description,
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="Built-in domains",
        value=", ".join(f"`{d}`" for d in sorted(automod.BUILTIN_DOMAINS))[:1024] or "None",
        inline=False,
    )
    embed.add_field(
        name="Extra domains",
        value=", ".join(f"`{d}`" for d in extra)[:1024] or "None",
        inline=False,
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


# MARKETPLACE ROLE LIMITS PANEL
def format_role_limit_value(spec: dict, value) -> str:
    if value is None:
        return f"Server default ({get_market_limit_value(spec)} {spec['unit']})"
    if value == 0:
        return "**Off** (0)"
    return f"**{value} {spec['unit']}**"


def format_role_limit_change(spec: dict, value) -> str:
    if value is None:
        return f"Server default (`{get_market_limit_value(spec)}` {spec['unit']})"
    if value == 0:
        return "Off (0)"
    return f"`{value}` {spec['unit']}"


class MarketRoleLimitModal(discord.ui.Modal, title="Marketplace limits for this role"):
    def __init__(self, panel: "MarketRoleLimitsPanelView"):
        super().__init__(timeout=600)
        self.panel = panel
        current = panel.current_override_values()
        self.inputs = []
        for spec, value in zip(MARKET_LIMIT_FIELDS, current):
            field = discord.ui.TextInput(
                label=spec["field"],
                placeholder=f"Empty = server default ({get_market_limit_value(spec)}). 0 = off.",
                default="" if value is None else str(value),
                required=False,
                max_length=5,
            )
            self.inputs.append(field)
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        new_values = []
        for spec, field in zip(MARKET_LIMIT_FIELDS, self.inputs):
            text = field.value.strip()
            if not text:
                new_values.append(None)
                continue
            if not text.isdigit() or int(text) > spec["max"]:
                return await interaction.response.send_message(
                    f"**{spec['field']}** must be a whole number from 0 to {spec['max']}, or empty.",
                    ephemeral=True
                )
            new_values.append(int(text))

        before = self.panel.current_override_values()
        if all(value is None for value in new_values):
            remove_market_role_override(self.panel.role_id)
        else:
            set_market_role_override(self.panel.role_id, self.panel.guild_id, *new_values)
        changes = []
        for spec, old, new in zip(MARKET_LIMIT_FIELDS, before, new_values):
            if old == new:
                continue
            changes.append(
                (spec["label"], f"{format_role_limit_change(spec, old)} → {format_role_limit_change(spec, new)}")
            )
        if changes:
            await log_setting_change(
                interaction, "Marketplace role limits changed",
                [("Role", f"<@&{self.panel.role_id}>")] + changes
            )

        self.panel.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel.panel_embed(), view=self.panel)


class MarketRoleLimitsPanelView(OwnerPanelView):
    """Private panel for marketplace limits that apply to one role."""

    panel_title = "🛒 Marketplace role limits"

    def __init__(self, author_id: int, guild: discord.Guild):
        super().__init__(author_id, close_row=2)
        self.guild = guild
        self.guild_id = guild.id
        self.role_id = None
        self.role_select = discord.ui.RoleSelect(placeholder="Pick a role to set limits", row=0)
        self.role_select.callback = self.pick_role
        self.add_item(self.role_select)
        self.refresh_buttons()

    def current_override_values(self):
        if not self.role_id:
            return (None, None, None)
        row = get_market_role_override(self.role_id)
        return row[1:] if row else (None, None, None)

    def role_limits_lines(self, role_id: int) -> str:
        row = get_market_role_override(role_id)
        values = row[1:] if row else (None, None, None)
        return "\n".join(
            f"- {spec['label']}: {format_role_limit_value(spec, value)}"
            for spec, value in zip(MARKET_LIMIT_FIELDS, values)
        )

    def overrides_summary(self) -> str:
        overrides = get_market_role_overrides(self.guild_id)
        if not overrides:
            return "No role limits yet."
        lines = []
        for role_id, cooldown, max_active, expiry in overrides:
            role = self.guild.get_role(role_id)
            name = role.mention if role else f"Deleted role (`{role_id}`)"
            parts = []
            for spec, value in zip(MARKET_LIMIT_FIELDS, (cooldown, max_active, expiry)):
                if value is None:
                    continue
                parts.append("Off" if value == 0 else f"{value} {spec['unit']}")
            lines.append(f"- {name}: " + (", ".join(parts) if parts else "Server default"))
        return "\n".join(lines)

    def panel_embed(self) -> discord.Embed:
        default_lines = "\n".join(
            f"- {spec['label']}: {format_market_limit(spec)}" for spec in MARKET_LIMIT_FIELDS
        )
        if self.role_id:
            role = self.guild.get_role(self.role_id)
            selected = role.mention if role else f"`{self.role_id}`"
            selected_text = (
                f"**Selected role:** {selected}\n"
                f"{self.role_limits_lines(self.role_id)}\n\n"
                "Press **Edit Limits** to change this role. Leave a field empty to use the server default. "
                "Set a value to `0` to turn that limit off for this role."
            )
        else:
            selected_text = "Pick a role below to view or edit its limits."
        text = (
            f"**Server defaults** (change in `/settings` > **Marketplace Limits**)\n{default_lines}\n\n"
            f"**Role limits in this server**\n{self.overrides_summary()}\n\n"
            f"{selected_text}\n\n"
            "If a member has more than one role with limits, the highest role in the server role list wins."
        )
        embed = discord.Embed(
            title=self.panel_title,
            description=text,
            color=discord.Color.blurple(),
        )
        embed.set_footer(
            text="Only this moderator can use this panel. Every change is sent to the mod-log channel."
        )
        return embed

    def refresh_buttons(self):
        self.edit_button.disabled = not self.role_id
        self.remove_button.disabled = not self.role_id or get_market_role_override(self.role_id) is None

    async def pick_role(self, interaction: discord.Interaction):
        self.role_id = int(self.role_select.values[0].id)
        self.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)

    @discord.ui.button(label="Edit Limits", style=discord.ButtonStyle.primary, row=1)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.role_id:
            return await interaction.response.send_message("Pick a role first.", ephemeral=True)
        await interaction.response.send_modal(MarketRoleLimitModal(self))

    @discord.ui.button(label="Remove Role Limits", style=discord.ButtonStyle.danger, row=1)
    async def remove_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.role_id:
            return await interaction.response.send_message("Pick a role first.", ephemeral=True)
        if get_market_role_override(self.role_id) is None:
            return await interaction.response.send_message(
                "This role has no limits to remove.", ephemeral=True
            )
        remove_market_role_override(self.role_id)
        await log_setting_change(
            interaction, "Marketplace role limits removed",
            [("Role", f"<@&{self.role_id}> now uses the server defaults again.")]
        )
        self.refresh_buttons()
        await interaction.response.edit_message(embed=self.panel_embed(), view=self)


@bot.tree.command(name="market_role_limits", description="Open the panel for marketplace limits per role")
@staff_only()
async def market_role_limits_command(interaction: discord.Interaction):
    view = MarketRoleLimitsPanelView(interaction.user.id, interaction.guild)
    await interaction.response.send_message(embed=view.panel_embed(), view=view, ephemeral=True)


# BOT EVENTS

def _instructor_channel_id(interaction: discord.Interaction) -> int:
    """Channel id that holds the active Instructor state.

    A class started with /class start is stored under the voice channel id, so
    while the bot is in voice we use that channel; otherwise the text channel.
    """
    session = rds_voice.get(interaction.guild.id) if interaction.guild else None
    if session and session.channel is not None:
        return session.channel.id
    return interaction.channel.id


@bot.tree.command(name="teacher_join", description="Make the RDS AI Instructor join your voice channel")
@staff_only()
async def teacher_join(interaction: discord.Interaction):
    if not interaction.guild:
        return await interaction.response.send_message("This command only works in a server.", ephemeral=True)
    if not interaction.user.voice or not interaction.user.voice.channel:
        return await interaction.response.send_message("Join a voice channel first.", ephemeral=True)
    channel = interaction.user.voice.channel
    await interaction.response.defer(ephemeral=True, thinking=True)
    async def on_utterance(user, text):
        if rds_instructor._state(channel.id).get("quiz"):
            reply = await rds_quiz.answer_quiz(channel.id, user, text)
        else:
            reply = await rds_instructor.respond(channel.id, user, text)
        session = rds_voice.get(interaction.guild.id)
        if session:
            await session.speak(reply, "en")
        try:
            await channel.send(f"**{getattr(user,'display_name',user)}:** {text}\n**Instructor:** {reply}")
        except Exception:
            pass
    try:
        await rds_voice.join(channel, on_utterance)
        await interaction.followup.send(f"Joined {channel.mention}.", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"Failed to join: {e}", ephemeral=True)


@bot.tree.command(name="teacher_leave", description="Make the RDS AI Instructor leave the voice channel")
@staff_only()
async def teacher_leave(interaction: discord.Interaction):
    if not interaction.guild:
        return await interaction.response.send_message("This command only works in a server.", ephemeral=True)
    await interaction.response.defer(ephemeral=True, thinking=True)
    ok = await rds_voice.leave(interaction.guild.id)
    if ok:
        await interaction.followup.send("Left the voice channel.", ephemeral=True)
    else:
        await interaction.followup.send("Not in a voice channel.", ephemeral=True)


_teacher_ask_times: dict[int, list[float]] = {}
TEACHER_ASK_LIMIT = 5
TEACHER_ASK_WINDOW = 60.0


@bot.tree.command(name="teacher_ask", description="Ask the RDS AI Instructor a question")
@discord.app_commands.describe(question="Your question")
async def teacher_ask(interaction: discord.Interaction, question: str):
    now = time.time()
    times = [t for t in _teacher_ask_times.get(interaction.user.id, []) if now - t < TEACHER_ASK_WINDOW]
    if len(times) >= TEACHER_ASK_LIMIT:
        wait = int(TEACHER_ASK_WINDOW - (now - times[0])) + 1
        return await interaction.response.send_message(
            f"You are asking too fast. Try again in {wait} seconds.", ephemeral=True
        )
    times.append(now)
    _teacher_ask_times[interaction.user.id] = times
    await interaction.response.defer()
    channel_id = interaction.channel.id
    reply = await rds_instructor.respond(channel_id, interaction.user, question)
    # Discord rejects messages longer than 2000 characters.
    reply = reply or "I couldn't come up with an answer. Please try again."
    for start in range(0, len(reply), 2000):
        await interaction.followup.send(reply[start:start + 2000])


@bot.tree.command(name="teacher_mode", description="Change the AI Instructor mode")
@discord.app_commands.describe(mode="teaching, discussion, or exam")
@staff_only()
async def teacher_mode(interaction: discord.Interaction, mode: str):
    ok = rds_instructor.set_mode(_instructor_channel_id(interaction), mode)
    if ok:
        await interaction.response.send_message(f"Mode set to **{mode}**.", ephemeral=True)
    else:
        await interaction.response.send_message("Invalid mode. Use: teaching, discussion, exam.", ephemeral=True)


@bot.tree.command(name="teacher_status", description="Show RDS AI Instructor status")
async def teacher_status(interaction: discord.Interaction):
    mode = rds_instructor.get_mode(_instructor_channel_id(interaction))
    session = rds_voice.get(interaction.guild.id) if interaction.guild else None
    in_voice = bool(session and session.vc and session.vc.is_connected())
    embed = discord.Embed(title="RDS AI Instructor Status", color=discord.Color.blurple())
    embed.add_field(name="Mode", value=mode, inline=True)
    embed.add_field(name="In voice", value="Yes" if in_voice else "No", inline=True)
    embed.add_field(name="AI enabled", value="Yes" if __import__("chat").AI_ENABLED else "No", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="class_start", description="Start an RDS AI Instructor class session")
@discord.app_commands.describe(subject="Subject name", material_id="Optional material ID from /material list", title="Lesson title")
@staff_only()
async def class_start(interaction: discord.Interaction, subject: str, material_id: int = 0, title: str = ""):
    if not interaction.guild:
        return await interaction.response.send_message("This command only works in a server.", ephemeral=True)
    if not interaction.user.voice or not interaction.user.voice.channel:
        return await interaction.response.send_message("Join a voice channel first so the class has a room.", ephemeral=True)
    channel = interaction.user.voice.channel
    await interaction.response.defer(ephemeral=True, thinking=True)
    material_text = ""
    if material_id:
        m = rds_kb.get_material(material_id)
        if m:
            material_text = m["content"]
            subject = subject or m["subject"]
    lesson_title = title or subject
    rds_instructor.start_lesson(channel.id, subject, lesson_title, material_text)
    material_warning = ""
    if len(material_text) > rds_instructor.MATERIAL_CHAR_LIMIT:
        material_warning = (
            f"\nNote: the material has {len(material_text)} characters. Only the first "
            f"{rds_instructor.MATERIAL_CHAR_LIMIT} characters are sent to the AI."
        )
    async def on_utterance(user, text):
        if rds_instructor._state(channel.id).get("quiz"):
            reply = await rds_quiz.answer_quiz(channel.id, user, text)
        else:
            reply = await rds_instructor.respond(channel.id, user, text)
        session = rds_voice.get(interaction.guild.id)
        if session:
            await session.speak(reply, "en")
        try:
            await channel.send(f"**{getattr(user,'display_name',user)}:** {text}\n**Instructor:** {reply}")
        except Exception:
            pass
    try:
        session = await rds_voice.join(channel, on_utterance)
    except Exception as e:
        await interaction.followup.send(f"Could not join voice: {e}", ephemeral=True)
        return
    # Record attendance for everyone already in the class voice channel.
    session.attended.clear()
    for member in list(channel.members):
        if member.bot or member.id in session.attended:
            continue
        try:
            rds_lessons.record_attendance(interaction.guild.id, channel.id, member.id)
            session.attended.add(member.id)
        except Exception as e:
            print(f"Attendance record failed for {member.id}: {e}")
    intro = await rds_instructor.respond(channel.id, interaction.user,
        f"Please introduce today's lesson on {subject} and greet the class.")
    session = rds_voice.get(interaction.guild.id)
    if session:
        await session.speak(intro, "en")
    await interaction.followup.send(
        f"Class started in {channel.mention}. Subject: **{subject}**.\n{intro}{material_warning}",
        ephemeral=True
    )


@bot.tree.command(name="class_end", description="End the current RDS class session")
@staff_only()
async def class_end(interaction: discord.Interaction):
    if not interaction.guild:
        return await interaction.response.send_message("This command only works in a server.", ephemeral=True)
    await interaction.response.defer(ephemeral=True, thinking=True)
    channel_id = _instructor_channel_id(interaction)
    if channel_id in rds_instructor._sessions:
        summary = await rds_instructor.respond(channel_id, interaction.user,
            "Summarize today's lesson in a few bullet points.")
        rds_instructor.save_summary(channel_id, summary)
        rds_instructor.end_lesson(channel_id)
        await rds_voice.leave(interaction.guild.id)
        await interaction.followup.send(f"Class ended.\n{summary}", ephemeral=True)
    else:
        await rds_voice.leave(interaction.guild.id)
        await interaction.followup.send("No active class in this channel.", ephemeral=True)


async def _end_instructor_session(guild_id: int, channel_id: int | None = None):
    """End the class, clear its state and make the bot leave voice."""
    session = rds_voice.get(guild_id)
    cid = channel_id
    if session and session.channel is not None:
        cid = session.channel.id
    if cid is not None and cid in rds_instructor._sessions:
        rds_instructor.end_lesson(cid)
    if session is not None:
        await rds_voice.leave(guild_id)


@bot.event
async def on_voice_state_update(member, before, after):
    guild = member.guild
    if guild is None:
        return
    session = rds_voice.get(guild.id)
    if session is None or session.channel is None:
        return
    channel_id = session.channel.id

    # Bot kicked, disconnected or moved to another channel.
    if member.id == bot.user.id:
        if after.channel is None or after.channel.id != channel_id:
            print(f"[instructor] bot left voice unexpectedly in guild {guild.id}; ending session", flush=True)
            await _end_instructor_session(guild.id, channel_id)
        return

    channel = guild.get_channel(channel_id) or session.channel
    channel_id = channel.id

    joined = after.channel is not None and after.channel.id == channel_id and (
        before.channel is None or before.channel.id != channel_id
    )
    left = before.channel is not None and before.channel.id == channel_id and (
        after.channel is None or after.channel.id != channel_id
    )

    if joined:
        st = rds_instructor._sessions.get(channel_id)
        if st and st.get("lesson_title") and member.id not in session.attended:
            try:
                rds_lessons.record_attendance(guild.id, channel_id, member.id)
                session.attended.add(member.id)
            except Exception as e:
                print(f"Attendance record failed for {member.id}: {e}")
        return

    if left:
        remaining = [m for m in channel.members if not m.bot]
        if not remaining:
            print(f"[instructor] voice channel {channel_id} is empty; ending session", flush=True)
            await _end_instructor_session(guild.id, channel_id)


@bot.tree.command(name="material_upload", description="Upload a learning material for the RDS AI Instructor")
@discord.app_commands.describe(subject="Subject name", title="Material title", file="Text file (txt/md)")
@staff_only()
async def material_upload(interaction: discord.Interaction, subject: str, title: str, file: discord.Attachment):
    await interaction.response.defer(ephemeral=True)
    try:
        data = await file.read()
        text = data.decode("utf-8", errors="replace")
    except Exception as e:
        return await interaction.followup.send(f"Could not read file: {e}", ephemeral=True)
    mid = rds_kb.add_material(subject, title, text)
    msg = f"Material uploaded (ID {mid}) for subject **{subject}**."
    if len(text) > rds_instructor.MATERIAL_CHAR_LIMIT:
        msg += (
            f"\nNote: the file has {len(text)} characters. Only the first "
            f"{rds_instructor.MATERIAL_CHAR_LIMIT} characters are sent to the AI."
        )
    await interaction.followup.send(msg, ephemeral=True)


@bot.tree.command(name="material_list", description="List RDS learning materials")
@discord.app_commands.describe(subject="Optional subject filter")
async def material_list(interaction: discord.Interaction, subject: str = ""):
    mats = rds_kb.list_materials(subject or None)
    if not mats:
        return await interaction.response.send_message("No materials found.", ephemeral=True)
    lines = [f"`{m['id']}` [{m['subject']}] {m['title']}" for m in mats]
    text = "\n".join(lines)
    if len(text) > 1900:
        text = text[:1900] + "..."
    await interaction.response.send_message(text, ephemeral=True)


@bot.tree.command(name="material_remove", description="Remove a learning material by ID")
@discord.app_commands.describe(material_id="Material ID")
@staff_only()
async def material_remove(interaction: discord.Interaction, material_id: int):
    ok = rds_kb.remove_material(material_id)
    if ok:
        await interaction.response.send_message(f"Removed material {material_id}.", ephemeral=True)
    else:
        await interaction.response.send_message("Material not found.", ephemeral=True)


@bot.tree.command(name="quiz_start", description="Start a quiz in the current channel")
@discord.app_commands.describe(subject="Subject", material_id="Optional material ID")
@staff_only()
async def quiz_start(interaction: discord.Interaction, subject: str, material_id: int = 0):
    await interaction.response.defer()
    material_text = ""
    if material_id:
        m = rds_kb.get_material(material_id)
        if m:
            material_text = m["content"]
            subject = subject or m["subject"]
    q = await rds_quiz.start_quiz(interaction.channel.id, subject, material_text)
    await interaction.followup.send(q)


@bot.tree.command(name="quiz_stop", description="Stop the current quiz")
@staff_only()
async def quiz_stop(interaction: discord.Interaction):
    msg = rds_quiz.stop_quiz(interaction.channel.id)
    await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="quiz_results", description="Show quiz results")
async def quiz_results(interaction: discord.Interaction):
    msg = rds_quiz.results(interaction.channel.id)
    await interaction.response.send_message(msg, ephemeral=True)


@bot.tree.command(name="quiz_answer", description="Submit a quiz answer")
@discord.app_commands.describe(answer="Your answer")
async def quiz_answer(interaction: discord.Interaction, answer: str):
    await interaction.response.defer()
    reply = await rds_quiz.answer_quiz(interaction.channel.id, interaction.user, answer)
    await interaction.followup.send(reply)


@bot.tree.command(name="material_assign", description="Assign a material to a subject")
@discord.app_commands.describe(material_id="Material ID", subject="Subject name")
@staff_only()
async def material_assign(interaction: discord.Interaction, material_id: int, subject: str):
    m = rds_kb.get_material(material_id)
    if not m:
        return await interaction.response.send_message("Material not found.", ephemeral=True)
    # Update subject by re-inserting? Simpler: remove and re-add with new subject.
    rds_kb.remove_material(material_id)
    new_id = rds_kb.add_material(subject, m["title"], m["content"])
    await interaction.response.send_message(f"Material reassigned to **{subject}** (new ID {new_id}).", ephemeral=True)


@bot.event
async def sync_commands_if_changed():
    """Sync the slash commands only when their definitions differ from the last sync."""
    payload = [command.to_dict(bot.tree) for command in bot.tree.get_commands()]
    digest = hashlib.sha256(json.dumps(
        [bot.application_id, payload], sort_keys=True).encode()).hexdigest()
    if get_text_setting("command_sync_hash") == digest and os.getenv("FORCE_SYNC") != "1":
        print("Commands unchanged, sync skipped.")
        return
    synced = await bot.tree.sync()
    set_text_setting("command_sync_hash", digest)
    print(f"Synced {len(synced)} top-level command(s).")


async def setup_hook():
    # Runs once per start (on_ready runs again after every reconnect).
    school.register_views(bot)
    try:
        await sync_commands_if_changed()
    except Exception as e:
        print(f"Failed to sync commands: {e}")


@bot.event
async def on_ready():
    school.start(bot)
    # Member lama yang belum punya Student ID diberi nomor sesuai urutan join.
    for guild in bot.guilds:
        try:
            await sync_student_ids(guild)
        except Exception as e:
            print(f"Student ID sync failed for {guild.id}: {e}")
    print("===========================")
    print(f"Bot successfully online as: {bot.user}")
    print(f"AI: {ai_summary()}")
    print("===========================")

    try:
        import os as _os
        _seed = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "rds_knowledge.jsonl")
        _added = rds_kb.seed_from_file(_seed)
        if _added:
            print(f"[knowledge] loaded {_added} built-in entries")
    except Exception as e:
        print(f"[knowledge] seed error: {e}")

    bot.add_view(OpenMarketRequestView())
    bot.add_view(MarketReviewView())
    bot.add_view(ContactPosterView())
    bot.add_view(RankReviewView())
    bot.add_view(TicketCloseView())
    for guild in bot.guilds:
        topics = get_topics(guild.id)
        if topics:
            bot.add_view(TicketPanelView(guild.id, topics))
    # Panel role picker dikirim permanen ke channel, jadi wajib didaftarkan ulang
    # setiap startup agar dropdown-nya tetap berfungsi setelah restart.
    bot.add_view(RolePickerDropdownView())
    bot.add_view(ClubRoleDropdownView())

    if not check_scheduled_messages.is_running():
        check_scheduled_messages.start()
    if not check_market_expiry.is_running():
        check_market_expiry.start()
    if not check_trivia_events.is_running():
        check_trivia_events.start()
    if not check_auto_quiz.is_running():
        check_auto_quiz.start()
    if not check_rank_timeouts.is_running():
        check_rank_timeouts.start()

    try:
        await antiraid.restore_lockdowns(bot)
    except Exception as e:
        print(f"Anti-Raid restore failed: {e}")


# Must stay after every command definition.
group_commands(bot)
school.setup(bot)

TOKEN = os.getenv("DISCORD_TOKEN")
if not TOKEN:
    print("DISCORD_TOKEN is missing in Environment Variables!")
else:
    bot.run(TOKEN)
