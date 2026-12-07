# Setup Guide — Automatic Football Facebook Page Bot

The bot publishes directly to a Facebook Page through Meta's Graph API. You need
a Meta developer app and a Page access token.

---

## What the bot does

A daemon polls **BBC Sport football** every 30 seconds. Each new item that is
football-related, postable, within the 30-minute freshness window, and not a
duplicate is queued for the Facebook Page. Its score orders items with the same
publication time; it no longer blocks lower-scoring news.
Stories naming major clubs from the top five leagues or national teams are
prioritized ahead of other new items, even if another story is slightly newer.
This check matches whole club/country names in the headline and summary against
the maintained `_MAJOR_TEAMS` list in `src/news_fetcher.py`; it does not query
live league tables or national rankings.

```
BBC RSS ──poll 30s──▶ filter ──▶ image + caption ──▶ Meta Graph API ──▶ Facebook Page
                        │
                        ├─ published < 30 min ago?
                        ├─ actually football?
                        ├─ postable content?
                        ├─ not already posted / not a retelling?
                        └─ no daily post cap
```

Up to 20 new stories are handled per pass, newest first, with no added wait
between stories. Each photo is published first, followed by its matching Reel;
upload and video processing time still affect when later stories finish.

Each post is a branded 1080×1350 image with the headline overlaid, plus an
AI-written caption (hook, context, fan question, hashtags, source credit).
After the normal post is confirmed, the same image and exact caption are made
into a 10-second Reel and published through the Graph API. A failed Reel
never removes or retries the successful normal post.

If Telegram credentials are configured, each new RSS item is reported once in
a compact decision digest: ✅ approved items are queued for Facebook, while ❌
rejected new items include the filter reason and source link. Old items retained
in BBC's rolling RSS feed are skipped without one alert per stale article.

---

## Whatgi you need (all free)

| Service | What for | Link |
|---------|----------|------|
| **Meta Developer app** | Facebook Page publishing access | developers.facebook.com |
| **Pexels** | Fallback background photos | pexels.com/api |
| **Groq** *(optional)* | AI-written captions via Llama 3.1 | console.groq.com |
| **Telegram Bot** *(optional)* | Approved/rejected story notifications | t.me/BotFather |
| **GitHub** | Free hosting + 24/7 scheduler | github.com |

---

## Step 1 — Create a Meta app and Page access token

1. Create an app at [Meta for Developers](https://developers.facebook.com/) and
   add the Facebook Login product.
2. Make sure your Facebook account has the Page task that allows creating
   content. The app needs `pages_manage_posts`, `pages_read_engagement`,
   `pages_show_list`, and `pages_manage_engagement` for the answer comment. The
   person authorizing the app needs the Page's `CREATE_CONTENT` task.
3. Run `.venv-meta/bin/python get_token.py`, then open Graph API Explorer,
   select your app, and generate a user token with `pages_show_list`,
   `pages_read_engagement`, `pages_manage_posts`, and
   `pages_manage_engagement`. Paste that token into the script and select your
   Page. It saves `FB_PAGE_ID` and
   `FB_PAGE_ACCESS_TOKEN` in `.env`.
4. For a production app or Pages you don't own/manage as an app developer, Meta
   may require app review and Advanced Access for the requested permissions.

Keep the Page token private. The bot uses it for both photo posts and Reels.

---

## Step 2 — Get your Pexels API key

1. Go to **pexels.com/api** → Get Started
2. Sign up — no credit card
3. Free tier: 200 requests/hour, 20,000/month

Pexels is only the fallback. The bot prefers the journalist's own photo from the
RSS feed and the article's `og:image`, so most posts never touch it.

---

## Step 3 — Get your Groq API key *(optional but recommended)*

Without Groq the caption falls back to a structured version of the RSS
description. With it, Llama 3.1 writes a proper hook + context + fan question.

1. Go to **console.groq.com** → sign in with Google
2. API Keys → Create API Key
3. Free tier: 14,400 requests/day

---

## Step 4 — Configure your `.env`

```bash
cp .env.example .env
nano .env
```

```
# Required Meta Page credentials
FB_PAGE_ID=123456789
FB_PAGE_ACCESS_TOKEN=EA...
GRAPH_API_VERSION=v27.0

# Required image fallback
PEXELS_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx

# Optional
GROQ_API_KEY=gsk_xxxxx...
PAGE_NAME=FOOTBALL NEWS
TELEGRAM_BOT_TOKEN=123456:abc...
TELEGRAM_CHAT_ID=123456789
```

### All settings

| Variable | Default | What it does |
|---|---|---|
| `FB_PAGE_ID` | — | **Required.** Facebook Page ID |
| `FB_PAGE_ACCESS_TOKEN` | — | **Required.** Page token with content publishing access |
| `IG_USER_ID` | — | Optional; otherwise discovered from the linked Facebook Page |
| `IG_ACCESS_TOKEN` | — | Optional; defaults to the Page token, which needs Instagram publishing access |
| `GRAPH_API_VERSION` | `v27.0` | Graph API version |
| `PEXELS_API_KEY` | — | **Required.** Fallback photo search |
| `GROQ_API_KEY` | — | **Required for Question of the Day**; also writes AI captions |
| `TELEGRAM_BOT_TOKEN` | — | Optional Telegram bot token for status notifications |
| `TELEGRAM_CHAT_ID` | — | Optional personal or group chat receiving status digests |
| `PAGE_NAME` | `FOOTBALL NEWS` | Branding printed on the image |
| `MAX_AGE_MINUTES` | `30` | How new a story must be. This is the freshness gate |
| `POLL_SECONDS` | `30` | How often the daemon re-reads the feed |
| `MAX_RUNTIME_MIN` | `290` | Daemon lifetime before it hands off to the next job |

The daemon also publishes one football Question of the Day at **05:00 Asia/Kathmandu**.
It generates a bank of 20 short, sourced questions, uses one per day, then creates a new
bank while checking saved fact keys to avoid repeats. The question and its playful copy
appear on a generic football crowd image and matching Reel; neither visual search nor
image text receives the answer. The answer is appended to both captions and posted in a
comment on both the photo and Reel. Progress is saved in `question_of_day.json` so a
retry can resume after a partial Meta publish without posting the same item twice.

The daemon snapshots fixtures from the configured leagues at **07:30 Asia/Kathmandu**,
collecting matches scheduled in the following 24 hours. It stores the snapshot in
`daily_fixtures.json` and publishes one combined fixture graphic and caption at
**08:00 Asia/Kathmandu**. A separate 24/7 results worker watches every fixture in
those snapshots, publishes confirmed FT/AET/penalty scorecards to Facebook, then
publishes the same image to Instagram when `IG_USER_ID` and publishing access are
configured. Each platform has its own retry record in `match_results.json`; postponed,
cancelled and abandoned matches are recorded without a final-score post. The result
graphic uses the project football background, team badges, score, half-time score when
the feed supplies it, and goal scorers when ESPN's match summary provides them.
The first result check runs 3 hours 15 minutes after scheduled kickoff. If the provider
has not confirmed the final score yet, it retries every 15 minutes; it makes one
additional check 24 hours after publication for a possible provider correction.
For Instagram, the Meta app/token also needs `instagram_basic` and
`instagram_content_publish` for the Facebook Login flow. Meta fetches the image from
its public URL, so the worker publishes to Facebook first and passes that image URL
to Instagram. Add optional Instagram overrides as GitHub Actions secrets if your
Page token cannot publish to the linked account.

To enable Telegram, create a bot with [@BotFather](https://t.me/BotFather), send
it `/start` (or add it to a group and send a message there), then set its token
and that chat's ID in `.env`. Add the same values as GitHub Actions secrets
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`. The bot reports each RSS story once
and records sent decision IDs in `posted_stories.json` to avoid repeat alerts.

---

## Step 5 — Install dependencies

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

FFmpeg is also required for Reel generation:

```bash
sudo apt-get install ffmpeg       # Ubuntu/Debian
```

GitHub Actions installs it automatically.

Place licensed audio files anywhere inside the `songs/` folder. The Reel creator
randomly chooses from all supported files (`.mp3`, `.wav`, `.m4a`, `.aac`, `.ogg`),
including files in nested folders:

```text
songs/track-one.mp3
songs/collection/track-two.wav
```

Short tracks loop; long tracks are trimmed.

---

## Step 6 — Test before going live

### Preview — lists fresh eligible stories, posts nothing, creates no images

```bash
python main.py --preview       # next 15, newest first
python main.py --preview 30    # next 30
python main.py --telegram-dry-run  # send labeled decisions to Telegram; no Facebook post
```

### Dry run — builds the real image, skips the upload

```bash
python main.py --dry-run
xdg-open dry_run_output.jpg

# Random current article, full POST → REEL sequence without uploads
python3 test_run/make.py --dry-run
```

### Live

```bash
python3 make.py           # one pass
python main.py --daemon   # continuous, this is what CI runs
```

To verify credentials, run `python main.py --preview` first. A live `python
main.py` publishes to the configured Page, so use it only when you intend to
publish.

---

## Step 7 — How stories are scored

The score is **uncapped** — a story matching several signals ranks well clear of
a one-signal story instead of everything tying at a ceiling.

| Signal | Points |
|--------|--------|
| World Cup mentioned | +200 |
| Match result ("beats", "drew", "on penalties", "knocked out") | +150 |
| Hall-of-Fame player named (Messi, Ronaldo, Mbappé…) | +40 each |
| Confirmed transfer ("has signed", "officially unveiled") | +40 |
| Trophy / title won | +35 |
| Manager sacked or appointed | +35 |
| Serious injury or ban | +30 |
| Big money / record fee | +25 |
| Knockout stage (final, semi, quarter) | +25 |
| Major league or competition name | +20 |
| Known club or national team | +20 |
| Goals and in-match action | +20 |
| Scoreline detected ("2-1", "3–0") | +15 |
| Milestone language ("first ever", "record", "history") | +15 |
| Current squad player named | +10 each |
| Rumour language ("linked", "could", "in talks") | −15 |

Squad names are pulled live from TheSportsDB and cached for 7 days — no manual
maintenance.

Scores still appear in preview output and break ties when stories share a
publication time. Every fresh story that passes the content and duplicate
filters is eligible to post, regardless of its score.

Non-football stories are rejected outright, so a horse race cannot score its way
onto your page.

---

## Step 8 — Deploy on GitHub Actions

1. Create a **public GitHub repository** (public = unlimited free Actions minutes)
2. Push the project
3. **Settings → Secrets and variables → Actions → New repository secret**:

   | Secret | Value |
   |--------|-------|
   | `FB_PAGE_ID` | From `python get_token.py` |
   | `FB_PAGE_ACCESS_TOKEN` | From `python get_token.py` |
   | `PEXELS_API_KEY` | From Step 2 |
   | `GROQ_API_KEY` | From Step 3 *(optional)* |
   | `TELEGRAM_BOT_TOKEN` | From `@BotFather` *(optional)* |
   | `TELEGRAM_CHAT_ID` | Your Telegram chat or group ID *(optional)* |
   | `PAGE_NAME` | e.g. `FOOTBALL NEWS` |

   Everything else is set as plain `env:` values in the workflow file — edit
   `.github/workflows/auto_post.yml` to tune them.

4. **Actions tab → Auto Post Football News → Run workflow** to start the chain.

### How 24/7 works

Each job runs the daemon for `MAX_RUNTIME_MIN` (290), then dispatches its own
successor before exiting. `workflow_dispatch` fires within seconds, unlike cron
which GitHub can delay by hours. The `cron: "3 */5 * * *"` line is only a
backstop to revive the chain if it ever dies.

Two consequences worth knowing:

- There is a **~1–2 minute gap** at each handoff (checkout + pip install) where
  nothing is polling.
- The bot can catch up after a short interruption if a story remains in the RSS
  feed and is still within the 30-minute freshness window. Older items are
  skipped as stale.

State (`posted_stories.json`) is committed back to the repo after each polling
pass, so the bot can recognize stories it already published after a restart.

---

## Run modes

| Command | What it does |
|---------|-------------|
| `python main.py --preview` | List the next 15 fresh stories — nothing posted |
| `python main.py --preview 30` | Same, show next 30 |
| `python main.py --dry-run` | Build image, skip the upload |
| `python main.py` | One pass — post everything new that qualifies |
| `python main.py --daemon` | Continuous polling; what GitHub Actions runs |

---

## Image sources (priority order)

1. Photo embedded in the RSS entry (the journalist's own image)
2. `og:image` from the article page
3. Player photo from TheSportsDB
4. Team fan art from TheSportsDB
5. Wikipedia player headshot
6. Pexels keyword search
7. Solid green fallback

---

## Troubleshooting

| Symptom | Cause |
|---|---|
| `❌ Missing environment variable(s): FB_PAGE_ID, FB_PAGE_ACCESS_TOKEN` | Add the Page credentials as GitHub Actions secrets |
| Nothing posts, no errors | No new postable BBC stories appeared in the freshness window. Run `--preview` to inspect the feed |
| Graph API returns a permissions error | Check Page access, token permissions, and app review status |
| Posts stop mid-day | Daily cap hit or Page token/app access needs attention |
| A story you saw on BBC never posted | It may have been filtered as non-postable, duplicated, or older than the freshness window |

---

## Cost summary

| Item | Cost |
|------|------|
| Meta Graph API | No per-post publishing fee |
| Pexels API | Free |
| Groq API | Free |
| TheSportsDB API | Free |
| GitHub Actions | Free (public repo) |
| **Total** | **$0** |
