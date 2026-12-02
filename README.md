# Huntly AI

**A free, open-source AI client acquisition agent for video editors.**

Huntly finds creators and job postings that need a video editor, writes a personalised message for each one, creates Gmail drafts (or sends), tracks everything in a Google Sheets CRM, and follows up on Day 3 and Day 7. You run one command.

```bash
huntly auto all
```

- **Free:** Python, free API tiers, free AI providers (Groq / Gemini / OpenRouter / Ollama).
- **Safe by default:** emails go to your Gmail **Drafts**. Nothing sends until you switch to send mode.
- **Honest:** the AI cannot invent clients, results or links. See [Guardrails](#guardrails).
- **MIT licensed.**

---

## How it works

```
sources ──► score & dedupe ──► AI writes message ──► Gmail draft/send ──► Google Sheets CRM
  │                                   │                                        ▲
  │                                   └─ no public email? ► apply_ready ───────┤
  └─ YouTube · OnlineJobs.ph · Remotive · RemoteOK · Jobicy · Himalayas · CSV  │
                                                                               │
 Gmail sync (replies / bounces / opt-outs) ──► Day 3 + Day 7 follow-ups ───────┘
```

| Source | How | Contact |
|---|---|---|
| **YouTube** | Data API v3 finds creator channels, filters by subscribers and recent uploads, reads the **business email the creator wrote publicly** in their channel description | Cold email |
| **OnlineJobs.ph** | Public listing pages (robots.txt honoured, rate-limited) | Employers rarely publish an email, so you get a ready-to-submit **application message** |
| **Remotive, RemoteOK, Jobicy, Himalayas** | Free public APIs, cached to respect their limits | Email if the posting has one, otherwise application message |
| **CSV import** | LinkedIn, Indeed, JobStreet, Glassdoor and anything else | Same as above |

> **LinkedIn, Indeed, JobStreet and Glassdoor are CSV-only.** They have no free public API and block scrapers, so Huntly deliberately does not scrape them. Export or copy listings to a CSV and drop it in `imports/`.

## Honest note about "fully automatic applying"

- **Email outreach and email applications are fully automatic** (draft or send).
- **Job-board applications are not submitted for you.** OnlineJobs.ph, Remotive, Himalayas etc. require applying on their sites (Himalayas' terms require using its apply link). Huntly writes a tailored message for every opening and queues it: run `huntly queue --open` to see the message and open the job link, paste, submit, then `huntly mark <id> applied`. Automating logins and form submissions on those sites would break their terms and risk your accounts.

---

## Browser-based hosting

Huntly includes a hosted-web deployment starter in `render.yaml` and `DEPLOYMENT.md`. Deploy it to a Python host to get an HTTPS URL that opens in a browser without an app download. The hosted dashboard supports a branded password sign-in and protected session cookie. Follow `DEPLOYMENT.md` carefully before deploying; Google OAuth files and API keys must be configured as private hosting secrets.

**Important:** this is currently a single shared workspace tied to one Google account/Sheet, not a multi-tenant SaaS. Everyone with the shared password can access the same CRM. Do not use it for unrelated customers without adding separate accounts and data isolation.

## Quick start

Requires Python 3.10+.

```bash
git clone https://github.com/itsmdevz/huntly-ai && cd huntly-ai
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .
huntly init          # creates .env and imports/
```

1. **Edit `.env`**: your name, portfolio, reel, experience (only true claims), tools.
2. **Add a free AI key** (any one): [Groq](https://console.groq.com/keys), [Gemini](https://aistudio.google.com/apikey), [OpenRouter](https://openrouter.ai/keys), or install [Ollama](https://ollama.com). With no AI, Huntly uses built-in templates.
3. **Add a YouTube API key** (free): Google Cloud Console → enable *YouTube Data API v3* → Credentials → API key → `YOUTUBE_API_KEY`.
4. **Google sign-in** ([setup below](#google-setup)), then:

```bash
huntly doctor                 # checks everything
huntly auth                   # signs in, creates your "Huntly AI CRM" sheet
huntly auto all --dry-run     # preview: no Google, nothing saved or sent
huntly auto all               # real run: drafts in Gmail + rows in Sheets
```

### Google setup

1. [Google Cloud Console](https://console.cloud.google.com/) → create a project.
2. Enable **Gmail API** and **Google Sheets API**.
3. *OAuth consent screen* → External → add yourself as a **test user**.
4. *Credentials* → Create credentials → **OAuth client ID** → *Desktop app* → download as `credentials.json` into the project folder.
5. Run `huntly auth` and approve access. Scopes: Gmail compose + read-only, Sheets.

> While the app is in "Testing", Google expires refresh tokens after 7 days. Run `huntly auth` again if prompted, or publish the consent screen to *In production* for personal use.

---

## Commands

| Command | What it does |
|---|---|
| `huntly auto [youtube\|onlinejobs\|remote\|jobs\|all]` | Full cycle: sync Gmail → find leads → write messages → draft/send → follow-ups |
| `huntly auto all --dry-run` | Preview everything with no Google access |
| `huntly auto all --send` | Send instead of draft (asks to confirm; use `--yes` for cron) |
| `huntly sync` | Only update statuses from Gmail and create due follow-ups |
| `huntly import-csv FILE --source linkedin` | Import a CSV and process it |
| `huntly queue [--open]` | Application messages ready to submit |
| `huntly leads -s replied` / `huntly stats` | View the pipeline |
| `huntly mark <id> applied\|meeting\|won\|lost` | Update a lead by hand |
| `huntly analytics` | Funnel, reply rate and per-source results |
| `huntly sheet` | Print your CRM link |

Source groups: `remote` = Remotive + RemoteOK + Jobicy + Himalayas. `jobs` = OnlineJobs.ph + remote + CSV inbox. `all` = everything.

### Follow-ups

Counted from the day your first email was **actually sent** (Huntly watches Gmail, so it works in draft mode too once you press send).

| Day | Action |
|---|---|
| 0 | First email |
| 3 | Friendly nudge, in the same thread |
| 7 | Graceful final note, in the same thread |

Follow-ups stop automatically when the lead replies, bounces or opts out. In draft mode they are created as drafts in the same thread.

### Google Sheets CRM

One row per lead with status, score, source, contact, the exact message, Gmail thread id, and timestamps. A **Dashboard** tab shows live counts and reply rate. You can edit the `status` column by hand (dropdown provided).

Statuses: `new → drafted → sent → followup_1_* → followup_2_* → replied → meeting → won`, plus `apply_ready`, `applied`, `lost`, `bounced`, `unsubscribed`, `skipped`.

### Web dashboard

```bash
python -m huntly.dashboard            # this computer only
python -m huntly.dashboard --demo     # sample data, nothing touches Google
python -m huntly.dashboard --lan      # phone on the same WiFi
```

Tabs: **Today** (next actions, pipeline timeline, key figures), **Leads**, **Apply** queue, **Insights** (sources, score mix, daily activity) and **Run**.
For phone access set `HUNTLY_DASHBOARD_PASSWORD` (8+ characters) in `.env`; avoid `--password` on the command line. The dashboard only creates drafts, it never sends email. It uses plain HTTP, so use it on a trusted home network only.

Security notes: it binds to localhost by default, rejects cross-site requests and unexpected Host headers, throttles wrong passwords, sends a strict Content-Security-Policy (only Google Fonts is allowed as an outside host), renders lead text without `innerHTML`, only links `http(s)` URLs, and scrubs API keys from every error message.

### Run it every day

```bash
# cron: weekdays 9:00, drafts only
0 9 * * 1-5  cd /path/to/huntly-ai && .venv/bin/huntly auto all
```

---

## Configuration

Everything lives in `.env` (see [`.env.example`](.env.example)). Key settings:

| Variable | Default | Notes |
|---|---|---|
| `HUNTLY_MODE` | `draft` | `send` to send automatically |
| `HUNTLY_DAILY_LIMIT` | `20` | Hard cap on emails per day |
| `HUNTLY_MIN_SCORE` | `50` | Skip weak leads |
| `HUNTLY_FOLLOWUP_DAYS` | `3,7` | |
| `HUNTLY_SKIP_GEO_RESTRICTED` | `true` | Skips "US only" style postings |
| `HUNTLY_YOUTUBE_MAX_SEARCHES` | `8` | 100 quota units each of 10,000/day free |
| `HUNTLY_AI_PROVIDER` | `auto` | `groq`, `gemini`, `openrouter`, `ollama`, or `none` |

## Guardrails

- **Drafts first.** Send mode requires an explicit flag and confirmation.
- **Public emails only.** Addresses come from text creators or employers published themselves. No guessing, no purchased lists.
- **The AI writes only the body.** Your name, links, opt-out line and address are added by code. Output with placeholders, links, wrong length or sign-offs is rejected and replaced with a template.
- **No overclaiming.** Job messages mention only skills that appear in both the posting *and your own profile*.
- **Opt-out respected.** Replies like "no thanks / unsubscribe" mark the lead `unsubscribed`; bounces are suppressed; duplicates by id, email and company+title are skipped.
- **Sending hygiene:** daily cap, randomised delays, no follow-ups on weekends in send mode.
- **Secrets stay local.** `.env`, `credentials.json` and `token.json` are git-ignored.

## Responsible use

Cold email is regulated (CAN-SPAM, GDPR/PECR, CASL, and local rules). You are the sender and are responsible for complying: send relevant, honest, low-volume outreach, include a real way to opt out (Huntly adds one), and honour it. Start in draft mode, send a handful, and warm up gradually. Respect each source's terms: job-API results link back to the original listing, and Remotive/Himalayas terms forbid re-publishing their jobs elsewhere, which Huntly does not do.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Add a source by subclassing `huntly.sources.base.Source` and registering it in `huntly/sources/__init__.py`.

## License

[MIT](LICENSE)
