import discord

BOT_NAME = "RaDS"
CURRENCY = "Bobux"
CURRENCY_EMOJI = "🅱️"

# Halaman pertama guide selalu berisi update terbaru.
# Setiap push/update: tambahkan entri baru di urutan PALING ATAS daftar ini.
UPDATES = [
    {
        "version": "2026-12-15",
        "title": "A full Marketplace guide",
        "items": [
            "The **Marketplace** part of `/guide` is now two full pages: one for members (posting, managing, searching, contacting) and one for staff (setup, review, moderation, expiry).",
        ],
    },
    {
        "version": "2026-12-10",
        "title": "Level rewards, blackjack & a fix for big shops",
        "items": [
            "**`/level_reward <level> [role]`** (Administrator) gives a role when a member reaches a level. Leave the role out to remove that reward.",
            "Members get the role on the next level up, plus every reward for a lower level they do not have yet. The bot's role must be above the reward role.",
            "**`/level_rewards`** (Administrator) lists every reward in the server, 10 per page.",
            "**`/apply_level_rewards`** (Administrator) gives the roles to members who already passed a level, so an old reward reaches them without another level up.",
            "**`/blackjack <bet>`** plays one hand against the dealer for 10 to 100,000 Bobux: **Hit** takes a card, **Stand** ends your turn. A win pays double and a natural blackjack pays 3:2.",
            "If a blackjack hand times out, the bet comes back and the message says so.",
            "**`/manage_item`** now pages through 25 items at a time, so admins can reach every item in a large shop.",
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
            "**`/economy_config`** (admin) sets the work cooldown and income range for the server.",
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
            "- progress bar to the next level with the exact XP and percentage\n\n"
            "**`/xp <user> <amount>`** (Manage Messages) grants XP by hand; it rolls levels for you, so a large "
            "amount can skip several levels at once.\n\n"
            "**Level rewards**\n"
            "`/level_reward <level> [role]` (Administrator) links a role to a level; leave the role out to "
            "remove that reward. A member who reaches the level gets the role, and also every reward for a "
            "lower level they do not have yet. The bot's own role must be above the reward role.\n"
            "`/level_rewards` (Administrator) shows every reward for this server, 10 per page.\n"
            "`/apply_level_rewards` (Administrator) gives the roles to members who already reached the "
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
            f"- `/work` — a random shift of **50-150 {CURRENCY}** with a 30-minute cooldown (defaults, admin-adjustable).\n\n"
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
            "- `/set_item` (Administrator) — a panel to create a shop item: name, price, optional perks, "
            "optional effects (a badge and XP or work-income bonuses up to 100%), and an optional role to sell.\n"
            "- `/manage_item` (Administrator) — a panel to change the details, effects or role of an existing item, "
            "or to remove it. The item ID never changes, so old purchases keep their name.\n\n"
            "**Item effects**\n"
            "Items can grant a **badge** shown on your rank card and in `/balance`, plus a permanent bonus to "
            "XP per message or `/work` income. Effects stack by taking the highest value, so buying the same item "
            "again raises its quantity but not its bonus.\n\n"
            "**Role items** — an admin can link a Discord role to an item. `/buy` then gives the buyer that role "
            "straight away, and `/shop` shows the role under the item. The bot's own role must be above the sold "
            "role in the server role list.\n\n"
            "**`/leaderboard`** — paged top 100 balances above zero, 10 per page, medals for the top 3, shown "
            "publicly. When staff set a leaderboard channel the command only works there; otherwise it works everywhere.\n\n"
            "**`/economy_config`** (Administrator) — saved per server, all values validated:\n"
            "- `work_cooldown_minutes` — 0 disables the work cooldown, maximum 10,080 (7 days)\n"
            "- `work_min` and `work_max` — income range, up to 100,000 each; the minimum cannot be higher than the maximum\n"
            "- `bobux_cap` — largest single `/bobux` grant moderators may give (default 1,000,000); only the server "
            "owner can exceed it",
        ),
        (
            "🛒 Marketplace",
            "The marketplace connects members who **sell services** with members who **buy or hire**. Every listing "
            "goes through staff review before it is published.\n\n"
            "**Post a listing**\n"
            "1. Find the marketplace panel in the server and press **Open Request**. The bot sends you a DM, and "
            "the rest of the steps happen there. Enable *Direct Messages from server members* in your privacy "
            "settings first, or the bot cannot reach you.\n"
            "2. Pick the listing type: **Sell Services** (you offer your skills) or **Buy or Hire** (you need help "
            "for a project).\n"
            "3. Pick **1 to 3 skills**: Animator, Artist, Builder, Scripting, Sound Composer, UI/UX, VFX, Modeler.\n"
            "4. Press **Fill Details Form** and fill in the title (up to 100 characters), description (up to 1,000), "
            "rates or budget (up to 100) and, if you want, portfolio or contact info (up to 200).\n"
            "5. Send the form. The bot confirms the post ID and sends the listing to staff review.\n\n"
            "Press **Cancel** or type `abort` in the DM to stop at any time. A DM session expires after 15 minutes.\n\n"
            "**Review by staff**\n"
            "- **Accept** publishes the listing in the Sell Services channel or the Buy or Hire channel, and the bot "
            "sends you a DM.\n"
            "- **Deny** needs a reason, and the bot sends that reason to you in a DM.\n"
            "- A listing stays *Pending review* until a moderator decides.\n\n"
            "**Posting limits** (staff can change them)\n"
            "- Wait **24 hours** between listings.\n"
            "- Keep at most **3 pending + live listings** at the same time.\n"
            "- A live listing **expires after 14 days**. The bot warns you by DM 2 days before, so you can renew it.\n\n"
            "**`/mypost`** — shows your pending and live listings. Pick one from the dropdown, then:\n"
            "- **Edit** (live listings only) — change the title, description, rates or portfolio. The public post "
            "updates at once, and staff get a note about the edit.\n"
            "- **Renew** — reset the expiry clock for another full period.\n"
            "- **Close** — confirm with *Yes, close it*. A live post is deleted from the channel. This cannot be undone.\n"
            "- **Back** — return to the listing list.\n\n"
            "**Contact a poster** — on a live listing, press **Contact Poster** and write your message. The bot sends "
            "it to the poster as a private DM. You can contact the same poster again after 30 minutes. This does "
            "not work if the poster has DMs closed, and you cannot contact your own listing.\n\n"
            "**`/market_search [skill] [listing_type] [keyword]`** — shows up to 8 live listings, newest first. "
            "Filter by skill, by type, or search words in the title and description. Only you see the result, and "
            "each result has a link to jump to the post.\n\n"
            "**Listing statuses**: Pending review, Live, Denied, Removed, Closed, Expired.",
        ),
        (
            "🛡️ Marketplace — staff",
            "**Setup** (Administrator)\n"
            "1. `/set_channel` — set the **Post Review Channel**, the **LFD Channel (Sell Services)** and the "
            "**FHD Channel (Buy or Hire)**. Give the bot permission to send messages and embeds in all three.\n"
            "2. `/setup_market` — post the marketplace panel with its **Open Request** button in the current "
            "channel. The panel keeps working after a restart.\n"
            "3. `/market_limits [cooldown_hours] [max_active_posts] [expiry_days]` — defaults are 24 hours, "
            "3 listings and 14 days. Set a value to `0` to disable that limit. Negative values are rejected.\n"
            "4. `/settings` — show the configured channels, the posting limits and the economy settings.\n\n"
            "**Review**\n"
            "Every new draft is posted to the Post Review Channel with **Accept** and **Deny** buttons.\n"
            "- **Accept** checks the target channel first. If the target channel is not set, the post stays pending "
            "and the bot tells you to run `/set_channel`. Otherwise the listing is published in the Sell Services "
            "or Buy or Hire channel and the author gets a DM. If two staff press Accept at the same time, only "
            "one post is published.\n"
            "- **Deny** opens a form that needs a reason. The bot marks the post *Denied* and sends the reason to "
            "the author.\n"
            "- A reviewed post cannot be reviewed again.\n"
            "- When an author edits a live listing, the bot posts a copy of the changes in the Post Review "
            "Channel so staff can check them.\n\n"
            "**Moderation**\n"
            "- `/postremove <post_id>` (Manage Messages) — asks for a reason, marks the post *Removed*, deletes "
            "the public message and sends the reason to the author by DM. If the message cannot be deleted, the "
            "bot says why.\n"
            "- `/marketplaceban <user> [reason]` (Manage Roles) — blocks the user from viewing the Sell Services "
            "and Buy or Hire channels and sends the user a DM with the reason.\n"
            "- `/marketplaceunban <user>` (Manage Roles) — removes that block and tells the user by DM.\n\n"
            "**Expiry**\n"
            "The bot checks live listings at a regular interval. It sends a reminder DM 2 days before a listing "
            "expires. When the listing expires, the bot deletes the public post and sends the author a DM. "
            "Authors renew a listing from `/mypost`. Set `expiry_days` to `0` to turn expiry off.",
        ),
        (
            "🧩 Roles, automation & announcements",
            "**Role picker** — `/rolepicker` (Manage Roles) opens a two-step wizard: title, description and an optional "
            "image, then up to 25 roles plus the destination channel. **Send Role Picker** posts a panel whose dropdown "
            "lets members add or remove those roles themselves.\n\n"
            "**Server info** — `/set_server_info` (Administrator) sets the description shown by `/serverinfo` and used "
            "when someone asks the bot about the server. Leave it empty to fall back to the server's own description.\n\n"
            "**Auto messages** — a random message from a channel's pool is posted on an interval:\n"
            "- `/add_auto_msg <channel> <message> [delay_minutes]` — the first message of a new channel needs the interval (minimum 1 minute)\n"
            "- `/set_auto_interval <channel> <delay_minutes>` — change the pace\n"
            "- `/list_auto_msgs` — every pool with message IDs and intervals\n"
            "- `/delete_auto_msg <msg_id>` — remove one message by its ID\n"
            "All four need Manage Messages.\n\n"
            "**Announcements**\n"
            "- `/say` — open a panel: pick the channel, write the message, choose plain message or embed (with optional title and color), then send\n"
            "- `/devlog <version> <title> <changes> <channel>` — formatted update announcement",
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
            "🔧 Commands — staff & admins",
            "**Manage Messages**\n"
            "`/add_auto_msg <channel> <message> [delay_minutes]` — add a message to a channel's pool\n"
            "`/set_auto_interval <channel> <delay_minutes>` — change a pool's pace\n"
            "`/list_auto_msgs` — list pools, message IDs and intervals\n"
            "`/delete_auto_msg <msg_id>` — delete a pool message\n"
            "`/say` — panel to send a message as the bot (plain message or embed with optional title and color)\n"
            "`/devlog <version> <title> <changes> <channel>` — post an update announcement\n"
            "`/xp <user> <amount>` — grant XP\n"
            "`/bobux <user> <amount>` — grant Bobux; no self-grants, capped per call (owner can exceed), logged to the mod-log channel\n"
            "`/postremove <post_id>` — remove a listing with a reason\n\n"
            "**Manage Roles**\n"
            "`/rolepicker` — post a role picker panel\n"
            "`/marketplaceban <user> [reason]` — revoke marketplace access\n"
            "`/marketplaceunban <user>` — restore marketplace access\n\n"
            "**Administrator**\n"
            "`/set_item` — panel to create a shop item (name, price, perks, effects and an optional role)\n"
            "`/manage_item` — panel to change or remove a shop item; it pages through 25 items at a time\n"
            "`/level_reward <level> [role]` — give a role at a level, or remove that reward\n"
            "`/level_rewards` — list every level reward in this server\n"
            "`/apply_level_rewards` — give the roles to members who already reached the level\n"
            "`/set_server_info` — set the server description\n"
            "`/economy_config [work_cooldown_minutes] [work_min] [work_max] [bobux_cap]` — work cooldown, income and the `/bobux` cap\n"
            "`/setup_market` — post the marketplace panel\n"
            "`/settings` — show the current configuration\n"
            "`/set_channel <target> <channel>` — marketplace, leaderboard, shop and mod-log channels\n"
            "`/market_limits [cooldown_hours] [max_active_posts] [expiry_days]` — posting limits\n"
            "`/trivia` — open the trivia event panel (moderator)",
        ),
        (
            "🎯 Trivia events",
            "**`/trivia`** (Manage Messages) opens a private setup panel only you can use.\n\n"
            "**Filling the panel**\n"
            "1. Choose a **category**: general knowledge, science, history, geography or entertainment — 100 questions each.\n"
            "2. Choose the **channel** where the event runs and, optionally, a **role to ping** for the reminder.\n"
            "   The reminder is posted to the **Trivia Reminder Channel** set with `/set_channel` (defaults to the event channel).\n"
            "3. Press **Configure & Schedule** and fill in the title, number of questions (1-100), start time, "
            "seconds per question (5-300) and points per correct answer (1-100).\n\n"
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
