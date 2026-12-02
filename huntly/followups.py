"""Thread sync (what happened in Gmail?) and the Day-3 / Day-7 follow-up sequence."""

from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime

from huntly.ai import AIClient
from huntly.composer import compose_followup
from huntly.config import Settings
from huntly.gmail import GmailClient, ThreadSummary
from huntly.models import Lead, Status
from huntly.sheets import CRM
from huntly.utils import days_since, iso, now_utc, redact

_OPT_OUT = re.compile(
    r"\b(unsubscribe|remove me|stop (emailing|contacting|sending)|no thanks|no,? thank you|not interested|"
    r"do not contact|don'?t contact|leave me alone)\b",
    re.IGNORECASE,
)
_AUTO_REPLY = re.compile(r"(out of (the )?office|automatic reply|auto[\s\-]?reply|autoreply|on vacation|away from)", re.IGNORECASE)


def classify_reply(snippet: str) -> str:
    """'ignore' (auto-reply), 'optout', or 'reply'."""
    if _AUTO_REPLY.search(snippet or ""):
        return "ignore"
    if _OPT_OUT.search(snippet or ""):
        return "optout"
    return "reply"


def status_from_thread(summary: ThreadSummary) -> str | None:
    """Derive the pipeline status from what Gmail says. None = leave the lead unchanged."""
    if summary.bounced:
        return Status.BOUNCED
    outcomes = [classify_reply(s) for s in summary.replies]
    if "optout" in outcomes:
        return Status.UNSUBSCRIBED
    if "reply" in outcomes:
        return Status.REPLIED
    sent = len(summary.sent_at)
    if sent == 0:
        return Status.DRAFTED if summary.has_draft else Status.DISCARDED
    if sent == 1:
        return Status.F1_DRAFTED if summary.has_draft else Status.SENT
    if sent == 2:
        return Status.F2_DRAFTED if summary.has_draft else Status.F1_SENT
    return Status.F2_SENT


def due_stage(lead: Lead, days: tuple[int, int], now: datetime | None = None) -> int | None:
    """Which follow-up (1 or 2) is due for this lead right now, if any."""
    if not lead.email or not lead.thread_id:
        return None
    age = days_since(lead.first_sent_at, now)
    if age is None:
        return None
    if lead.status == Status.SENT and age >= days[0]:
        return 1
    if lead.status == Status.F1_SENT and age >= days[1]:
        return 2
    return None


@dataclass
class FollowupReport:
    synced: int = 0
    replies: int = 0
    drafted: int = 0
    sent: int = 0
    errors: list[str] = field(default_factory=list)


def sync_threads(crm: CRM, gmail: GmailClient, leads: list[Lead]) -> FollowupReport:
    """Update lead statuses from Gmail: sent drafts, replies, opt-outs, bounces."""
    report = FollowupReport()
    changed: list[Lead] = []
    for lead in leads:
        if lead.status not in Status.TRACKED or not lead.thread_id:
            continue
        try:
            summary = gmail.thread_summary(lead.thread_id)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"sync {lead.name}: {redact(exc)}")
            continue
        if not summary.exists:
            new_status: str | None = Status.DISCARDED if lead.status in (Status.DRAFTED,) else None
            if new_status is None:
                continue
        else:
            new_status = status_from_thread(summary)
            if summary.sent_at:
                first, last = iso(summary.sent_at[0]), iso(summary.sent_at[-1])
                if (lead.first_sent_at, lead.last_sent_at) != (first, last):
                    lead.first_sent_at, lead.last_sent_at = first, last
                    if new_status is None or new_status == lead.status:
                        changed.append(lead)
        if new_status and new_status != lead.status:
            lead.status = new_status
            if new_status in (Status.SENT, Status.F1_SENT, Status.F2_SENT, Status.REPLIED, Status.UNSUBSCRIBED,
                              Status.BOUNCED, Status.DISCARDED):
                lead.draft_id = ""
            report.synced += 1
            report.replies += new_status == Status.REPLIED
            changed.append(lead)
    unique = list({lead.id: lead for lead in changed}.values())
    if unique:
        crm.update(unique)
    return report


def run_followups(crm: CRM, gmail: GmailClient | None, ai: AIClient | None, settings: Settings,
                  leads: list[Lead], dry_run: bool = False, sent_today: int = 0) -> FollowupReport:
    """Create (draft mode) or send (send mode) every follow-up that is due."""
    report = FollowupReport()
    now = now_utc()
    if settings.mode == "send" and now.weekday() >= 5 and not dry_run:
        return report  # don't send cold follow-ups on weekends
    changed: list[Lead] = []
    budget = settings.daily_limit - sent_today if settings.mode == "send" else settings.daily_limit
    for lead in leads:
        stage = due_stage(lead, settings.followup_days, now)
        if stage is None:
            continue
        if budget <= 0:
            break
        body = compose_followup(lead, stage, settings, ai)
        subject = lead.subject if lead.subject.lower().startswith("re:") else f"Re: {lead.subject or 'my earlier note'}"
        if dry_run or gmail is None:
            lead.notes = f"[dry-run] follow-up {stage} would be created"
            report.drafted += 1
            budget -= 1
            continue
        try:
            if settings.mode == "send":
                gmail.send(lead.email, subject, body, thread_id=lead.thread_id)
                lead.status = Status.F1_SENT if stage == 1 else Status.F2_SENT
                lead.last_sent_at = iso(now)
                report.sent += 1
                if settings.send_delay:
                    time.sleep(settings.send_delay * random.uniform(0.6, 1.4))
            else:
                result = gmail.create_draft(lead.email, subject, body, thread_id=lead.thread_id)
                lead.status = Status.F1_DRAFTED if stage == 1 else Status.F2_DRAFTED
                lead.draft_id = result.draft_id
                report.drafted += 1
            lead.notes = f"follow-up {stage} {'sent' if settings.mode == 'send' else 'drafted'} {iso(now)[:10]}"
            budget -= 1
            changed.append(lead)
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"follow-up {lead.name}: {redact(exc)}")
    if changed:
        crm.update(changed)
    return report
