import discord

BOT_NAME = "RaDS"
CURRENCY = "Bobux"
CURRENCY_EMOJI = "🅱️"

# Halaman pertama guide selalu berisi update terbaru.
# Setiap push/update: tambahkan entri baru di urutan PALING ATAS daftar ini.
UPDATES = [
    {
        "version": "2026-12-14",
        "title": "Animator ranks with an AI interview",
        "items": [
            "**`/rank_apply`** starts an application for one of three animator ranks: **Newbie**, **Intermediate** and **Veteran**. The bot opens a private thread and asks up to **5 questions**. Type `cancel` to stop.",
            "**AI interview**: with an AI provider set, the bot writes the questions from what the applicant says. It then gives a **score out of 100**, the rank it suggests and a reason.",
            "**`/rank_setup`** is a private panel: pick a rank, pick its role, edit its name and needs, set the **review channel** and choose the mode. **Post Apply Panel** puts a public panel in the channel for members to apply.",
            "**Three modes**: the AI recommends and staff decide (default), the AI decides and gives the role by itself, or no AI and staff decide from the fixed questions.",
            "Staff press **Accept** or **Deny** on the review message. The applicant gets a DM, the thread closes, and a copy goes to the mod-log channel.",
            "A member holds one animator rank at a time: a new rank removes the old one.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "Set up the marketplace panel in steps",
        "items": [
            "**`/setup_market`** is now a private panel with four steps: edit the panel title, description and footer, edit the two listing types and their descriptions, edit the skills of the request survey, and post the panel with **Open Request**.",
            "**Step 3** takes one skill per line as `Name | short description`, up to 25 skills; the survey dropdown shows them in that order.",
            "**Preview** shows the panel before you post it, and **Reset to Defaults** restores the original text, listing types and skills.",
            "**`/market_search`** now suggests the skills you saved, so the filter follows your own list instead of a fixed one.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "One permission for every moderator command",
        "items": [
            "**Manage Messages now opens every moderator command.** Commands that used to need Administrator or Manage Roles, such as `/welcome`, `/settings`, `/level_reward` and `/rolepicker`, use the same check as the rest.",
            "Members with that permission see every moderator command in the command list. The setup panels are still private: only the person who opened a panel can use it.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "Economy settings and channel settings are now panels",
        "items": [
            "**`/economy_config`** is now a private panel like the others: **Change Values** edits the work cooldown, the income range and the `/bobux` cap in one form, and **Reset to Defaults** asks once before it restores them.",
            "Every value is checked before it is saved: whole numbers only, the cooldown stops at 10,080 minutes, income at 100,000 and the cap at 1,000,000. The minimum income cannot pass the maximum.",
            "**`/set_channel`** is now a private panel too: pick the setting, pick a channel, or press **Clear Setting**. `/settings` opens the same controls together with the posting limits and economy values.",
            "Every economy and channel change is copied to the mod-log channel with the moderator and the old and new value.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "One settings panel, a settings audit log and editable auto messages",
        "items": [
            "**`/settings`** is now a private panel: pick a setting, pick a channel and the bot saves it straight away. The panel also shows the current posting limits and economy values.",
            "**Clear Setting** removes a server-specific channel lock again, so members can use that command anywhere.",
            "**Every channel and posting-limit change is copied to the mod-log channel** with the moderator who made it and the old and new value.",
            "**`/add_auto_msg`** now shows the **next post** time and can **edit** an existing message as well as add, delete and change the interval.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "Goodbye messages for members who leave",
        "items": [
            "**`/goodbye`** (Manage Messages) opens a panel to pick a channel and write a goodbye message that is posted when a member leaves.",
            "The goodbye message uses the same variables as the welcome message: `{user}`, `{name}`, `{server}` and `{member_count}`.",
            "The panel has **Edit Message**, **Turn On / Off** and **Send Test** buttons, the same as `/welcome`.",
        ],
    },
    {
        "version": "2026-12-13",
        "title": "Welcome messages for new members",
        "items": [
            "**`/welcome`** (Manage Messages) opens a panel to pick a channel and write a welcome message for new members.",
            "The message can use `{user}`, `{name}`, `{server}` and `{member_count}`; the panel has **Edit Message**, **Turn On / Off** and **Send Test** buttons.",
            "The bot now asks for the **Server Members Intent**, so turn it on in the Discord developer portal before members can get a welcome message.",
        ],
    },
    {
        "version": "2026-12-12",
        "title": "Achievements & profile badges",
        "items": [
            "**`/achievements`** shows six goals: the badges a member unlocked and the progress of the rest. Add a member to look at someone else, for example `/achievements @Rafi`. Only you see the reply.",
            "The six achievements: reach **Level 10**, hold **10,000 Bobux**, answer **50 trivia questions** correctly, win **10 blackjack hands**, buy **5 shop items**, and reach a **7-day daily streak**.",
            "Achievements unlock by themselves after the action that completes them: a message that levels you up, `/daily`, `/work`, `/pay`, `/bobux`, `/buy`, blackjack, trivia and `/xp`.",
            "**`/badge`** lets you pick the badge on your **`/rank`** card: shop badge, any unlocked achievement, no badge, or automatic (shop first, then newest achievement).",
        ],
    },
    {
        "version": "2026-12-10",
        "title": "Level rewards, blackjack & a fix for big shops",
        "items": [
            "**`/level_reward <level> [role]`** (Manage Messages) gives a role when a member reaches a level. Leave the role out to remove that reward.",
            "Members get the role on the next level up, plus every reward for a lower level they do not have yet. The bot's role must be above the reward role.",
            "**`/level_rewards`** (Manage Messages) lists every reward in the server, 10 per page.",
            "**`/apply_level_rewards`** (Manage Messages) gives the roles to members who already passed a level, so an old reward reaches them without another level up.",
            "**`/blackjack <bet>`** plays one hand against the dealer for 10 to 100,000 Bobux: **Hit** takes a card, **Stand** ends your turn. A win pays double and a natural blackjack pays 3:2.",
            "If a blackjack hand times out, the bet comes back and the message says so.",
            "**`/manage_item`** now pages through 25 items at a time, so moderators can reach every item in a large shop.",
        ],
    },
    {
        "version": "2026-12-08",
        "title": "Automatic trivia events",
        "items": [
            "**`/trivia`** (moderators) opens a setup panel: pick a category, channel and reminder role, then fill in the title, question count, start time, seconds per question and points.",
            "Trivia runs by itself: a reminder 15 minutes before the start, one question at a time, the correct answer and everyone who got it after each round, and a final top 10 with gold, silver and bronze.",
            "Members answer in the channel with **A/B/C/D**, **1-4** or the option text; only the first answer from each member counts.",
            "**5 categories, 100 questions each**: general knowledge, science, history, geography and entertainment (film, music, games and anime).",
            "Events survive restarts because they are stored in the database, and scheduled or running events can be cancelled from the panel.",
        ],
    },
    {
        "version": "2026-12-08",
        "title": "Shop, inventory, daily streaks & a safer economy",
        "items": [
            "**`/shop`** and **`/buy`** are live: browse the catalogue with Previous/Next buttons and spend Bobux on items.",
            "**`/inventory`** shows what you own; items now give real effects (a rank-card badge plus small XP and work bonuses).",
            "**Daily streaks** run up to 30 days with milestone bonuses at day 7 and day 30.",
            "**`/leaderboard`** is paged and shows up to the top 100 members.",
            "**Every Bobux change is now logged** (daily, work, pay, purchases, moderator grants) for audits.",
            "**`/bobux` guardrails**: no self-grants, a per-call cap the server owner can exceed, and an optional mod-log channel.",
            "**`/economy_config`** now validates values and includes the `/bobux` cap.",
        ],
    },
    {
        "version": "2026-12-05",
        "title": "Bobux economy, per-server settings & this guide",
        "items": [
            "**Bobux economy** is live: `/balance`, `/daily`, `/work`, `/pay` — balances are tracked per member, per server.",
            "**`/leaderboard`** lists the top 10 richest members as a normal (non-ephemeral) message, with medals for the top 3.",
            "**`/economy_config`** (Manage Messages) sets the work cooldown and income range for the server.",
            "**Per-server settings**: the leaderboard channel no longer leaks between servers, and economy settings are stored per server.",
            "**`/guide`** is here: this paged guide covers every system, command and interactive panel.",
        ],
    },
]


def _update_page():
    latest = UPDATES[0]
    lines = "\n".join(f"- {item}" for item in latest["items"])
    description = (
        f"**{latest['title']}**\n"
        f"Released {latest['version']}\n\n"
        f"{lines}\n\n"
        "Page 1 of this guide always shows the newest update. "
        "Use the buttons below to read how everything works."
    )
    return f"📢 Latest update - {latest['version']}", description


def _page_contents():
    return [
        _update_page(),
        (
            "🚀 Getting started",
            f"There are three ways to use {BOT_NAME}:\n\n"
            "**1. Slash commands** — type `/` and pick a command. Commands that only staff may run show "
            "their required permission in the command list (pages 8 and 9).\n"
            "**2. Talking to the bot** — mention it, reply to one of its messages, or start a message with "
            f"its name ({BOT_NAME}), and it answers from its intents (page 7).\n"
            "**3. Persistent panels** — the marketplace panel and the role picker are ordinary messages "
            "with buttons and dropdowns. They keep working after restarts.\n\n"
            "**Where your data lives**\n"
            "- XP, level and Bobux balance: per member, per server.\n"
            "- Server settings (channels, posting limits, work income): per server.\n"
            "- Marketplace listings and their review: one bot-wide database, reviewed in the channels staff configured.\n\n"
            "**Reading this guide**\n"
            "Use **Previous**, **Next** or **Latest update** below. Only the person who ran `/guide` can flip the pages.",
        ),
        (
            "📈 Levels & rank card",
            "**Earning XP**\n"
            "- Every message you send gives **15-25 XP**; a brand new member's first counted message starts at 10 XP.\n"
            "- Bot messages are ignored.\n"
            "- You gain at most one level per message; leftover XP carries over.\n\n"
            "**XP needed for the next level**\n"
            "`100 x level² + 100` → Level 0 needs 100 XP, Level 1 needs 200, Level 2 needs 500, Level 3 needs 1,000.\n"
            "The level-up announcement is posted in the channel and deletes itself after 10 seconds.\n\n"
            "**`/rank [user]`** draws the rank card as an image:\n"
            "- avatar ring shows presence: green online, yellow idle, red do not disturb, gray offline/invisible\n"
            "- **RANK** (position by level, then XP) and **LEVEL** side by side\n"
            "- progress bar to the next level with the exact XP and percentage\n"
            "- the badge you picked with `/badge`: your shop badge, an unlocked achievement, no badge, "
            "or automatic (shop badge first, then your newest achievement)\n\n"
            "**`/achievements`** shows six goals: Level 10, 10,000 Bobux, 50 correct trivia answers, "
            "10 blackjack wins, 5 shop purchases and a 7-day daily streak. Each one unlocks by itself after "
            "the action that completes it, and the reply shows what is still locked with its progress.\n\n"
            "**`/badge`** opens a private menu: shop badge, any unlocked achievement, no badge, or automatic. "
            "Automatic shows the shop badge first and your newest achievement after that.\n\n"
            "**`/xp <user> <amount>`** (Manage Messages) grants XP by hand; it rolls levels for you, so a large "
            "amount can skip several levels at once.\n\n"
            "**Level rewards**\n"
            "`/level_reward <level> [role]` (Manage Messages) links a role to a level; leave the role out to "
            "remove that reward. A member who reaches the level gets the role, and also every reward for a "
            "lower level they do not have yet. The bot's own role must be above the reward role.\n"
            "`/level_rewards` (Manage Messages) shows every reward for this server, 10 per page.\n"
            "`/apply_level_rewards` (Manage Messages) gives the roles to members who already reached the "
            "level, so nobody misses an older reward. Safe to run more than once.",
        ),
        (
            f"💰 {CURRENCY} economy",
            f"**{CURRENCY}** {CURRENCY_EMOJI} is the server currency. Balances are per member, per server, and no "
            "transaction can push a balance below zero. Every change is recorded in an append-only ledger, so "
            "staff can trace any balance back to its source.\n\n"
            "**Earning**\n"
            f"- `/daily` — **250 {CURRENCY}** base, +50 per streak day, up to a 30-day streak. Claim again within "
            "48 hours to keep the streak, otherwise it restarts at day 1. Milestones pay extra: "
            f"**+250 {CURRENCY}** at day 7 and **+1,000 {CURRENCY}** at day 30. Cooldown 24 hours.\n"
            f"- `/work` — a random shift of **50-150 {CURRENCY}** with a 30-minute cooldown (defaults, moderator-adjustable).\n\n"
            "**Using it**\n"
            "- `/balance [user]` — your balance, badge and who someone else is.\n"
            "- `/pay <user> <amount>` — 1 to 1,000,000. You cannot pay yourself or a bot, and an amount above your "
            "balance is rejected without changing anything.\n"
            "- `/blackjack <bet>` — one hand against the dealer, bet 10 to 100,000. **Hit** takes a card, "
            "**Stand** ends your turn. The dealer draws to 17. A win pays double, a natural blackjack pays "
            "3:2, a push returns the bet, and a bust or a loss keeps the bet. If the hand times out, the "
            "bet comes back to you.\n"
            "- `/shop` — the catalogue, paged with **Previous**/**Next** (5 items per page); only you can flip the pages.\n"
            "- `/buy <item>` — deducts the price and adds the item to your inventory, in one transaction.\n"
            "- `/inventory` — everything you own, with the effects each item grants.\n"
            "- `/set_item` (Manage Messages) — a panel to create a shop item: name, price, optional perks, "
            "optional effects (a badge and XP or work-income bonuses up to 100%), and an optional role to sell.\n"
            "- `/manage_item` (Manage Messages) — a panel to change the details, effects or role of an existing item, "
            "or to remove it. The item ID never changes, so old purchases keep their name.\n\n"
            "**Item effects**\n"
            "Items can grant a **badge** shown on your rank card and in `/balance`, plus a permanent bonus to "
            "XP per message or `/work` income. Effects stack by taking the highest value, so buying the same item "
            "again raises its quantity but not its bonus.\n\n"
            "**Role items** — a moderator can link a Discord role to an item. `/buy` then gives the buyer that role "
            "straight away, and `/shop` shows the role under the item. The bot's own role must be above the sold "
            "role in the server role list.\n\n"
            "**`/leaderboard`** — paged top 100 balances above zero, 10 per page, medals for the top 3, shown "
            "publicly. When staff set a leaderboard channel the command only works there; otherwise it works everywhere.\n\n"
            "**`/economy_config`** (Manage Messages) — a private panel, saved per server and all values validated:\n"
            "- press **Change Values** to edit all four values in one form; an empty box keeps the current value\n"
            "- **Work cooldown** in minutes — 0 disables it, maximum 10,080 (7 days)\n"
            "- **Minimum** and **Maximum income** — up to 100,000 each; the minimum cannot be higher than the maximum\n"
            "- **`/bobux` grant cap** — largest single grant moderators may give (default 1,000,000, at least 1); "
            "only the server owner can exceed it\n"
            "- **Reset to Defaults** asks once and then restores 30 minutes, 50-150 Bobux and a 1,000,000 cap",
        ),
        (
            "🛒 Marketplace",
            "**For members**\n"
            "1. Press **Open Request** on the marketplace panel — the rest happens in your DMs.\n"
            "2. Choose the listing type: **Sell Services** or **Buy or Hire**.\n"
            "3. Choose skills, then **Fill Details Form** for the title, description, rates/budget and portfolio.\n"
            "4. Type `abort` in the DM (or press Cancel) at any time to stop.\n\n"
            "Staff review the draft and press **Accept** (published to the Sell Services or Buy or Hire channel, the "
            "author gets a DM) or **Deny** (a reason is required and sent to the author).\n\n"
            "**On a live listing** press **Contact Poster** to send the poster a private inquiry through the bot. "
            "There is a per-listing cooldown, and it fails if the poster has DMs closed.\n\n"
            "**`/mypost`** — pick a listing from the dropdown, then **Edit** (live listings only), **Renew** (resets the "
            "expiry clock), **Close** (confirm with *Yes, close it*) or **Back**.\n\n"
            "**`/market_search [skill] [listing_type] [keyword]`** — browse live listings.\n\n"
            "**Staff setup**\n"
            "- `/setup_market` — panel for the text, the listing types and the skills, then post the panel\n"
            "- `/set_channel` — private panel to set or clear the channel of each setting\n"
            "- `/market_limits` — private panel with the posting cooldown (default 24 h), max active posts (default 3) "
            "and listing expiry (default 14 days); **Change Limits** edits all three, **Reset to Defaults** asks once "
            "and then restores them; 0 turns a limit off\n"
            "- `/settings` — private panel: the channel of each setting, clear a lock, the posting limits "
            "and economy values, and a button for the limits panel\n"
            "- `/postremove <post_id>`, `/marketplaceban <user>`, `/marketplaceunban <user>` — moderation\n"
            "Live listings expire automatically; owners renew them from `/mypost`.",
        ),
        (
            "🧩 Roles, automation & announcements",
            "**Role picker** — `/rolepicker` (Manage Messages) opens a two-step wizard: title, description and an optional "
            "image, then up to 25 roles plus the destination channel. **Send Role Picker** posts a panel whose dropdown "
            "lets members add or remove those roles themselves.\n\n"
            "**Server info** — `/set_server_info` (Manage Messages) sets the description shown by `/serverinfo` and used "
            "when someone asks the bot about the server. Leave it empty to fall back to the server's own description.\n\n"
            "**Auto messages** — a random message from a channel's pool is posted on an interval. "
            "`/add_auto_msg` opens one private panel: pick the channel, press **Add Message** to write a "
            "message (the first message of a new channel needs an interval, minimum 1 minute), press "
            "**Change Interval** to change the pace, use the dropdowns to edit or delete a message, "
            "and read the **next post** time in the panel.\n"
            "The older commands still work and need Manage Messages: `/set_auto_interval <channel> <delay_minutes>`, "
            "`/list_auto_msgs` and `/delete_auto_msg <msg_id>`.\n\n"
            "**Announcements**\n"
            "- `/say` — open a panel: pick one or more channels, write the message (up to 2500 characters), "
            "choose plain message or embed (with optional title and color), then send\n"
            "- `/devlog <version> <title> <changes> <channel>` — formatted update announcement",
        ),
        (
            "🎨 Animator ranks",
            "**For members**\n"
            "1. Use **`/rank_apply`** and pick a rank, or pick one in the **Animator ranks** panel.\n"
            "2. The bot opens a private thread and asks up to **5 questions**: tools, portfolio, best skill, \n"
            "team or paid work, and why the rank fits you. Answer in your own words.\n"
            "3. Type `cancel` in the thread to stop an application.\n"
            "4. The staff review your answers. You get a DM when they decide.\n\n"
            "**The three ranks**\n"
            "- **Newbie** - starts animating, has at least one finished animation.\n"
            "- **Intermediate** - animates regularly, uses timing and easing, has a small portfolio.\n"
            "- **Veteran** - years of experience, polished portfolio, paid or team projects.\n"
            "The staff can rename each rank and change what it needs.\n\n"
            "**What the AI does**\n"
            "When an AI provider is set, the bot writes the questions from your answers. After the \n"
            "interview it scores the application out of 100, suggests a rank and writes a reason.\n"
            "A score below 60 is a recommendation to decline.\n\n"
            "**How the decision is made** - set by the staff with `/rank_setup`:\n"
            "- **AI recommends, staff decides** - a moderator presses **Accept** or **Deny** on the review message.\n"
            "- **AI decides automatically** - accept gives the role and sends the DM, reject sends the reason.\n"
            "  The decision is posted for the record.\n"
            "- **No AI, staff decides** - the fixed questions, and a moderator decides. This mode is also used \n"
            "  when no AI provider is configured.\n\n"
            "**Staff setup**\n"
            "- `/rank_setup` - pick a rank, then its role; **Edit Rank** changes the name and the needs; \n"
            "  the channel dropdown sets the review channel; **Change Mode** switches the three modes; \n"
            "  **Post Apply Panel** posts the public panel.\n"
            "- The bot's role must be above every rank role, and it must be allowed to create private threads.\n"
            "- Accept adds the new rank and removes the other two, so a member holds one animator rank.\n"
            "- The review channel can also be set with `/set_channel`. Without it, the review is posted in \n"
            "  the application thread.\n"
            "- A deny needs a reason, and the reason is sent to the applicant. Every decision goes to the \n"
            "  mod-log channel when one is set.",
        ),
        (
            "💬 Chatting with the bot",
            f"Mention the bot, reply to one of its messages, or start a message with its name (`{BOT_NAME}`, or "
            f"`hey {BOT_NAME}`). It is not a language model: it matches patterns and answers from a fixed set of "
            "intents, in English and Indonesian.\n\n"
            "**Small talk** — greetings, how it is doing, who it is, thanks, apologies, compliments, goodbyes, "
            "laughs, short acknowledgements, and support when you sound down.\n\n"
            "**About the server** — the description, member count, owner, and where the role picker is.\n\n"
            "**Games & fun** — dice (`roll a d20`), coin flips, either/or choices (`pizza or burger`), ratings, "
            "jokes, riddles, fun facts, rock paper scissors, truth or dare, would you rather, and a magic 8-ball "
            "for yes/no questions.\n\n"
            "**Utilities** — simple maths, password generator, UUID, word counting, summing numbers.\n\n"
            "**Help** — `what can you do?` or `kamu bisa apa?` returns the short feature card, and "
            "`how do I use the marketplace?` explains the posting flow.\n\n"
            "**Marketplace DMs** — while posting, `abort` in the DM cancels the listing.",
        ),
        (
            "📋 Commands — everyone",
            "**`/guide`** — this guide\n"
            "**`/help`** — short feature card\n"
            "**`/rank [user]`** — rank card image\n"
            f"**`/balance [user]`** — {CURRENCY} balance\n"
            "**`/daily`** — daily reward\n"
            "**`/work`** — work a shift\n"
            f"**`/pay <user> <amount>`** — transfer {CURRENCY}\n"
            f"**`/blackjack <bet>`** — play a hand of blackjack with {CURRENCY}\n"
            "**`/leaderboard`** — richest members, paged (may be limited to one channel)\n"
            "**`/shop`** — browse the item catalogue\n"
            "**`/buy <item>`** — buy an item with Bobux\n"
            "**`/inventory`** — your items and their effects\n"
            "**`/achievements [member]`** — achievements and badge progress of you or another member\n"
            "**`/badge`** — choose the badge on your rank card\n"
            "**`/rank_apply [tier]`** — apply for an animator rank (newbie, intermediate, veteran)\n"
            "**`/mypost`** — manage your marketplace listings\n"
            "**`/market_search [skill] [listing_type] [keyword]`** — browse live listings\n"
            "**`/serverinfo`** — server description\n"
            "**`/roll [max_value]`** — random number from 1 to max (default 100), shown with a dice "
            "emoji; a six sided roll also shows the die face\n"
            "**`/coinflip`** — heads or tails\n"
            "**`/rate <thing>`** — rate anything from 0% to 100%\n\n"
            "Every command works in servers only. Optional arguments in `[brackets]` can be left out.",
        ),
        (
            "🔧 Commands — moderators",
            "**Manage Messages** — one permission opens every command below.\n"
            "`/add_auto_msg` — panel to manage a channel's auto-message pool (add, edit, set interval, delete)\n"
            "`/set_auto_interval <channel> <delay_minutes>` — change a pool's pace\n"
            "`/list_auto_msgs` — list pools, message IDs and intervals\n"
            "`/delete_auto_msg <msg_id>` — delete a pool message\n"
            "`/say` — panel to send a message as the bot to one or more channels (up to 2500 characters, plain message or embed with optional title and color)\n"
            "`/devlog <version> <title> <changes> <channel>` — post an update announcement\n"
            "`/xp <user> <amount>` — grant XP\n"
            "`/bobux <user> <amount>` — grant Bobux; no self-grants, capped per call (owner can exceed), logged to the mod-log channel\n"
            "`/postremove <post_id>` — remove a listing with a reason\n"
            "`/rolepicker` — post a role picker panel\n"
            "`/marketplaceban <user> [reason]` — revoke marketplace access\n"
            "`/marketplaceunban <user>` — restore marketplace access\n"
            "`/set_item` — panel to create a shop item (name, price, perks, effects and an optional role)\n"
            "`/manage_item` — panel to change or remove a shop item; it pages through 25 items at a time\n"
            "`/level_reward <level> [role]` — give a role at a level, or remove that reward\n"
            "`/level_rewards` — list every level reward in this server\n"
            "`/apply_level_rewards` — give the roles to members who already reached the level\n"
            "`/set_server_info` — set the server description\n"
            "`/economy_config` — panel for the work cooldown, income range and the `/bobux` cap\n"
            "`/setup_market` — panel for the panel text, the listing types and the survey skills, then post it\n"
            "`/settings` — panel to change a channel setting, clear a lock or open the posting limits\n"
            "`/set_channel` — panel for the channel of each setting, with **Clear Setting**\n"
            "`/market_limits` — panel for the posting cooldown, max active posts and listing expiry\n"
            "`/trivia` — open the trivia event panel (moderator)\n"
            "`/welcome` — set the welcome message for new members\n"
            "`/goodbye` — set the goodbye message for members who leave\n"
            "`/rank_setup` — panel for the animator rank roles, criteria, review channel and AI mode",
        ),
        (
            "🎯 Trivia events",
            "**`/trivia`** (Manage Messages) opens a private setup panel only you can use.\n\n"
            "**Filling the panel**\n"
            "1. Choose a **category**: general knowledge, science, history, geography or entertainment — 100 questions each.\n"
            "2. Choose the **channel** where the event runs and, optionally, a **role to ping** for the reminder.\n"
            "   The reminder is posted to the **Trivia Reminder Channel** set with `/set_channel` (defaults to the event channel).\n"
            "3. Press **Configure & Schedule** and fill in the title, number of questions (1-100), start time, "
            "seconds per question (5-300) and points per correct answer (1-100).\n"
            "   Use **Set Description** for an optional event description.\n\n"
            "Start time is entered in **UTC**: `19:30` (today, or tomorrow if that time already passed), "
            "`2026-12-08 19:30`, `+30m`, `in 2h` or `now`. Every time is shown to members as a Discord "
            "timestamp in their own timezone.\n\n"
            "**What happens automatically**\n"
            "- The bot posts a summary when the event is scheduled and a **reminder 15 minutes** before it starts.\n"
            "- At the start time it posts question 1. Members answer with **A/B/C/D**, **1-4** or the option text; "
            "their first answer counts and the bot reacts with ✅ to confirm it was recorded.\n"
            "- When the per-question timer ends, the correct answer is revealed together with everyone who got it, "
            "and each of them earns the configured points. The next question follows immediately.\n"
            "- After the last question the bot posts the final standings: 🥇 🥈 🥉 and the rest of the **top 10**, "
            "plus how many members took part.\n\n"
            "Option order is shuffled per question and every event stores its own question set, "
            "so nothing repeats within a quiz and restarts do not lose progress.\n\n"
            "**Cancelling** — press **Cancel Event** on the panel and pick a scheduled or running event.",
        ),
        (
            "👋 Welcome & goodbye messages",
            "**`/welcome`** (Manage Messages) opens a private setup panel only you can use.\n\n"
            "**Setting it up**\n"
            "1. Pick the channel with the dropdown.\n"
            "2. Press **Edit Message** and write the message (1,500 characters maximum).\n"
            "3. Press **Turn On / Off** to switch the feature on. The channel and message are saved straight away.\n"
            "4. Press **Send Test** to post a sample message in the chosen channel.\n\n"
            "**Variables**\n"
            "- `{user}` mentions the new member.\n"
            "- `{name}` is their display name.\n"
            "- `{server}` is the server name.\n"
            "- `{member_count}` is the member count after the join.\n"
            "Member attributes work too, such as `{user.mention}` or `{user.name}`. "
            "A variable the bot does not know stays in the message as it is, so a typo never breaks the welcome.\n\n"
            "**When a member joins**\n"
            "The bot posts the message in the chosen channel as a plain message. If it cannot post there, "
            "the join is still handled and the error goes to the bot logs.\n\n"
            "**Requirement** — the bot needs the **Server Members Intent** turned on in the Discord developer portal.",
        ),
        (
            "👋 Goodbye messages",
            "**`/goodbye`** (Manage Messages) works like `/welcome`, but the message is posted when a member **leaves** the server.\n\n"
            "**Setting it up**\n"
            "1. Pick the channel with the dropdown.\n"
            "2. Press **Edit Message** and write the message (1,500 characters maximum).\n"
            "3. Press **Turn On / Off** to switch the feature on.\n"
            "4. Press **Send Test** to post a sample message in the chosen channel.\n\n"
            "**Variables** — the same as `/welcome`: `{user}`, `{name}`, `{server}` and `{member_count}`.\n\n"
            "**Note** — the message is posted once, when the member leaves. A member who leaves and rejoins gets it again on the next leave.",
        ),
    ]


def build_pages():
    """Build every guide page as an embed, newest update first."""
    contents = _page_contents()
    total = len(contents)
    pages = []
    for index, (title, description) in enumerate(contents, start=1):
        embed = discord.Embed(
            title=title[:256],
            description=description,
            color=discord.Color.gold() if index == 1 else discord.Color.blue()
        )
        embed.set_footer(text=f"Page {index}/{total} - /guide")
        pages.append(embed)
    return pages


class GuideView(discord.ui.View):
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
            "This guide belongs to someone else. Run `/guide` to open your own.", ephemeral=True
        )
        return False

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True


async def send_guide(interaction: discord.Interaction):
    pages = build_pages()
    await interaction.response.send_message(embed=pages[0], view=GuideView(interaction.user.id, pages))
