# RaDS Discord bot

A Discord community bot written in Python with `discord.py`. Data is stored in SQLite.

## Run

1. Install the dependencies:
   ```
   pip install -r requirements.txt
   ```
2. Set the environment variables. The bot reads them from the environment, and also from a `.env` file in the project folder if one exists (real environment variables take priority). On hosts like WispByte, put `DISCORD_TOKEN=your_token` in `.env` in the server root if the Startup page has no field for it.
3. Start the bot:
   ```
   python main.py
   ```

`DISCORD_TOKEN` is required. Turn on **Server Members Intent** in the Discord Developer Portal, because the welcome and goodbye messages need the member join and leave events.

## Ticket panel and rank applications

Moderators post one **ticket panel** with `/ticket post`. Each button is a topic: **General support**, **Report a scam**, **Developer Ranking**, **Staff/User Report**, and any topic the staff adds. The default topics are added once per server.

- A **ticket** topic opens a private thread and pings the topic's staff role. The member and the staff talk there. The ticket owner or a moderator presses **Close ticket** to close the thread.
- A **rank** topic opens the rank picker. The member picks a role track (Animator, Artist, ...) and one of three tiers: **Newbie**, **Intermediate** and **Veteran**. The bot opens a private thread and asks up to 5 questions. A moderator reviews the answers.

Ticket commands (Manage Messages):

- `/ticket post [channel]` - post the ticket panel.
- `/ticket setup` - panel for topics: staff role, log channel, edit, add, delete and change kind.
- `/ticket add <name> [description] [emoji] [kind]` - add a topic.
- `/ticket remove <topic>` - remove a topic.

Rank commands (Manage Messages):

- `/rankadmin track-add <name> [description] [emoji]` - add a role track with the three tiers.
- `/rankadmin track-remove <track>` - remove a role track.
- `/rankadmin tier <track> <tier> [role] [label] [criteria]` - change one tier directly.
- `/rankadmin setup` - panel for tracks and tiers: pick a track and a tier, pick its role, **Edit Tier**, **Add Track**, the review channel and **Change Mode**.

Tier setup:

1. Pick a track and a tier, then pick its role. The bot's role must be above that role.
2. Press **Edit Tier** to change the name and what the tier needs.
3. Pick the review channel. Without it, the review is posted in the application thread. `/settings` > **Channel Settings** can also set it.
4. Press **Change Mode** to pick one of three modes:
   - **AI recommends, staff decides** (default): the AI asks the questions, then gives a score, a suggested tier and a reason. A moderator presses **Accept** or **Deny**.
   - **AI decides automatically**: the role is given, or the application is declined, with no moderator click. The decision is posted in the review channel.
   - **No AI, staff decides**: five fixed questions; a moderator decides.

The AI interview needs one AI provider from the table below. Without a provider the bot uses five fixed questions and staff decide.

A deny needs a reason; it is sent to the applicant. Every decision goes to the mod-log channel when one is set. Accepting a rank removes the other two tiers of the same track, so a member holds one rank per track.

## AI chat mode

The bot works without AI. When an AI provider is set, it also answers messages that the built-in replies do not match.

Set one provider. If you set more than one, the bot uses the first one in this order: `groq`, `gemini`, `ollama`, `anthropic`, `openai`, `cloudflare`. If that provider fails or hits its quota, the bot tries the next one that has a key. Only the first provider uses `AI_MODEL`; the fallback uses its own default model.

| Variable | Meaning |
| --- | --- |
| `AI_PROVIDER` | Optional. Force one provider: `groq`, `gemini`, `ollama`, `openai`, `anthropic`, `cloudflare`. |
| `AI_MODEL` | Optional. Model name. Defaults to the model of the provider. |
| `GROQ_API_KEY` | Groq key. Free. You can put several keys separated by commas, or use `GROQ_API_KEY_2` for a second key. |
| `GROQ_API_KEY_2` | Optional second Groq key. Used when the first key runs out of quota. |
| `GEMINI_API_KEY` | Google Gemini key. Free tier. |
| `OLLAMA_HOST` | Ollama server address, for example `http://localhost:11434`. Free, no key. |
| `ANTHROPIC_API_KEY` | Anthropic key. Paid. |
| `OPENAI_API_KEY` | OpenAI key. Paid. |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare account ID for Workers AI. |
| `CLOUDFLARE_API_TOKEN` | Cloudflare API token with Workers AI read permission. `CLOUDFLARE_API_KEY` also works. |
| `CLOUDFLARE_VISION_MODEL` | Optional. Vision model for images and videos. Defaults to `@cf/qwen/qwen3.8-27b`. |
| `AI_BASE_URL` | Any OpenAI-compatible endpoint (Gemini, OpenRouter and others). |
| `AI_API_KEY` | Key for `AI_BASE_URL`. |

### Auto-reply (no mention needed)

By default the bot answers only when someone mentions it, calls its name or replies to it. Auto-reply makes the bot answer normal chat messages too, without a trigger. It still needs an AI provider.

Turn it on per server from Discord:

1. Run `/settings` (Manage Messages).
2. Press **Auto-Reply: Off**. The button changes to **Auto-Reply: On**.

Messages that start with `!` are never taken over by auto-reply; prefix commands keep working. The bot still uses a short per-user cooldown to prevent spam.

Auto-reply does not answer every message:

- It skips a message when the member is replying to another member, or when another member posted in the same channel within the last `AI_AUTO_REPLY_CHAT_WINDOW` seconds (default `20`).
- It waits `AI_AUTO_REPLY_COOLDOWN` seconds (default `60`) between auto-replies in the same channel.
- It only auto-replies to a share of messages, set by `AI_AUTO_REPLY_CHANCE` (default `0.25`, so about 1 in 4 messages).

Mentions, name calls and replies to the bot always get a reply, whatever these settings say.

You can also set the default for every server with the `AI_AUTO_REPLY` environment variable (`1` or `true` turns it on). A server setting made from `/settings` overrides that default.

### GIF replies

When `GIPHY_API_KEY` is set, the AI can add one GIF to a reply when a GIF fits the mood or topic. It skips GIFs for serious, sensitive, factual, learning and code replies. The GIF comes from GIPHY as an image in the reply, and the bot picks a result that matches the AI's search phrase.

1. Create a free GIPHY account at https://developers.giphy.com/dashboard/ and create an API key.
2. Save the key as `GIPHY_API_KEY` in the bot's environment and restart the bot.

Free GIPHY keys allow about 100 API calls per hour. Search results are cached for one hour. Without `GIPHY_API_KEY`, the bot replies with text only.

### Images

Mention the bot with an image attached, or reply to a message that has an image, and ask about it. You do not need to write text: the bot then describes the image. The bot reads PNG, JPEG, WebP and GIF, up to 4 images of 8 MB each per message.

Images use a vision model, because the text model cannot see them:

| Provider | Vision model |
| --- | --- |
| `groq` | `qwen/qwen3.8-27b` |
| `gemini` | `gemini-3.8-flash` |
| `openai` | `gpt-4o-mini` |
| `cloudflare` | `@cf/qwen/qwen3.8-27b` |
| `AI_BASE_URL` | the model in `AI_MODEL` |

`ollama` and `anthropic` are skipped when a message has an image, so the bot needs `GROQ_API_KEY` or `GEMINI_API_KEY` for images. Without them it replies that it cannot look at images.

Cloudflare is used for vision only: when a message has an image or video, the bot can use Cloudflare. For plain text, Cloudflare is skipped if another provider is available.

### Videos

Mention the bot with a video attached, or reply to a message that has a video, and ask about it. You do not need to write text: the bot then describes the video. The bot reads common video formats (MP4, WebM, MOV, MKV, AVI, MPEG, M4V), up to 2 videos of 20 MB each per message. It extracts a few frames from each video and sends them to the vision model, so it works with the same providers as images.

Video processing needs `ffmpeg`. The bot bundles it through the `imageio-ffmpeg` package listed in `requirements.txt`; if it is missing it replies that it cannot read videos. `ollama` and `anthropic` are skipped when a message has a video, so the bot needs `GROQ_API_KEY` or `GEMINI_API_KEY` for videos.

### Groq (free)

1. Sign up at https://console.groq.com. No credit card is needed.
2. Open **API Keys**, create a key and copy it.
3. Set:
   ```
   GROQ_API_KEY=gsk_...
   ```
   For a second key that is used when the first runs out of quota, set `GROQ_API_KEY_2=gsk_...` (or put both keys in `GROQ_API_KEY` separated by commas).
4. Restart the bot.

### Gemini (free tier)

A Google AI Pro subscription covers the Gemini app only. API calls need a separate key.

1. Open https://aistudio.google.com/apikey and create an API key.
2. Set:
   ```
   GEMINI_API_KEY=your_key
   ```
3. Restart the bot. The startup log shows `AI: gemini gemini-3.8-flash`.

Free tier models change over time. Check your limits at https://ai.google.dev/gemini-api/docs/rate-limits. To use a paid model, link Cloud Billing to the project.

If `GROQ_API_KEY` is also set, Groq wins and Gemini becomes the fallback. When Groq fails or hits its daily limit, the bot asks Gemini and the console prints `AI fallback: gemini answered after groq failed`. Add `AI_PROVIDER=gemini` to make Gemini the main provider instead.

### Ollama (free, runs on your machine)

1. Install Ollama from https://ollama.com/download.
2. Download a model: `ollama pull llama3.2`
3. Start the server: `ollama serve`
4. Set:
   ```
   OLLAMA_HOST=http://localhost:11434
   ```
5. Restart the bot.

Ollama must run on the same machine as the bot. `localhost` on a hosting service points to the hosting machine.

### Change the model

Set `AI_MODEL` to a model name from the provider. For Groq, the free models are `openai/gpt-oss-120b`, `openai/gpt-oss-20b` and `qwen/qwen3.8-27b`. The full list is at https://console.groq.com/docs/models.

```
GROQ_API_KEY=gsk_...
AI_MODEL=openai/gpt-oss-20b
```

With Ollama, the value must be a model you pulled, for example `AI_MODEL=llama3.2`.

### Another provider

```
AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
AI_API_KEY=your_key
AI_MODEL=gemini-3.8-flash
```

If a request fails, the bot prints the error and falls back to the normal replies. The endpoint gets the image as a `data:` URI in an `image_url` part, so it must accept the OpenAI image format (for example OpenRouter).

## Auto-Mod

The bot deletes spam and dangerous links automatically. Open `/settings` > **Auto-Mod** (Manage Messages) to change it. It is on by default in every channel of every server.

- **Spam**: 3 same messages in 30 seconds, 5 messages in 5 seconds (flood), or 5 mentions / `@everyone` / `@here` in one message. The bot deletes the message, gives the member a 10 minute timeout, and sends the message to the mod-log channel.
- **Dangerous links**: a built-in list of common URL shorteners and IP-logger sites, plus extra domains added by staff. The bot replies `This link is not allowed here.`, deletes the message, and sends it to the mod-log channel. No timeout.
- **Panel**: **Turn On / Off**, flood limit (1-50), timeout duration (1-40,320 minutes), extra domains, excluded channels and excluded roles. Administrators and members with Manage Messages are always exempt.
- `/manage blocklist <action> [domain]` (Manage Messages): view, add, or remove extra blocked domains.
