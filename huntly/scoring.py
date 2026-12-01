"""Lead scoring (0-100). Higher = better fit and more likely to convert."""

from __future__ import annotations

import re
from datetime import datetime

from huntly.config import Settings
from huntly.models import Lead
from huntly.utils import days_since, is_video_job

_OPEN_GEO = re.compile(
    r"(worldwide|anywhere|global|apac|asia|philippines|international|any location|all countries|southeast)",
    re.IGNORECASE,
)
_RESTRICTED_GEO = re.compile(
    r"\b(us|usa|u\.s\.a?\.?|united states|canada|uk|united kingdom|europe|eu|emea|latam|"
    r"australia|new zealand|germany|france|spain|ireland|netherlands)\b",
    re.IGNORECASE,
)


def is_geo_restricted(location: str) -> bool:
    """True when a posting limits applicants to regions a Philippine-based freelancer usually can't use."""
    location = (location or "").strip()
    if not location or _OPEN_GEO.search(location):
        return False
    return bool(_RESTRICTED_GEO.search(location))


def score_lead(lead: Lead, settings: Settings, now: datetime | None = None) -> int:
    if lead.kind == "channel":
        score = _score_channel(lead)
    else:
        score = _score_job(lead, settings, now)
    return max(0, min(100, int(score)))


def _score_job(lead: Lead, settings: Settings, now: datetime | None) -> int:
    score = 35
    if lead.source.startswith("onlinejobs") or is_video_job(lead.title, lead.text):
        score += 25
    age = days_since(lead.posted_at, now)
    if age is not None:
        if age <= 2:
            score += 15
        elif age <= 7:
            score += 10
        elif age <= 14:
            score += 5
        elif age > 30:
            score -= 10
    if lead.email:
        score += 10
    if lead.budget:
        score += 5
    if is_geo_restricted(lead.location):
        score -= 40 if settings.skip_geo_restricted else 15
    return score


def _score_channel(lead: Lead) -> int:
    score = 30
    ctx = lead.context
    subs = int(ctx.get("subs") or 0)
    if 5_000 <= subs <= 250_000:
        score += 25
    elif 1_000 <= subs < 5_000 or 250_000 < subs <= 1_000_000:
        score += 12
    if lead.email:
        score += 15
    recent = ctx.get("recent_30d")
    if recent is not None:
        recent = int(recent)
        if recent >= 4:
            score += 15
        elif recent >= 1:
            score += 8
        else:
            score -= 15
    videos = int(ctx.get("videos") or 0)
    if 20 <= videos <= 2000:
        score += 5
    if re.search(r"(business|inquir|collab|partnership|sponsor)", lead.summary or "", re.IGNORECASE):
        score += 5
    return score
