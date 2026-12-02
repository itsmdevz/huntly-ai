"""Configuration loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

DEFAULT_YOUTUBE_QUERIES = [
    "podcast",
    "youtube business coach",
    "real estate agent youtube",
    "fitness coach youtube",
    "online course creator",
    "personal finance youtube",
    "gaming commentary",
    "tech reviewer",
    "faceless youtube channel",
    "motivational speaker",
    "travel vlog",
    "cooking channel",
    "crypto youtube",
    "dropshipping youtube",
    "marketing agency youtube",
    "self improvement youtube",
]

DEFAULT_USER_AGENT = "HuntlyAI/1.0 (personal outreach tool; open-source)"


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        return default


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _list(name: str, default: list[str]) -> list[str]:
    value = os.getenv(name)
    if value is None or not value.strip():
        return list(default)
    return [part.strip() for part in value.split(",") if part.strip()]


def _followup_days() -> tuple[int, int]:
    raw = _list("HUNTLY_FOLLOWUP_DAYS", ["3", "7"])
    days: list[int] = []
    for item in raw:
        try:
            days.append(int(item))
        except ValueError:
            continue
    days = sorted({d for d in days if d > 0})
    if len(days) < 2:
        return (3, 7)
    return (days[0], days[1])


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class Settings:
    # --- who you are -------------------------------------------------------
    sender_name: str
    portfolio_url: str
    reel_url: str
    reel_label: str
    experience: str
    specialties: list[str]
    tools: list[str]
    offer: str
    sender_address: str
    # --- behaviour ---------------------------------------------------------
    mode: str  # "draft" (safe default) or "send"
    daily_limit: int
    followup_days: tuple[int, int]
    min_score: int
    send_delay: int
    skip_geo_restricted: bool
    suppress_domains: list[str]
    # --- AI ----------------------------------------------------------------
    ai_provider: str
    groq_api_key: str
    groq_model: str
    gemini_api_key: str
    gemini_model: str
    openrouter_api_key: str
    openrouter_model: str
    ollama_host: str
    ollama_model: str
    ai_delay: float
    # --- sources -----------------------------------------------------------
    youtube_api_key: str
    youtube_queries: list[str]
    youtube_min_subs: int
    youtube_max_subs: int
    youtube_max_searches: int
    youtube_require_email: bool
    onlinejobs_categories: list[str]
    onlinejobs_pages: int
    # --- google ------------------------------------------------------------
    credentials_file: Path
    token_file: Path
    sheet_id: str
    sheet_tab: str
    # --- misc --------------------------------------------------------------
    home: Path
    user_agent: str

    @property
    def state_file(self) -> Path:
        return self.home / "state.json"

    @property
    def cache_dir(self) -> Path:
        return self.home / "cache"

    @property
    def imports_dir(self) -> Path:
        return Path(os.getenv("HUNTLY_IMPORTS_DIR", "imports"))


def get_settings() -> Settings:
    """Build Settings from the current environment (read fresh on every call)."""
    home = Path(os.getenv("HUNTLY_HOME", ".huntly"))
    state = _read_json(home / "state.json")

    mode = _str("HUNTLY_MODE", "draft").lower()
    if mode not in {"draft", "send"}:
        mode = "draft"

    return Settings(
        sender_name=_str("HUNTLY_SENDER_NAME", "Your Name"),
        portfolio_url=_str("HUNTLY_PORTFOLIO_URL"),
        reel_url=_str("HUNTLY_REEL_URL"),
        reel_label=_str("HUNTLY_REEL_LABEL", "Reel"),
        experience=_str("HUNTLY_EXPERIENCE"),
        specialties=_list("HUNTLY_SPECIALTIES", ["YouTube long-form", "Shorts/Reels/TikTok", "podcast clips"]),
        tools=_list("HUNTLY_TOOLS", ["Premiere Pro", "After Effects", "DaVinci Resolve"]),
        offer=_str("HUNTLY_OFFER", "a free 30-60 second sample edit of one of your videos"),
        sender_address=_str("HUNTLY_SENDER_ADDRESS"),
        mode=mode,
        daily_limit=max(1, _int("HUNTLY_DAILY_LIMIT", 20)),
        followup_days=_followup_days(),
        min_score=_int("HUNTLY_MIN_SCORE", 50),
        send_delay=max(0, _int("HUNTLY_SEND_DELAY_SECONDS", 45)),
        skip_geo_restricted=_bool("HUNTLY_SKIP_GEO_RESTRICTED", True),
        suppress_domains=[d.lower() for d in _list("HUNTLY_SUPPRESS_DOMAINS", [])],
        ai_provider=_str("HUNTLY_AI_PROVIDER", "auto").lower(),
        groq_api_key=_str("GROQ_API_KEY"),
        groq_model=_str("GROQ_MODEL", "llama-3.3-70b-versatile"),
        gemini_api_key=_str("GEMINI_API_KEY"),
        gemini_model=_str("GEMINI_MODEL", "gemini-2.5-flash"),
        openrouter_api_key=_str("OPENROUTER_API_KEY"),
        openrouter_model=_str("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
        ollama_host=_str("OLLAMA_HOST", "http://localhost:11434"),
        ollama_model=_str("OLLAMA_MODEL", "llama3.1"),
        ai_delay=_float("HUNTLY_AI_DELAY_SECONDS", 2.0),
        youtube_api_key=_str("YOUTUBE_API_KEY"),
        youtube_queries=_list("HUNTLY_YOUTUBE_QUERIES", DEFAULT_YOUTUBE_QUERIES),
        youtube_min_subs=_int("HUNTLY_YOUTUBE_MIN_SUBS", 1000),
        youtube_max_subs=_int("HUNTLY_YOUTUBE_MAX_SUBS", 500000),
        youtube_max_searches=max(1, _int("HUNTLY_YOUTUBE_MAX_SEARCHES", 8)),
        youtube_require_email=_bool("HUNTLY_YOUTUBE_REQUIRE_EMAIL", True),
        onlinejobs_categories=_list("HUNTLY_ONLINEJOBS_CATEGORIES", ["video-editing"]),
        onlinejobs_pages=max(1, _int("HUNTLY_ONLINEJOBS_PAGES", 3)),
        credentials_file=Path(_str("GOOGLE_CREDENTIALS_FILE", "credentials.json")),
        token_file=Path(_str("GOOGLE_TOKEN_FILE", str(home / "token.json"))),
        sheet_id=_str("HUNTLY_SHEET_ID") or str(state.get("sheet_id", "")),
        sheet_tab=_str("HUNTLY_SHEET_TAB", "Leads"),
        home=home,
        user_agent=_str("HUNTLY_USER_AGENT", DEFAULT_USER_AGENT),
    )


def load_state(settings: Settings) -> dict[str, Any]:
    return _read_json(settings.state_file)


def save_state(settings: Settings, **updates: Any) -> dict[str, Any]:
    state = load_state(settings)
    state.update(updates)
    settings.home.mkdir(parents=True, exist_ok=True)
    settings.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state
