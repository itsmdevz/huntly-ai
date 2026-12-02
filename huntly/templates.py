"""Embedded templates written by `huntly init` (kept in sync with .env.example)."""

ENV_TEMPLATE = """# =====================================================================
# Huntly AI - configuration. Copy to .env (or run `huntly init`).
# NEVER commit .env, credentials.json or token.json.
# =====================================================================

# ---- Who you are (used to personalise every email) -------------------
HUNTLY_SENDER_NAME=Your Name
HUNTLY_PORTFOLIO_URL=
HUNTLY_REEL_URL=
# Only claims you can back up. Example: 3 years editing for coaches and podcasters
HUNTLY_EXPERIENCE=
HUNTLY_SPECIALTIES=YouTube long-form, Shorts/Reels/TikTok, podcast clips
HUNTLY_TOOLS=Premiere Pro, After Effects, DaVinci Resolve
HUNTLY_OFFER=a free 30-60 second sample edit of one of your videos
# Optional postal address / business name shown in the email footer
HUNTLY_SENDER_ADDRESS=

# ---- Behaviour -------------------------------------------------------
# draft = create Gmail drafts for you to review (SAFE DEFAULT)
# send  = send automatically (warm up slowly! start with a low daily limit)
HUNTLY_MODE=draft
HUNTLY_DAILY_LIMIT=20
HUNTLY_SEND_DELAY_SECONDS=45
HUNTLY_MIN_SCORE=50
# Follow-ups are measured in days after your first email was sent
HUNTLY_FOLLOWUP_DAYS=3,7
# Skip jobs limited to US/EU/etc. residents
HUNTLY_SKIP_GEO_RESTRICTED=true
# Comma-separated domains you never want to email
HUNTLY_SUPPRESS_DOMAINS=

# ---- Free AI providers (set at least one; "auto" picks the first available) --
HUNTLY_AI_PROVIDER=auto
GROQ_API_KEY=
GROQ_MODEL=llama-3.3-70b-versatile
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
OPENROUTER_API_KEY=
OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct:free
OLLAMA_HOST=http://localhost:11434
OLLAMA_MODEL=llama3.1
HUNTLY_AI_DELAY_SECONDS=2

# ---- Lead sources ----------------------------------------------------
YOUTUBE_API_KEY=
HUNTLY_YOUTUBE_MIN_SUBS=1000
HUNTLY_YOUTUBE_MAX_SUBS=500000
# Each search costs 100 of the 10,000 free daily quota units
HUNTLY_YOUTUBE_MAX_SEARCHES=8
HUNTLY_YOUTUBE_REQUIRE_EMAIL=true
# Leave blank to use the built-in niche list, or comma-separate your own
HUNTLY_YOUTUBE_QUERIES=
HUNTLY_ONLINEJOBS_CATEGORIES=video-editing
HUNTLY_ONLINEJOBS_PAGES=3

# ---- Google (Gmail + Sheets) -----------------------------------------
GOOGLE_CREDENTIALS_FILE=credentials.json
# Filled automatically on first run; or paste an existing spreadsheet ID
HUNTLY_SHEET_ID=
HUNTLY_SHEET_TAB=Leads

# ---- Dashboard (phone access) ----------------------------------------
# Used by `python -m huntly.dashboard --lan`. Pick a long, unique password (8+ chars).
HUNTLY_DASHBOARD_PASSWORD=
"""
