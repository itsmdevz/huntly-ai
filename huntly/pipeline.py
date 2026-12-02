"""The automatic pipeline: sync -> find leads -> personalise -> draft/send -> follow up."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from huntly import composer, followups
from huntly.ai import AIClient
from huntly.config import Settings
from huntly.errors import ConfigError
from huntly.gmail import GmailClient
from huntly.models import Lead, Status
from huntly.scoring import score_lead
from huntly.sheets import CRM
from huntly.sources import build_sources
from huntly.sources.base import Source
from huntly.utils import iso, now_utc, redact


@dataclass
class RunReport:
    source_counts: dict[str, int] = field(default_factory=dict)
    fetched: int = 0
    duplicates: int = 0
    suppressed: int = 0
    low_score: int = 0
    drafted: int = 0
    sent: int = 0
    apply_ready: int = 0
    queued: int = 0
    synced: int = 0
    replies: int = 0
    followups_drafted: int = 0
    followups_sent: int = 0
    errors: list[str] = field(default_factory=list)
    leads: list[Lead] = field(default_factory=list)  # leads handled in this run


# ------------------------------------------------------------------ helpers


def _job_key(lead: Lead) -> tuple[str, str] | None:
    if lead.kind != "job" or not lead.title:
        return None
    return (lead.name.strip().lower(), lead.title.strip().lower())


def select_new_leads(candidates: list[Lead], existing: list[Lead], settings: Settings, report: RunReport) -> list[Lead]:
    """Drop duplicates / suppressed contacts / low scores. Returns leads sorted best-first."""
    seen_ids = {lead.id for lead in existing}
    seen_emails = {lead.email for lead in existing if lead.email}
    seen_jobs = {key for lead in existing if (key := _job_key(lead))}
    blocked_emails = {lead.email for lead in existing if lead.email and lead.status in Status.SUPPRESSED}
    blocked_domains = set(settings.suppress_domains)

    accepted: list[Lead] = []
    for lead in candidates:
        key = _job_key(lead)
        if lead.id in seen_ids or (lead.email and lead.email in seen_emails) or (key and key in seen_jobs):
            report.duplicates += 1
            continue
        if lead.email and (lead.email in blocked_emails or lead.domain in blocked_domains):
            report.suppressed += 1
            continue
        lead.score = score_lead(lead, settings)
        if lead.score < settings.min_score:
            report.low_score += 1
            continue
        seen_ids.add(lead.id)
        if lead.email:
            seen_emails.add(lead.email)
        if key:
            seen_jobs.add(key)
        accepted.append(lead)
    accepted.sort(key=lambda lead: lead.score, reverse=True)
    return accepted


def sent_today(leads: list[Lead]) -> int:
    today = iso(now_utc())[:10]
    return sum(1 for lead in leads if lead.last_sent_at.startswith(today))


def collect(sources: list[Source], limit: int, report: RunReport) -> list[Lead]:
    found: list[Lead] = []
    for source in sources:
        try:
            leads = source.fetch(limit=max(limit * 3, 50))
        except Exception as exc:  # noqa: BLE001 - one broken source must never stop the run
            report.errors.append(f"{source.name}: {redact(exc)}")
            continue
        report.source_counts[source.name] = len(leads)
        found.extend(leads)
    report.fetched = len(found)
    return found


# -------------------------------------------------------------- the pipeline


def run_auto(
    settings: Settings,
    source_group: str,
    crm: CRM,
    gmail: GmailClient | None,
    ai: AIClient | None,
    *,
    limit: int = 25,
    dry_run: bool = False,
    do_followups: bool = True,
    sources: list[Source] | None = None,
) -> RunReport:
    """Run one full automatic cycle. Safe to run repeatedly (everything is de-duplicated)."""
    if not dry_run and gmail is None:
        raise ConfigError("Gmail is required unless --dry-run is used.")
    report = RunReport()
    existing = crm.load()

    # 1. what happened in Gmail since last time? (sent drafts, replies, bounces, opt-outs)
    if gmail is not None and not dry_run:
        sync = followups.sync_threads(crm, gmail, existing)
        report.synced, report.replies = sync.synced, sync.replies
        report.errors.extend(sync.errors)

    # 2. find new leads
    active_sources = sources if sources is not None else build_sources(source_group, settings)
    fresh = select_new_leads(collect(active_sources, limit, report), existing, settings, report)

    # retry leads that were stored earlier but never got a message (error or daily limit)
    pending = [l for l in existing if l.status == Status.NEW and l.email and not l.thread_id and not l.draft_id]
    work: list[tuple[Lead, bool]] = [(l, False) for l in pending] + [(l, True) for l in fresh[:limit]]

    # 3. personalise + draft/send
    slots = (settings.daily_limit - sent_today(existing)) if settings.mode == "send" else settings.daily_limit
    new_rows: list[Lead] = []
    touched: list[Lead] = []
    committed = False
    try:
        for lead, is_new in work:
            try:
                if lead.email:
                    if slots <= 0:
                        lead.notes = "queued: daily limit reached"
                        report.queued += 1
                    else:
                        _email_lead(lead, settings, gmail, ai, dry_run, report)
                        slots -= 1
                else:
                    lead.subject, lead.message = composer.compose_application(lead, settings, ai)
                    lead.status = Status.APPLY_READY
                    report.apply_ready += 1
            except Exception as exc:  # noqa: BLE001 - keep the lead, retry next run
                lead.notes = f"error: {redact(exc)}"[:200]
                report.errors.append(f"{lead.name}: {redact(exc)}")
            report.leads.append(lead)
            (new_rows if is_new else touched).append(lead)

        # 4. follow-ups (Day 3 / Day 7)
        if do_followups:
            fu = followups.run_followups(crm, gmail, ai, settings, existing, dry_run=dry_run,
                                         sent_today=sent_today(existing) + report.sent)
            report.followups_drafted, report.followups_sent = fu.drafted, fu.sent
            report.errors.extend(fu.errors)
    finally:
        # always persist whatever was processed, even after Ctrl+C or an API error
        try:
            crm.append(new_rows)
            crm.update(touched)
            committed = True
        except Exception as exc:  # noqa: BLE001
            report.errors.append(f"saving to CRM failed: {redact(exc)}")
    if committed and not dry_run:
        for source in active_sources:
            source.commit()
    return report


def _email_lead(lead: Lead, settings: Settings, gmail: GmailClient | None, ai: AIClient | None,
                dry_run: bool, report: RunReport) -> None:
    lead.subject, lead.message = composer.compose_email(lead, settings, ai)
    if dry_run or gmail is None:
        lead.notes = "[dry-run] not sent"
        return
    if settings.mode == "send":
        result = gmail.send(lead.email, lead.subject, lead.message)
        lead.status = Status.SENT
        lead.thread_id = result.thread_id
        lead.first_sent_at = lead.last_sent_at = iso(now_utc())
        report.sent += 1
        if settings.send_delay:
            time.sleep(settings.send_delay * random.uniform(0.6, 1.4))
    else:
        result = gmail.create_draft(lead.email, lead.subject, lead.message)
        lead.status = Status.DRAFTED
        lead.thread_id = result.thread_id
        lead.draft_id = result.draft_id
        report.drafted += 1
    lead.notes = ""


def run_sync_and_followups(settings: Settings, crm: CRM, gmail: GmailClient | None, ai: AIClient | None,
                           dry_run: bool = False) -> RunReport:
    """Only sync Gmail and handle follow-ups (no new lead discovery)."""
    report = RunReport()
    leads = crm.load()
    if gmail is not None and not dry_run:
        sync = followups.sync_threads(crm, gmail, leads)
        report.synced, report.replies = sync.synced, sync.replies
        report.errors.extend(sync.errors)
    fu = followups.run_followups(crm, gmail, ai, settings, leads, dry_run=dry_run, sent_today=sent_today(leads))
    report.followups_drafted, report.followups_sent = fu.drafted, fu.sent
    report.errors.extend(fu.errors)
    return report


def apply_queue(crm: CRM) -> list[Lead]:
    """Jobs without a public email: the personalised messages waiting to be pasted/submitted."""
    return sorted((l for l in crm.load() if l.status == Status.APPLY_READY), key=lambda l: l.score, reverse=True)
