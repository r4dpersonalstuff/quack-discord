"""Single, paged help source for RaDS: every command, feature and panel."""
import discord

BOT_NAME = "RaDS"
CURRENCY = "Bobux"
CURRENCY_EMOJI = "🅱️"

UPDATES = [
    {
        "version": "2026-12-20",
        "title": "Marketplace limits for each role",
        "items": [
            "**`/market_role_limits`** is a new private panel (Manage Messages). Pick a role, then press **Edit Limits** to set the cooldown between listings, the max pending + live listings and the listing lifetime for that role.",
            "A field left empty uses the server default. Set a value to `0` to turn that limit off for the role. **Remove Role Limits** makes the role use the server defaults again.",
            "Example: the server cooldown is 24 hours. Give the VIP role a cooldown of 12 hours, and members with VIP can post again after 12 hours.",
            "If a member has more than one role with limits, the highest role in the server role list wins. Every change is copied to the mod-log channel.",
        ],
    },
    {
        "version": "2026-12-16",
        "title": "Ticket transcripts, XP cooldown, full audit logs, English-only text and one settings panel",
        "items": [
            "Closed tickets now save a **transcript file** and send it to the topic log channel or mod-log channel.",
            "**XP anti-spam cooldown**: a member earns message XP at most once every **30 seconds**.",
            "**Audit logs are complete**: every moderator action now goes to the mod-log channel, including `/xp`, level rewards, marketplace review and removal, shop items, tickets, ranks, welcome/goodbye, trivia, auto messages and settings.",
            "**All bot replies are in English.**",
            "**`/help` is the only information source.** The old separate guide command is removed and all help points to `/help`.",
            "**`/settings` is the single settings panel**: Channel Settings, Marketplace Limits and Economy open from inside it. The old separate channel, economy and posting-limit commands are removed.",
        ],
    },
]


def _intro_page():
    latest = UPDATES[0]
    lines = "\n".join(f"- {item}" for item in latest["items"])
    return (
        "📢 Latest update - " + latest["version"],
        f"**{latest['title']}**\nReleased {latest['version']}\n\n{lines}\n\n"
        "**`/help` is the only source of information about this bot.**\n"
        "Use **Previous** and **Next** below to read every feature, command and panel. "
        "Only the person who ran `/help` can turn the pages.",
    )


def _page_contents():
    return [
        _intro_page(),
        (
            "🚀 Getting started",
            f"There are three ways to use {BOT_NAME}:\n\n"
            "**1. Slash commands** — type `/` and pick a command. Staff commands need **Manage Messages**.\n"
            f"**2. Talking to the bot** — mention it, reply to its message, or start with its name (`{BOT_NAME}`). "
            "It understands English and Indonesian, and always replies in **English**.\n"
            "**3. Persistent panels** — the marketplace panel, role picker and ticket panel keep working after restarts.\n\n"
            "**Where your data lives**\n"
            "- XP, level and Bobux balance: per member, per server.\n"
            "- Server settings: per server unless noted in `/settings`.\n"
            "- Marketplace listings, tickets and rank applications: stored in the bot database.\n\n"
            "**Help**\n"
            "Use `/help` for this guide. Every page is in English.",
        ),
        (
            "📈 Levels, XP & rank card",
            "**Earning XP**\n"
            "- Each message gives **15-25 XP**. A new member's first counted message gives **10 XP**.\n"
            "- **XP cooldown:** message XP is given at most once every **30 seconds** per member per server. "
            "More messages in that time still work normally, but they give no XP.\n"
            "- Bot messages give no XP. Messages inside rank application threads give no XP.\n"
            "- Leftover XP carries over to the next level.\n\n"
            "**XP needed for the next level**\n"
            "`100 × level² + 100` → Level 0 needs 100 XP, Level 1 needs 200, Level 2 needs 500.\n"
            "The level-up announcement deletes itself after 10 seconds.\n\n"
            "**`/rank [user]`** draws the rank card image with rank, level, XP progress, presence ring and selected badge.\n\n"
            "**`/achievements [member]`** shows six goals: Level 10, 10,000 Bobux, 50 correct trivia answers, "
            "10 blackjack wins, 5 shop purchases and a 7-day daily streak.\n\n"
            "**`/badge`** picks the badge on your rank card: automatic, shop badge, an unlocked achievement or none.\n\n"
            "**`/xp <user> <amount>`** (Manage Messages) gives XP by hand and is written to the audit log.\n\n"
            "**Level rewards**\n"
            "- `/level_reward <level> [role]` (Manage Messages) sets or removes a role reward.\n"
            "- `/level_rewards` (Manage Messages) lists every reward, 10 per page.\n"
            "- `/apply_level_rewards` (Manage Messages) gives missed rewards to members who already reached the level.",
        ),
        (
            f"💰 {CURRENCY} economy",
            f"**{CURRENCY}** {CURRENCY_EMOJI} is the server currency. Balances are per member, per server, "
            "and every change is recorded in an append-only ledger.\n\n"
            "**Earning**\n"
            f"- `/daily` — base **250 {CURRENCY}**, +50 per streak day up to 30 days. Claim within 48 hours to keep "
            "the streak. Milestones: +250 at day 7 and +1,000 at day 30. Cooldown 24 hours.\n"
            f"- `/work` — random **50-150 {CURRENCY}** with a 30-minute cooldown by default.\n\n"
            "**Using it**\n"
            f"- `/balance [user]` — balance and active badge.\n"
            f"- `/pay <user> <amount>` — send 1 to 1,000,000 {CURRENCY}. You cannot pay yourself or a bot.\n"
            "- `/blackjack <bet>` — one hand against the dealer, bet 10 to 100,000. Hit or Stand; the dealer draws to 17. "
            "A win pays double, blackjack pays 3:2, a push returns the bet, and a timeout returns the bet.\n"
            "- `/shop` — browse the catalogue with Previous and Next.\n"
            "- `/buy <item>` — buy an item with Bobux.\n"
            "- `/inventory` — see your items and their effects.\n\n"
            "**`/leaderboard`** — paged top 100 balances, 10 per page. It can be locked to one channel in `/settings`.",
        ),
        (
            "🛒 Marketplace",
            "The marketplace connects members who **sell services** with members who **buy or hire**. "
            "Every listing goes through staff review before it is published.\n\n"
            "**Post a listing**\n"
            "1. Press **Open Request** on the marketplace panel. The form opens in your DMs.\n"
            "2. Pick **Sell Services** or **Buy or Hire**, then pick 1 to 3 skills.\n"
            "3. Press **Fill Details Form** and fill in title, description, budget or rate and optional portfolio.\n"
            "4. Submit. The bot sends the listing to staff review and confirms the post ID.\n\n"
            "Press **Cancel** or type `abort` in the DM to stop. A DM session expires after 15 minutes.\n\n"
            "**Review by staff**\n"
            "- **Accept** publishes the listing in the right channel and DMs the author.\n"
            "- **Deny** needs a reason, and that reason is sent to the author by DM.\n\n"
            "**Posting limits** (change in `/settings` > **Marketplace Limits**)\n"
            "- Default cooldown: 24 hours between listings.\n"
            "- Default maximum: 3 pending + live listings per member.\n"
            "- Default listing lifetime: 14 days, with a reminder DM 2 days before expiry.\n"
            "- Staff can set different limits for a role with `/market_role_limits`. Example: a VIP role can have "
            "a 12 hour cooldown while the server default is 24 hours. If you have more than one role with limits, "
            "the highest role in the server role list wins.\n\n"
            "**`/mypost`** — manage your pending and live listings: Edit, Renew, Close or Back.\n"
            "**`/market_search [skill] [listing_type] [keyword]`** — search up to 8 live listings, newest first.\n"
            "**Contact Poster** — press the button on a live listing to send the poster a private DM. "
            "You can contact the same poster again after 30 minutes.",
        ),
        (
            "🛡️ Marketplace — staff",
            "These commands need **Manage Messages**.\n\n"
            "**Setup**\n"
            "- `/settings` — one panel for all setup. Open **Channel Settings** to set the Post Review Channel, "
            "the LFD Channel (Sell Services), the FHD Channel (Buy or Hire), the Leaderboard Channel, the Shop Channel, "
            "the Mod Log Channel, the Honeypot Channel, the Trivia Reminder Channel and the Rank Application Review Channel. "
            "Pick **Clear Setting** to clear a channel lock.\n"
            "- `/setup_market` — a private panel with four steps: **1. Panel Text**, **2. Listing Types**, "
            "**3. Skills** (one per line as `Name | short description`, up to 25), and **4. Post Panel**. "
            "**Preview** shows the panel to you; **Reset to Defaults** restores the original content.\n"
            "- `/settings` > **Marketplace Limits** — change the posting cooldown (default 24 hours, max 8,760), "
            "maximum pending + live listings per user (default 3, max 100) and live listing lifetime "
            "(default 14 days, max 3,650). Use `0` to turn a limit off.\n"
            "- `/market_role_limits` — a private panel for limits that apply to one role, for example a VIP role "
            "with a 12 hour cooldown while the server cooldown is 24 hours. Pick a role, then press **Edit Limits** to "
            "set the cooldown, max pending + live listings and listing lifetime for that role. Leave a field empty "
            "to use the server default; set `0` to turn that limit off. **Remove Role Limits** makes the role use the "
            "server defaults again. If a member has more than one role with limits, the highest role in the server "
            "role list wins.\n\n"
            "**Review and moderation**\n"
            "- `/postremove <post_id>` — ask for a reason, remove the listing and DM the author.\n"
            "- `/marketplaceban <user> [reason]` — block a member from the marketplace channels and DM the reason.\n"
            "- `/marketplaceunban <user>` — restore marketplace access and tell the member by DM.\n\n"
            "**Expiry**\n"
            "The bot checks live listings every 30 minutes, warns authors 2 days before expiry and deletes expired posts. "
            "Authors can renew from `/mypost`. A role limit for the listing lifetime applies to the listings of "
            "members with that role; `0` turns expiry off for that role.",
        ),
        (
            "⚙️ Settings & audit log",
            "**`/settings`** (Manage Messages) is the only settings panel. It shows the current settings and has four sections:\n\n"
            "**1. Channel Settings**\n"
            "Pick a setting, then pick a channel to save it. Use **Clear Setting** to remove a server channel lock.\n\n"
            "**2. Marketplace Limits**\n"
            "**Change Limits** edits the server default cooldown, max active listings and listing lifetime. "
            "**Reset to Defaults** asks once before restoring 24 hours, 3 listings and 14 days. "
            "For limits that apply to one role, use `/market_role_limits`.\n\n"
            "**3. Economy**\n"
            "- **Change Values** edits work cooldown (0-10,080 minutes), minimum and maximum work income "
            "(up to 100,000 each) and the `/bobux` grant cap (up to 1,000,000).\n"
            "- **Reset to Defaults** restores 30 minutes, 50-150 Bobux and a 1,000,000 cap.\n\n"
            "**4. Auto-Mod**\n"
            "- **Turn On / Off** switches automatic moderation on or off (on by default).\n"
            "- **Change Limits** edits the flood limit (1-50 messages per 5 seconds) and the timeout duration "
            "(1-40,320 minutes, default 10).\n"
            "- **Extra Domains** edits extra blocked domains (one per line or comma separated).\n"
            "- Pick channels or roles in the dropdowns to exclude them. **Clear Exclusions** empties both lists.\n"
            "- Spam (3 same messages in 30 seconds, flood, or 5 mentions / `@everyone` / `@here`) is deleted, "
            "the member gets a timeout, and the message is copied to the mod-log channel.\n"
            "- A blocked link is deleted, gets a public reply, and is copied to the mod-log channel. No timeout.\n"
            "- Built-in blocked list: common shorteners and IP-logger sites. `/automod_blocklist` views, adds "
            "and removes extra domains. Administrators and members with Manage Messages are always exempt.\n\n"
            "**Audit log**\n"
            "Set a **Mod Log Channel** in `/settings` > **Channel Settings**. Every moderator action is copied there with "
            "the moderator, target and old/new values: setting changes, `/xp`, `/bobux`, level rewards, role picker posts, "
            "`/say`, `/devlog`, auto messages, ticket topics and transcripts, rank setup and decisions, marketplace review, "
            "ban and removal, shop items, trivia events, welcome/goodbye messages, Auto-Mod actions and "
            "blocklist changes, and bot actions access.\n\n"
            "Ticket topic log channels can override the mod-log channel for ticket events.",
        ),
        (
            "🧩 Roles, automation & announcements",
            "**Role picker** — `/rolepicker` (Manage Messages) opens a two-step form: title, description and optional image, "
            "then up to 25 roles and a destination channel. **Send Role Picker** posts a panel where members choose their own roles.\n\n"
            "**Auto messages** — `/add_auto_msg` (Manage Messages) opens a panel for a channel's message pool: "
            "pick the channel, **Add Message**, **Change Interval**, and edit or delete messages from the dropdowns. "
            "The panel shows the next post time. `/set_auto_interval`, `/list_auto_msgs` and `/delete_auto_msg` also work.\n\n"
            "**Announcements**\n"
            "- `/say` (Manage Messages) — pick channels, write a message and send it as a plain message or an embed. Add an image with the `image` option or an image URL.\n"
            "- `/devlog <version> <title> <changes> <channel>` (Manage Messages) — post a formatted update announcement.\n"
            "- `/bot_actions_access [member] [remove]` (Manage Messages) — let a member ask the bot to run text tasks such as "
            "`RaDS, say \"Hello\" in #general`.\n\n"
            "**Trivia** — `/trivia` (Manage Messages) opens the trivia event setup panel.",
        ),
        (
            "🎫 Tickets, transcripts & ranks",
            "**For members**\n"
            "1. Find the **ticket panel** and press a topic button.\n"
            "2. A ticket topic opens a private thread. Talk with staff there and press **Close ticket** when done.\n"
            "3. A **Developer Ranking** topic lets you pick a role track and a rank tier (Newbie, Intermediate or Veteran). "
            "The bot opens a private thread and asks up to 5 questions. Type `cancel` to stop.\n"
            "4. Staff review the application, and you get a DM with the decision.\n\n"
            "**Ticket transcripts**\n"
            "Every message in an open ticket thread is saved. When the ticket closes, the bot creates "
            "`ticket-<id>-transcript.txt` with the ticket details and every message, and sends it to the topic's log channel "
            "or the mod-log channel.\n\n"
            "**Rank tracks and tiers**\n"
            "- Each track has three tiers: Newbie, Intermediate and Veteran.\n"
            "- Staff can edit a tier's name, requirements and role, and add new tracks.\n"
            "- A member holds one tier per track: accepting a new tier removes the other tiers of that track.\n\n"
            "**Decision modes** (set with `/rank_setup`)\n"
            "- **AI recommends, staff decides** — AI asks questions, gives a score out of 100 and a suggestion; staff press Accept or Deny.\n"
            "- **AI decides automatically** — the bot accepts or declines by itself and posts the decision.\n"
            "- **No AI, staff decides** — five fixed questions; staff decide.\n\n"
            "**Staff setup**\n"
            "- `/ticket_post [channel]` — post the ticket panel.\n"
            "- `/ticket_setup` — panel for topics: staff role, log channel, edit, add, delete, change kind and post panel.\n"
            "- `/ticket_add <name> [description] [emoji] [kind]` — add a topic button.\n"
            "- `/ticket_remove <topic>` — remove a topic button.\n"
            "- `/rank_setup` — panel for tracks, tiers, roles, criteria, review channel and AI mode.\n"
            "- `/rank_track_add <name> [description] [emoji]` — add a role track.\n"
            "- `/rank_track_remove <track>` — remove a role track.\n"
            "- `/rank_tier_set <track> <tier> [role] [label] [criteria]` — change one tier directly.\n"
            "- `/rank_question_bank_set <track> <tier> <questions>` — save interview questions for a track and tier (one per line).\n"
            "- `/rank_question_bank_view <track> [tier]` — show saved interview questions.\n"
            "- `/rank_question_bank_clear <track> [tier]` — remove saved interview questions.\n\n"
            "The bot's role must be above every rank role. Accepting or declining sends the reason to the applicant "
            "and records the decision in the audit log.",
        ),
        (
            "🎯 Trivia events",
            "**`/trivia`** (Manage Messages) opens a private setup panel.\n\n"
            "1. Pick a **category**: general knowledge, science, history, geography or entertainment — 100 questions each.\n"
            "2. Pick the **event channel** and an optional **role to ping** for the reminder.\n"
            "3. Press **Configure & Schedule** and fill in title, question count (1-100), start time in UTC, "
            "seconds per question (5-300) and points per correct answer (1-100).\n"
            "4. Use **Set Description** for an optional description.\n\n"
            "**What happens automatically**\n"
            "- The bot posts a summary, then a reminder 15 minutes before the start in the Trivia Reminder Channel "
            "(set in `/settings` > **Channel Settings**) or the event channel.\n"
            "- Questions appear one at a time. Members answer with **A/B/C/D**, **1-4** or the option text; "
            "the first answer counts and gets a ✅ reaction.\n"
            "- After each question the correct answer and winners are posted and points are awarded.\n"
            "- After the last question the bot posts the top 10 standings.\n\n"
            "Events survive restarts. Press **Cancel Event** on the panel to cancel a scheduled or running event.",
        ),
        (
            "🎓 RDS AI Instructor & classes",
            "The **RDS AI Instructor** can teach in a voice channel, answer questions in text, "
            "and use uploaded materials.\n\n"
            "**For everyone**\n"
            "- `/teacher_ask <question>` — ask the AI Instructor a question in text. "
            "You can ask 5 times per 60 seconds.\n"
            "- `/teacher_status` — show the current mode, whether the bot is in voice, and if AI is on.\n"
            "- `/material_list [subject]` — list learning materials, with an optional subject filter.\n"
            "- `/quiz_answer <answer>` — submit your answer to the active quiz in this channel.\n"
            "- `/quiz_results` — show the results of the quiz in this channel.\n"
            "- `/quiz_leaderboard` — show this month's quiz leaderboard.\n\n"
            "**For staff** (Manage Messages)\n"
            "- `/teacher_join` — make the Instructor join your voice channel.\n"
            "- `/teacher_leave` — make the Instructor leave the voice channel.\n"
            "- `/teacher_mode <mode>` — change the mode: `teaching`, `discussion` or `exam`.\n"
            "- `/class_start <subject> [material_id] [title]` — start a class in your voice channel. "
            "The Instructor greets the class and can use a material by ID.\n"
            "- `/class_end` — end the class, post a summary and save it.\n"
            "- `/material_upload <subject> <title> <file>` — upload a text file (txt or md) as a material.\n"
            "- `/material_remove <material_id>` — remove a material by ID.\n"
            "- `/material_assign <material_id> <subject>` — move a material to another subject.\n"
            "- `/quiz_start <subject> [material_id]` — start a quiz in the current channel.\n"
            "- `/quiz_stop` — stop the current quiz.\n\n"
            "The bot needs to be in the voice channel to speak. Class attendance is recorded automatically.",
        ),
        (
            "🧠 Daily quiz & fun posts",
            "These commands work in servers. Posting needs **Manage Messages**.\n\n"
            "**`/daily_quiz`** — open the daily quiz panel. Add questions with keywords and points; "
            "members answer by replying to the bot's message. Scores are kept per calendar month.\n\n"
            "**`/random_fun [kind]`** — post a random fun post. `kind` can be `fact`, `riddle`, "
            "`opinion` or `random`. For a riddle, the first correct reply reveals the answer.\n\n"
            "**`/quiz_leaderboard`** — show the top scores for this month.\n\n"
            "The bot can also post daily quiz questions on a schedule. Configure the schedule in `/daily_quiz`.",
        ),
        (
            "👋 Welcome & goodbye messages",
            "**`/welcome`** (Manage Messages) sets the message for new members. "
            "**`/goodbye`** (Manage Messages) sets the message for members who leave.\n\n"
            "**Setting it up**\n"
            "1. Pick the channel with the dropdown.\n"
            "2. Press **Edit Message** and write the message (up to 1,500 characters).\n"
            "3. Press **Turn On / Off** to switch the feature on or off.\n"
            "4. Press **Send Test** to post a sample message in the chosen channel.\n\n"
            "**Variables** — `{user}`, `{name}`, `{server}` and `{member_count}`. "
            "Member attributes such as `{user.mention}` also work.\n\n"
            "The bot needs the **Server Members Intent** turned on in the Discord Developer Portal.",
        ),
        (
            "💬 Chatting with the bot",
            f"Mention the bot, reply to one of its messages, or start with its name (`{BOT_NAME}`). "
            "It understands English and Indonesian input and always replies in **English**.\n\n"
            "**Small talk** — greetings, how it is doing, who it is, thanks, compliments, goodbyes and support when you feel down.\n\n"
            "**About the server** — server description, member count, owner and role picker location.\n\n"
            "**Games & fun** — dice, coin flips, either/or choices, ratings, jokes, riddles, fun facts, "
            "rock paper scissors, truth or dare, would you rather and a magic 8-ball.\n\n"
            "**Utilities** — simple maths, password generator, UUID, word counting, summing numbers, reverse text, uppercase/lowercase.\n\n"
            "**Help** — mention help or ask how something works; the bot points you to `/help`.\n"
            "**Marketplace DMs** — type `abort` to cancel a listing.\n"
            "**Memory** — `/memory` shows what the bot remembers about you; `/clear_memory` clears it.",
        ),
        (
            "📋 Commands — everyone",
            "**`/help`** — this guide, the only information source\n"
            "**`/rank [user]`** — rank card image\n"
            "**`/achievements [member]`** — achievements and badge progress\n"
            "**`/badge`** — choose your rank card badge\n"
            f"**`/balance [user]`** — {CURRENCY} balance\n"
            "**`/daily`** — daily reward\n"
            "**`/work`** — work a shift\n"
            f"**`/pay <user> <amount>`** — transfer {CURRENCY}\n"
            f"**`/blackjack <bet>`** — play blackjack with {CURRENCY}\n"
            "**`/rps <bet>`** — play rock-paper-scissors against the bot with {CURRENCY}\n"
            "**`/leaderboard`** — richest members, paged\n"
            "**`/shop`** — browse the shop\n"
            "**`/buy <item>`** — buy an item\n"
            "**`/inventory`** — your items and effects\n"
            "**`/mypost`** — manage your marketplace listings\n"
            "**`/market_search [skill] [listing_type] [keyword]`** — search live listings\n"
            "**`/serverinfo`** — server description\n"
            "**`/roll [max_value]`** — random number from 1 to max (default 100)\n"
            "**`/coinflip`** — heads or tails\n"
            "**`/rate <thing>`** — rate anything from 0% to 100%\n"
            "**`/memory`** — view saved notes about you\n"
            "**`/clear_memory`** — clear saved notes about you\n"
            "**`/teacher_ask <question>`** — ask the RDS AI Instructor a question\n"
            "**`/teacher_status`** — show RDS AI Instructor status\n"
            "**`/material_list [subject]`** — list learning materials\n"
            "**`/quiz_answer <answer>`** — submit a quiz answer\n"
            "**`/quiz_results`** — show quiz results in this channel\n"
            "**`/quiz_leaderboard`** — this month's quiz leaderboard\n\n"
            "Optional arguments in `[brackets]` can be left out.",
        ),
        (
            "🔧 Commands — moderators",
            "**Manage Messages** opens every command below. Private panels can only be used by the moderator who opened them.\n\n"
            "**Settings**\n"
            "- `/settings` — one panel for Channel Settings, Marketplace Limits, Economy and Auto-Mod\n"
            "- `/automod_blocklist <action> [domain]` — view, add or remove Auto-Mod blocked domains\n\n"
            "**Tickets & ranks**\n"
            "- `/ticket_post [channel]`, `/ticket_setup`, `/ticket_add`, `/ticket_remove`\n"
            "- `/rank_setup`, `/rank_track_add`, `/rank_track_remove`, `/rank_tier_set`\n"
            "- `/rank_question_bank_set`, `/rank_question_bank_view`, `/rank_question_bank_clear`\n\n"
            "**Marketplace**\n"
            "- `/setup_market`, `/postremove <post_id>`, `/marketplaceban <user> [reason]`, `/marketplaceunban <user>`\n"
            "- `/market_role_limits` — panel for marketplace limits that apply to one role\n\n"
            "**People & economy**\n"
            "- `/xp <user> <amount>` — grant XP\n"
            "- `/bobux <user> <amount>` — grant Bobux; no self-grants, capped per call, owner can exceed the cap\n"
            "- `/level_reward <level> [role]`, `/level_rewards`, `/apply_level_rewards`\n\n"
            "**Shop**\n"
            "- `/set_item` — panel to create a shop item\n"
            "- `/manage_item` — panel to edit or remove shop items\n\n"
            "**Automation & messages**\n"
            "- `/add_auto_msg`, `/set_auto_interval <channel> <delay_minutes>`, `/list_auto_msgs`, `/delete_auto_msg <msg_id>`\n"
            "- `/say`, `/send_image <image> [channel] [embed]`, `/devlog <version> <title> <changes> <channel>`\n"
            "- `/bot_actions_access [member] [remove]`, `/event_reference [text]`\n"
            "- `/rolepicker`\n\n"
            "**AI Instructor & classes**\n"
            "- `/teacher_join`, `/teacher_leave`, `/teacher_mode <mode>`\n"
            "- `/class_start <subject> [material_id] [title]`, `/class_end`\n"
            "- `/material_upload <subject> <title> <file>`, `/material_remove <material_id>`, `/material_assign <material_id> <subject>`\n"
            "- `/quiz_start <subject> [material_id]`, `/quiz_stop`\n"
            "- `/daily_quiz`, `/random_fun [kind]`\n\n"
            "**Events & greetings**\n"
            "- `/trivia`, `/welcome`, `/goodbye`",
        ),
    ]


def build_pages():
    """Build every /help page as an embed."""
    contents = _page_contents()
    total = len(contents)
    pages = []
    for index, (title, description) in enumerate(contents, start=1):
        embed = discord.Embed(
            title=title[:256],
            description=description,
            color=discord.Color.gold() if index == 1 else discord.Color.blue(),
        )
        embed.set_footer(text=f"Page {index}/{total} - /help")
        pages.append(embed)
    return pages


class HelpView(discord.ui.View):
    def __init__(self, author_id: int, pages):
        super().__init__(timeout=300)
        self.author_id = author_id
        self.pages = pages
        self.index = 0

        self.previous_button = discord.ui.Button(label="Previous", style=discord.ButtonStyle.secondary)
        self.page_label = discord.ui.Button(label="Page", style=discord.ButtonStyle.secondary, disabled=True)
        self.next_button = discord.ui.Button(label="Next", style=discord.ButtonStyle.primary)
        self.latest_button = discord.ui.Button(label="Latest update", style=discord.ButtonStyle.success)

        self.previous_button.callback = self.go_previous
        self.next_button.callback = self.go_next
        self.latest_button.callback = self.go_latest

        for item in (self.previous_button, self.page_label, self.next_button, self.latest_button):
            self.add_item(item)
        self._sync()

    def _sync(self):
        self.page_label.label = f"Page {self.index + 1}/{len(self.pages)}"
        self.previous_button.disabled = self.index == 0
        self.next_button.disabled = self.index == len(self.pages) - 1
        self.latest_button.disabled = self.index == 0

    async def _show(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    async def go_previous(self, interaction: discord.Interaction):
        self.index = max(0, self.index - 1)
        await self._show(interaction)

    async def go_next(self, interaction: discord.Interaction):
        self.index = min(len(self.pages) - 1, self.index + 1)
        await self._show(interaction)

    async def go_latest(self, interaction: discord.Interaction):
        self.index = 0
        await self._show(interaction)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            "This help page belongs to someone else. Run `/help` to open your own.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_help(interaction: discord.Interaction):
    pages = build_pages()
    await interaction.response.send_message(
        embed=pages[0], view=HelpView(interaction.user.id, pages), ephemeral=True
    )


# Backwards-compatible alias for code that still imports the old name.
async def send_guide(interaction: discord.Interaction):
    await send_help(interaction)
