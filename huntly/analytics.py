"""Pipeline analytics: funnel, reply rate, per-source performance, score mix, activity and next actions.

Pure functions over a list of ``Lead`` (no network, no Google), so they are cheap to test and are
shared by the dashboard (``/api/analytics``) and the CLI (``huntly analytics``).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from huntly.models import Lead, Status
from huntly.utils import days_since, now_utc, parse_date

# Outreach actually reached the other side (an email was sent, or you applied).
CONTACTED = {Status.SENT, Status.F1_SENT, Status.F2_SENT, Status.APPLIED, Status.REPLIED, Status.MEETING, Status.WON}
# Emails that went out and are still waiting for an answer.
AWAITING = {Status.SENT, Status.F1_SENT, Status.F2_SENT, Status.F1_DRAFTED, Status.F2_DRAFTED}
REPLIED = {Status.REPLIED, Status.MEETING, Status.WON}
MEETING = {Status.MEETING, Status.WON}
EXCLUDED = {Status.DISCARDED, Status.SKIPPED}  # never counted as part of the pipeline
STALE_AFTER_DAYS = 10

SCORE_BUCKETS = [(0, 49, "0-49"), (50, 59, "50-59"), (60, 69, "60-69"), (70, 79, "70-79"), (80, 89, "80-89"), (90, 100, "90-100")]


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def pipeline_leads(leads: list[Lead]) -> list[Lead]:
    return [lead for lead in leads if lead.status not in EXCLUDED]


def funnel(leads: list[Lead]) -> list[dict[str, Any]]:
    """Cumulative funnel: every lead that reached a later stage also counts in the earlier ones."""
    pool = pipeline_leads(leads)
    prepared_statuses = set(Status.ALL) - EXCLUDED - {Status.NEW}
    stages = [
        ("Found", len(pool)),
        ("Prepared", sum(1 for l in pool if l.status in prepared_statuses)),
        ("Contacted", sum(1 for l in pool if l.status in CONTACTED)),
        ("Replied", sum(1 for l in pool if l.status in REPLIED)),
        ("Meeting", sum(1 for l in pool if l.status in MEETING)),
        ("Won", sum(1 for l in pool if l.status == Status.WON)),
    ]
    top = stages[0][1]
    previous = top
    out = []
    for name, value in stages:
        out.append({"stage": name, "count": value, "of_total": _rate(value, top),
                    "of_previous": _rate(value, previous) if previous else 0.0})
        previous = value
    return out


def by_source(leads: list[Lead]) -> list[dict[str, Any]]:
    groups: dict[str, list[Lead]] = {}
    for lead in pipeline_leads(leads):
        groups.setdefault(lead.source or "unknown", []).append(lead)
    rows = []
    for source, items in groups.items():
        contacted = sum(1 for l in items if l.status in CONTACTED)
        replied = sum(1 for l in items if l.status in REPLIED)
        rows.append({
            "source": source,
            "leads": len(items),
            "contacted": contacted,
            "replied": replied,
            "won": sum(1 for l in items if l.status == Status.WON),
            "reply_rate": _rate(replied, contacted),
            "avg_score": round(sum(l.score for l in items) / len(items), 1),
        })
    rows.sort(key=lambda r: (r["replied"], r["leads"]), reverse=True)
    return rows


def score_distribution(leads: list[Lead]) -> list[dict[str, Any]]:
    pool = pipeline_leads(leads)
    out = []
    for low, high, label in SCORE_BUCKETS:
        bucket = [l for l in pool if low <= max(0, min(l.score, 100)) <= high]
        contacted = sum(1 for l in bucket if l.status in CONTACTED)
        replied = sum(1 for l in bucket if l.status in REPLIED)
        out.append({"bucket": label, "leads": len(bucket), "contacted": contacted, "replied": replied})
    return out


def activity(leads: list[Lead], days: int = 30, now: datetime | None = None) -> list[dict[str, Any]]:
    """Leads found per day for the last ``days`` days (oldest first), zero-filled."""
    now = now or now_utc()
    today = now.date()
    counts: dict[str, int] = {}
    for lead in leads:
        created = parse_date(lead.created_at)
        if created is not None:
            key = created.date().isoformat()
            counts[key] = counts.get(key, 0) + 1
    out = []
    for offset in range(days - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        out.append({"date": day, "leads": counts.get(day, 0)})
    return out


def next_actions(leads: list[Lead], now: datetime | None = None, limit: int = 5) -> dict[str, Any]:
    """What deserves attention right now, most valuable first."""
    now = now or now_utc()
    pool = pipeline_leads(leads)
    replies = sorted((l for l in pool if l.status == Status.REPLIED), key=lambda l: l.score, reverse=True)
    drafts = sorted((l for l in pool if l.status in (Status.DRAFTED, Status.F1_DRAFTED, Status.F2_DRAFTED)),
                    key=lambda l: l.score, reverse=True)
    to_apply = sorted((l for l in pool if l.status == Status.APPLY_READY), key=lambda l: l.score, reverse=True)
    stale = []
    for lead in pool:
        if lead.status in (Status.SENT, Status.F1_SENT, Status.F2_SENT):
            age = days_since(lead.last_sent_at or lead.first_sent_at, now)
            if age is not None and age >= STALE_AFTER_DAYS:
                stale.append(lead)
    return {
        "replies": {"count": len(replies), "ids": [l.id for l in replies[:limit]]},
        "drafts": {"count": len(drafts), "ids": [l.id for l in drafts[:limit]]},
        "apply": {"count": len(to_apply), "ids": [l.id for l in to_apply[:limit]]},
        "stale": {"count": len(stale), "ids": [l.id for l in sorted(stale, key=lambda l: l.score, reverse=True)[:limit]]},
    }


def summarize(leads: list[Lead], now: datetime | None = None, daily_limit: int = 0) -> dict[str, Any]:
    """Everything the dashboard's Insights tab needs, in one JSON-friendly dict."""
    now = now or now_utc()
    pool = pipeline_leads(leads)
    contacted = sum(1 for l in pool if l.status in CONTACTED)
    replied = sum(1 for l in pool if l.status in REPLIED)
    meetings = sum(1 for l in pool if l.status in MEETING)
    won = sum(1 for l in pool if l.status == Status.WON)
    emailed = sum(1 for l in pool if l.status in CONTACTED and l.status != Status.APPLIED)
    today = now.date().isoformat()
    week_ago = now - timedelta(days=7)
    found_this_week = sum(1 for l in leads if (d := parse_date(l.created_at)) is not None and d >= week_ago)
    sent_today = sum(1 for l in leads if (l.last_sent_at or "").startswith(today))
    scores = [l.score for l in pool]
    return {
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "totals": {
            "leads": len(pool),
            "excluded": len(leads) - len(pool),
            "contacted": contacted,
            "emailed": emailed,
            "replied": replied,
            "meetings": meetings,
            "won": won,
            "reply_rate": _rate(replied, contacted),
            "win_rate": _rate(won, contacted),
            "avg_score": round(sum(scores) / len(scores), 1) if scores else 0.0,
            "found_this_week": found_this_week,
            "sent_today": sent_today,
            "daily_limit": daily_limit,
        },
        "funnel": funnel(leads),
        "by_source": by_source(leads),
        "score_distribution": score_distribution(leads),
        "activity": activity(leads, 30, now),
        "next_actions": next_actions(leads, now),
    }
