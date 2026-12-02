"""Deterministic sample data for `python -m huntly.dashboard --demo` and for tests/screenshots."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

from huntly.models import Lead, Status
from huntly.utils import iso, now_utc

_CHANNELS = [
    ("Mara Fitness", "Fitness YouTuber, 120K subs", "hello@marafit.example"),
    ("The Podcast Pro", "Business podcast network, 85K subs", "biz@podcastpro.example"),
    ("Kuya Kris Vlogs", "Travel vlogger, 210K subs", ""),
    ("Finance With Jo", "Personal finance, 64K subs", "collab@financejo.example"),
    ("Chef Dani", "Cooking channel, 48K subs", "dani@chefdani.example"),
    ("Tech Tala", "Tech reviews, 150K subs", "partners@techtala.example"),
    ("Coach Miguel", "Business coach, 22K subs", "team@coachmiguel.example"),
    ("Gaming Gab", "Gaming commentary, 310K subs", "bookings@gaminggab.example"),
    ("Faceless Lab", "Faceless channel network, 40K subs", "hi@facelesslab.example"),
    ("Estate Ate Liza", "Real estate agent, 18K subs", "liza@estateate.example"),
    ("Crypto Carlo", "Crypto explainers, 95K subs", "contact@cryptocarlo.example"),
    ("Mindset Mika", "Self improvement, 72K subs", "mika@mindsetmika.example"),
]
_JOBS = [
    ("Acme Media", "Short-form video editor", "onlinejobs", "$800/mo"),
    ("Remote Co", "Video Editor", "himalayas", "$25/hr"),
    ("Northwind Studio", "YouTube Video Editor", "remotive", "$1,200/mo"),
    ("Brightside Agency", "Reels & TikTok editor", "onlinejobs", "$600/mo"),
    ("Orbit Podcasts", "Podcast clip editor", "jobicy", "$20/hr"),
    ("Lumen Learning", "Course video editor", "remoteok", "$1,500/mo"),
    ("Paper Planes", "Motion graphics editor", "himalayas", "$30/hr"),
    ("GrowthLoop", "Short-form content editor", "onlinejobs", "$700/mo"),
    ("Cobalt Creators", "Video editor (long-form)", "linkedin", "$900/mo"),
    ("Nimbus Ads", "UGC video editor", "indeed", "$18/hr"),
    ("Halo Health", "Video editor", "jobstreet", "$1,000/mo"),
    ("Sprout Kids", "Animation & video editor", "remotive", "$22/hr"),
]
_EMAIL_FLOW = [Status.DRAFTED] * 5 + [Status.SENT] * 7 + [Status.F1_SENT] * 3 + [Status.F2_DRAFTED] * 1 + \
    [Status.REPLIED] * 3 + [Status.MEETING] * 1 + [Status.WON] * 1 + [Status.BOUNCED, Status.UNSUBSCRIBED, Status.LOST]
_JOB_FLOW = [Status.APPLY_READY] * 6 + [Status.APPLIED] * 5 + [Status.REPLIED] * 1 + [Status.SKIPPED] * 2 + [Status.LOST]

_BODY = (
    "Hi {first},\n\nI watched your latest upload and loved the pacing. I edit long-form YouTube videos and Shorts, "
    "and I could take some of the editing off your plate so you can spend more time creating.\n\n"
    "Could I send a free 30-60 second sample edit of one of your videos?\n\nAlex Rivera\n"
    "Other Video I Edited: https://alexedits.example/portfolio"
)
_JOB_BODY = (
    "Hello! I'm a video editor who specializes in short-form and long-form content. I work in Premiere Pro "
    "and After Effects, and I can start with a free sample edit if that helps.\n\nPortfolio: https://alexedits.example/portfolio"
)


def demo_leads(now: datetime | None = None, seed: int = 7) -> list[Lead]:
    """~48 leads spread over the last 30 days, covering every dashboard state."""
    now = now or now_utc()
    rng = random.Random(seed)
    leads: list[Lead] = []

    def stamp(days_ago: float) -> str:
        return iso(now - timedelta(days=days_ago, hours=rng.randint(0, 8)))

    for i in range(24):
        name, title, email = _CHANNELS[i % len(_CHANNELS)]
        if i >= len(_CHANNELS):
            name = f"{name} {i // len(_CHANNELS) + 1}"
            email = email.replace("@", f"{i}@") if email else ""
        status = _EMAIL_FLOW[i % len(_EMAIL_FLOW)] if email else Status.APPLY_READY
        created = rng.uniform(0.2, 29)
        lead = Lead(
            source="youtube", kind="channel", name=name, title=title, email=email,
            url=f"https://www.youtube.com/@demo{i}", score=min(99, rng.randint(52, 97)), status=status,
            subject="Quick idea for your next video", message=_BODY.format(first=name.split()[0]),
            created_at=stamp(created),
        )
        if status in (Status.SENT, Status.F1_SENT, Status.F2_DRAFTED, Status.REPLIED, Status.MEETING, Status.WON):
            first = max(0.1, created - rng.uniform(0.2, 2))
            lead.thread_id = f"t{i}"
            lead.first_sent_at = stamp(first)
            lead.last_sent_at = stamp(max(0.05, first - rng.uniform(0, 3)))
        leads.append(lead)

    for i in range(24):
        company, title, source, budget = _JOBS[i % len(_JOBS)]
        if i >= len(_JOBS):
            company = f"{company} {i // len(_JOBS) + 1}"
        created = rng.uniform(0.2, 29)
        leads.append(Lead(
            source=source, kind="job", name=company, title=title, url=f"https://example.com/jobs/{i}",
            score=rng.randint(50, 96), status=_JOB_FLOW[i % len(_JOB_FLOW)], budget=budget,
            location="Remote (worldwide)", subject=f"Video editor for {company}", message=_JOB_BODY,
            created_at=stamp(created),
        ))
    return leads
