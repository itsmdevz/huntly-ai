"""Shared helpers: HTTP, dates, text cleanup, email extraction, job classification."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib import robotparser
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from huntly.errors import HttpStatusError

# --------------------------------------------------------------------- time


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_date(value: Any) -> datetime | None:
    """Parse ISO strings, 'YYYY-MM-DD HH:MM:SS', RFC 2822 and epoch (s or ms)."""
    if value is None or value == "" or value == 0:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)) or (
        isinstance(value, str) and re.fullmatch(r"\d{9,13}(\.\d+)?", value.strip())
    ):
        number = float(value)
        if number > 1e11:  # milliseconds
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = re.sub(r"Z$", "+00:00", str(value).strip())
    for candidate in (text, text.replace(" ", "T", 1)):
        try:
            parsed = datetime.fromisoformat(candidate)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        parsed = parsedate_to_datetime(text)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError, IndexError):
        return None


def days_since(value: Any, now: datetime | None = None) -> float | None:
    parsed = parse_date(value)
    if parsed is None:
        return None
    return ((now or now_utc()) - parsed).total_seconds() / 86400.0


# ------------------------------------------------------------------ secrets

_SECRET_PATTERNS = [
    re.compile(r"(?i)\b((?:api[_-]?)?key|token|access_token|client_secret|password)=([^&\s'\"]+)"),
    re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),   # Google API keys
    re.compile(r"\bgsk_[0-9A-Za-z]{20,}"),       # Groq
    re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}"),     # OpenRouter / OpenAI style
]


def redact(text: object) -> str:
    """Strip API keys / tokens out of an error message before it is shown, logged or saved to the CRM.

    `requests` exceptions embed the full URL (including ``?key=...``), and those messages end up in
    the dashboard, the terminal and Google Sheets notes, so every user-visible error goes through here.
    """
    out = str(text)
    out = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}=***", out)
    out = _SECRET_PATTERNS[1].sub(lambda m: f"{m.group(1)} ***", out)
    for pattern in _SECRET_PATTERNS[2:]:
        out = pattern.sub("***", out)
    return out


# --------------------------------------------------------------------- text


def truncate(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def first_name(full_name: str) -> str:
    part = (full_name or "").strip().split(" ")[0]
    return part.capitalize() if part and part.isalpha() else ""


# ------------------------------------------------------------------- emails

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_OBFUSCATED_RE = re.compile(
    r"([A-Za-z0-9._%+\-]+)\s*[\[\(\{]\s*at\s*[\]\)\}]\s*([A-Za-z0-9\-]+)\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*([A-Za-z]{2,})",
    re.IGNORECASE,
)
_BAD_LOCALS = {
    "noreply", "no-reply", "donotreply", "do-not-reply", "example", "yourname",
    "name", "email", "mailer-daemon", "postmaster", "abuse", "dmca", "privacy",
    "legal", "user", "test",
}
_BAD_DOMAINS = {
    "example.com", "domain.com", "email.com", "yourdomain.com", "sentry.io",
    "wixpress.com", "sentry-next.wixpress.com", "test.com",
}
_BAD_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")
_PREFERRED_LOCALS = (
    "business", "biz", "collab", "collabs", "partnership", "partnerships",
    "sponsor", "sponsorship", "inquiries", "inquiry", "contact", "hello",
    "hi", "hey", "info", "booking", "work", "mgmt", "management", "team",
)


def extract_emails(text: str) -> list[str]:
    """Return unique, plausible *publicly written* email addresses found in text."""
    if not text:
        return []
    text = _OBFUSCATED_RE.sub(lambda m: f"{m.group(1)}@{m.group(2)}.{m.group(3)}", text)
    found: list[str] = []
    for match in EMAIL_RE.findall(text):
        email = match.strip(".,;:").lower()
        local, _, domain = email.partition("@")
        if not local or not domain:
            continue
        if local in _BAD_LOCALS or domain in _BAD_DOMAINS or email.endswith(_BAD_SUFFIXES):
            continue
        if email not in found:
            found.append(email)
    return found


def pick_best_email(emails: list[str]) -> str:
    if not emails:
        return ""

    def rank(email: str) -> int:
        local = email.split("@", 1)[0]
        for index, preferred in enumerate(_PREFERRED_LOCALS):
            if local == preferred or local.startswith(preferred):
                return index
        return 5  # personal-looking addresses rank between business and generic

    return sorted(emails, key=rank)[0]


# ------------------------------------------------------------ job relevance

_STRONG_TITLE = re.compile(
    r"(video\s*edit\w*|youtube\s*edit\w*|reels?\s*edit\w*|tiktok\s*edit\w*|"
    r"short[\s\-]?form\s*(video\s*)?edit\w*|post[\s\-]?production|motion\s*(graphics?|design\w*)|"
    r"video\s*producer|videographer|podcast\s*edit\w*|vfx|colou?rist|clipper|"
    r"video\s*content\s*(creator|editor)|ugc\s*video|animator)",
    re.IGNORECASE,
)
_VIDEO_WORDS = re.compile(r"\b(video|youtube|reels?|tiktok|shorts|podcast|footage|film|premiere|davinci)\b", re.I)
_EXCLUDE = re.compile(
    r"\b(copy\s*editor|copyeditor|text\s*editor|managing\s*editor|editor[\s\-]in[\s\-]chief|"
    r"news\s*editor|photo\s*editor|code\s*editor|technical\s*editor|book\s*editor|proofread\w*|manuscript)\b",
    re.IGNORECASE,
)


def is_video_job(title: str, text: str = "") -> bool:
    """True when a job posting is about video editing / post-production work."""
    title = title or ""
    title_l = title.lower()
    if _EXCLUDE.search(title) and "video" not in title_l:
        return False
    if _STRONG_TITLE.search(title):
        return True
    if re.search(r"\beditor\b", title_l) and _VIDEO_WORDS.search((text or "")[:600]):
        return True
    return False


# --------------------------------------------------------------------- http

_SESSION: requests.Session | None = None


def http_session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        session = requests.Session()
        retry = Retry(
            total=3,
            backoff_factor=1.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset(["GET", "POST"]),
            respect_retry_after_header=True,
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _SESSION = session
    return _SESSION


def _headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    from huntly.config import get_settings

    headers = {"User-Agent": get_settings().user_agent, "Accept": "application/json, text/html;q=0.9"}
    headers.update(extra or {})
    return headers


def get_json(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
             timeout: int = 25) -> Any:
    response = http_session().get(url, params=params, headers=_headers(headers), timeout=timeout)
    if response.status_code >= 400:
        raise HttpStatusError(response.status_code, url, response.text)
    return response.json()


def get_text(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None,
             timeout: int = 25) -> str:
    response = http_session().get(url, params=params, headers=_headers(headers), timeout=timeout)
    if response.status_code >= 400:
        raise HttpStatusError(response.status_code, url, response.text)
    return response.text


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None,
              params: dict[str, Any] | None = None, timeout: int = 90) -> Any:
    response = http_session().post(url, json=payload, params=params, headers=_headers(headers), timeout=timeout)
    if response.status_code >= 400:
        raise HttpStatusError(response.status_code, url, response.text)
    return response.json()


def robots_allows(url: str) -> bool:
    """Best-effort robots.txt check. Unreachable/ambiguous robots.txt means 'allowed'."""
    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        response = http_session().get(robots_url, headers=_headers(), timeout=15)
    except requests.RequestException:
        return True
    if response.status_code != 200:
        return True
    parser = robotparser.RobotFileParser()
    parser.parse(response.text.splitlines())
    from huntly.config import get_settings

    return parser.can_fetch(get_settings().user_agent, url) and parser.can_fetch("*", url)


def cached_json(cache_dir: Path, key: str, fetch: Callable[[], Any], ttl_seconds: int) -> Any:
    """Cache a JSON-serialisable fetch on disk; protects free API rate limits."""
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)
    path = cache_dir / f"{safe}.json"
    try:
        if path.exists() and (time.time() - path.stat().st_mtime) < ttl_seconds:
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    data = fetch()
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, TypeError):
        pass
    return data
