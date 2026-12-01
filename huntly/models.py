"""Data model: the Lead record that flows through the whole pipeline."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from huntly.utils import iso, now_utc


class Status:
    NEW = "new"
    DRAFTED = "drafted"
    SENT = "sent"
    F1_DRAFTED = "followup_1_drafted"
    F1_SENT = "followup_1_sent"
    F2_DRAFTED = "followup_2_drafted"
    F2_SENT = "followup_2_sent"
    APPLY_READY = "apply_ready"
    APPLIED = "applied"
    REPLIED = "replied"
    MEETING = "meeting"
    WON = "won"
    LOST = "lost"
    BOUNCED = "bounced"
    UNSUBSCRIBED = "unsubscribed"
    DISCARDED = "discarded"
    SKIPPED = "skipped"

    ALL = [
        NEW, DRAFTED, SENT, F1_DRAFTED, F1_SENT, F2_DRAFTED, F2_SENT,
        APPLY_READY, APPLIED, REPLIED, MEETING, WON, LOST,
        BOUNCED, UNSUBSCRIBED, DISCARDED, SKIPPED,
    ]
    # statuses where Gmail threads are still being tracked
    TRACKED = [DRAFTED, SENT, F1_DRAFTED, F1_SENT, F2_DRAFTED, F2_SENT]
    # never contact these again
    SUPPRESSED = [UNSUBSCRIBED, BOUNCED]


HEADERS = [
    "id", "status", "score", "source", "kind", "name", "contact_name", "email",
    "title", "url", "location", "budget", "posted_at", "summary", "subject",
    "message", "context", "thread_id", "draft_id", "first_sent_at",
    "last_sent_at", "created_at", "notes",
]

CONTEXT_LIMIT = 2000


def make_id(kind: str, url: str, name: str = "", title: str = "") -> str:
    basis = (url or f"{name}|{title}").strip().lower()
    return hashlib.sha1(f"{kind}|{basis}".encode("utf-8")).hexdigest()[:12]


def _dump_context(ctx: dict[str, Any]) -> str:
    ctx = dict(ctx)
    while ctx:
        try:
            text = json.dumps(ctx, ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            return ""
        if len(text) <= CONTEXT_LIMIT:
            return text
        biggest = max(ctx, key=lambda k: len(json.dumps(ctx[k], default=str)))
        ctx.pop(biggest)
    return ""


@dataclass
class Lead:
    source: str
    kind: str  # "job" or "channel"
    name: str
    title: str = ""
    email: str = ""
    url: str = ""
    contact_name: str = ""
    location: str = ""
    budget: str = ""
    posted_at: str = ""
    summary: str = ""
    description: str = ""  # full text, used for scoring/composing, not persisted
    context: dict[str, Any] = field(default_factory=dict)
    id: str = ""
    status: str = Status.NEW
    score: int = 0
    subject: str = ""
    message: str = ""
    thread_id: str = ""
    draft_id: str = ""
    first_sent_at: str = ""
    last_sent_at: str = ""
    created_at: str = ""
    notes: str = ""
    row: int = 0  # 1-based sheet row, not persisted

    def __post_init__(self) -> None:
        self.email = (self.email or "").strip().lower()
        if not self.id:
            self.id = make_id(self.kind, self.url, self.name, self.title)
        if not self.created_at:
            self.created_at = iso(now_utc())

    # ------------------------------------------------------------------ io
    def to_row(self) -> list[str]:
        values: list[str] = []
        for header in HEADERS:
            if header == "context":
                values.append(_dump_context(self.context))
            else:
                values.append(str(getattr(self, header, "") if getattr(self, header, "") is not None else ""))
        return values

    @classmethod
    def from_row(cls, headers: list[str], row: list[str], row_number: int = 0) -> "Lead":
        data = {h: (row[i] if i < len(row) else "") for i, h in enumerate(headers)}
        try:
            context = json.loads(data.get("context") or "{}")
            if not isinstance(context, dict):
                context = {}
        except ValueError:
            context = {}
        try:
            score = int(float(data.get("score") or 0))
        except ValueError:
            score = 0
        return cls(
            source=data.get("source", ""),
            kind=data.get("kind") or "job",
            name=data.get("name", ""),
            title=data.get("title", ""),
            email=data.get("email", ""),
            url=data.get("url", ""),
            contact_name=data.get("contact_name", ""),
            location=data.get("location", ""),
            budget=data.get("budget", ""),
            posted_at=data.get("posted_at", ""),
            summary=data.get("summary", ""),
            context=context,
            id=data.get("id", ""),
            status=data.get("status") or Status.NEW,
            score=score,
            subject=data.get("subject", ""),
            message=data.get("message", ""),
            thread_id=data.get("thread_id", ""),
            draft_id=data.get("draft_id", ""),
            first_sent_at=data.get("first_sent_at", ""),
            last_sent_at=data.get("last_sent_at", ""),
            created_at=data.get("created_at", ""),
            notes=data.get("notes", ""),
            row=row_number,
        )

    # ------------------------------------------------------------- helpers
    @property
    def text(self) -> str:
        """All descriptive text we have, for classification and prompts."""
        return " ".join(p for p in (self.title, self.summary, self.description) if p)

    @property
    def domain(self) -> str:
        return self.email.rsplit("@", 1)[-1] if "@" in self.email else ""
