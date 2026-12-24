"""Folds the flat slash commands into a few tidy groups.

Discord only applies visibility and permission defaults to the top-level group,
so staff and member commands never share a group.
"""
import discord
from discord import app_commands

# (group, description, staff_only, {old command name: new subcommand name})
GROUPS = [
    ("coins", "Your Bobux: balance, daily, work and transfers", False,
     {"balance": "balance", "daily": "daily", "work": "work", "pay": "pay", "leaderboard": "leaderboard"}),
    ("shop", "Browse, buy and check your items", False,
     {"shop": "browse", "buy": "buy", "inventory": "inventory"}),
    ("play", "Games and fun", False,
     {"blackjack": "blackjack", "rps": "rps", "roll": "roll", "coinflip": "coinflip",
      "rate": "rate", "quiz_leaderboard": "quiz-leaderboard"}),
    ("memory", "What the bot remembers about you", False,
     {"memory": "view", "clear_memory": "clear"}),
    ("market", "Your listings and marketplace search", False,
     {"mypost": "mine", "market_search": "search"}),
    ("learn", "Ask the AI Instructor and join quizzes", False,
     {"teacher_ask": "ask", "teacher_status": "status", "material_list": "materials",
      "quiz_answer": "answer", "quiz_results": "results"}),
    ("automsg", "Recurring automatic messages", True,
     {"add_auto_msg": "panel", "set_auto_interval": "interval",
      "list_auto_msgs": "list", "delete_auto_msg": "delete"}),
    ("send", "Messages and announcements", True,
     {"say": "message", "send_image": "image", "devlog": "devlog", "event_reference": "event-format"}),
    ("give", "Give XP or Bobux", True, {"xp": "xp", "bobux": "bobux"}),
    ("shopadmin", "Manage shop items", True, {"set_item": "create", "manage_item": "edit"}),
    ("levelreward", "Roles given for levels", True,
     {"level_reward": "set", "level_rewards": "list", "apply_level_rewards": "apply"}),
    ("rankadmin", "Rank tracks, tiers and interview questions", True,
     {"rank_setup": "setup", "rank_track_add": "track-add", "rank_track_remove": "track-remove",
      "rank_tier_set": "tier", "rank_question_bank_set": "questions-set",
      "rank_question_bank_view": "questions-view", "rank_question_bank_clear": "questions-clear"}),
    ("ticket", "Ticket topics and panel", True,
     {"ticket_setup": "setup", "ticket_add": "add", "ticket_remove": "remove", "ticket_post": "post"}),
    ("marketadmin", "Marketplace setup and moderation", True,
     {"setup_market": "setup", "postremove": "remove-post", "marketplaceban": "ban",
      "marketplaceunban": "unban", "market_role_limits": "role-limits"}),
    ("manage", "Server features", True,
     {"welcome": "welcome", "goodbye": "goodbye", "rolepicker": "rolepicker",
      "automod_blocklist": "blocklist", "bot_actions_access": "bot-access",
      "trivia": "trivia", "daily_quiz": "daily-quiz", "random_fun": "random-fun"}),
    ("class", "AI Instructor voice classes and class quizzes", True,
     {"teacher_join": "join", "teacher_leave": "leave", "teacher_mode": "mode",
      "class_start": "start", "class_end": "end", "quiz_start": "quiz-start", "quiz_stop": "quiz-stop"}),
    ("material", "Learning materials", True,
     {"material_upload": "upload", "material_remove": "remove", "material_assign": "assign"}),
    ("slide", "Narrated slideshows", True,
     {"slide_upload": "upload", "slide_start": "start", "slide_next": "next",
      "slide_prev": "prev", "slide_goto": "goto", "slide_stop": "stop"}),
]


def group_commands(bot) -> None:
    for group_name, description, staff, members in GROUPS:
        # Take the commands out first: a group may reuse an old name (shop, memory).
        moved = []
        for old, new in members.items():
            command = bot.tree.remove_command(old)
            if command is None:
                print(f"[commands] missing command: /{old}")
                continue
            moved.append((command, new))
        group = app_commands.Group(
            name=group_name,
            description=description,
            guild_only=True,
            default_permissions=discord.Permissions(manage_messages=True) if staff else None,
        )
        for command, new in moved:
            command.name = new
            group.add_command(command)
        bot.tree.add_command(group)
