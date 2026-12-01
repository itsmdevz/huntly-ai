"""OnlineJobs.ph source: collects public video-editing job listings.

Notes
- Only public listing pages are read (no login, no private data); robots.txt is honoured
  and requests are rate-limited.
- Employers on OnlineJobs.ph almost never publish an email. Leads from this source are
  therefore turned into a ready-to-paste *application message* (status `apply_ready`)
  rather than an email.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from huntly import utils
from huntly.errors import SourceError
from huntly.models import Lead
from huntly.sources.base import Source
from huntly.utils import extract_emails, html_to_text, parse_date, pick_best_email, truncate

BASE = "https://www.onlinejobs.ph"
JOB_HREF = re.compile(r"/jobseekers/job/")
JOB_ID = re.compile(r"(\d{4,})/?(?:[?#].*)?$")
POSTED = re.compile(r"Posted on\s*(\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}:\d{2})?)", re.IGNORECASE)
JOB_TYPE = re.compile(r"\b(Full[\s\-]?Time|Part[\s\-]?Time|Gig|Any)\b", re.IGNORECASE)
MONEY = re.compile(r"(?:[$€£]\s?[\d.,]+(?:\s?[-–]\s?[$€£]?\s?[\d.,]+)?(?:\s?(?:/|per)\s?\w+)?|\bDOE\b)", re.IGNORECASE)
REQUEST_DELAY = 1.5


def _card_for(anchor: Tag) -> Tag:
    """Walk up from a job link to the smallest ancestor that contains its 'Posted on' line."""
    node: Tag = anchor
    for _ in range(6):
        parent = node.parent
        if not isinstance(parent, Tag):
            break
        node = parent
        if POSTED.search(node.get_text(" ")):
            # stop before the container swallows several jobs
            if len(node.find_all("a", href=JOB_HREF)) <= 2:
                return node
    return node


def parse_listing(html: str) -> list[Lead]:
    """Parse one OnlineJobs.ph category/search page into leads (no network access)."""
    soup = BeautifulSoup(html or "", "html.parser")
    leads: list[Lead] = []
    seen: set[str] = set()
    for anchor in soup.find_all("a", href=JOB_HREF):
        href = anchor.get("href", "")
        url = urljoin(BASE, href.split("?")[0])
        match = JOB_ID.search(url)
        if not match or match.group(1) in seen:
            continue
        job_id = match.group(1)

        heading = anchor.find(re.compile(r"^h[1-6]$"))
        title = (heading.get_text(" ") if heading else anchor.get_text(" ")).strip()
        card = _card_for(anchor)
        card_text = card.get_text(" ")
        if not title:
            heading = card.find(re.compile(r"^h[1-6]$"))
            title = heading.get_text(" ").strip() if heading else ""
        if not title:
            continue
        title = re.sub(r"\s+", " ", title)
        title = re.sub(r"\s*(Full[\s\-]?Time|Part[\s\-]?Time|Gig|Any)\s*$", "", title, flags=re.IGNORECASE).strip()
        if not title:
            continue

        posted = POSTED.search(card_text)
        job_type = JOB_TYPE.search(card_text)
        money = MONEY.search(card_text)
        seen.add(job_id)

        description = re.sub(r"\s+", " ", card_text).strip()
        leads.append(
            Lead(
                source="onlinejobs",
                kind="job",
                name="OnlineJobs.ph employer",
                title=title,
                url=url,
                location="Philippines / worldwide",
                budget=money.group(0).strip() if money else "",
                posted_at=posted.group(1) if posted else "",
                summary=truncate(description, 300),
                description=description,
                context={"job_id": job_id, "job_type": job_type.group(1) if job_type else ""},
            )
        )
    return leads


def parse_detail(html: str) -> tuple[str, str]:
    """Return (full description text, email if the employer wrote one publicly)."""
    soup = BeautifulSoup(html or "", "html.parser")
    node = (
        soup.select_one("#job-description")
        or soup.select_one(".job-description")
        or soup.select_one("main")
        or soup.body
        or soup
    )
    text = html_to_text(str(node))
    return truncate(text, 6000), pick_best_email(extract_emails(text))


class OnlineJobsSource(Source):
    name = "onlinejobs"

    def _page_urls(self) -> list[str]:
        urls: list[str] = []
        for category in self.settings.onlinejobs_categories:
            category = category.strip("/ ")
            for page in range(self.settings.onlinejobs_pages):
                suffix = "" if page == 0 else f"/{page * 30}"
                urls.append(f"{BASE}/jobseekers/search/c/{category}{suffix}")
        return urls

    def fetch(self, limit: int = 50) -> list[Lead]:
        urls = self._page_urls()
        if not urls:
            return []
        if not utils.robots_allows(urls[0]):
            raise SourceError("OnlineJobs.ph robots.txt disallows automated access; skipping this source.")

        leads: list[Lead] = []
        seen: set[str] = set()
        for index, url in enumerate(urls):
            if index:
                time.sleep(REQUEST_DELAY)
            try:
                html = utils.get_text(url)
            except Exception as exc:  # noqa: BLE001
                if not leads:
                    raise SourceError(f"Could not load OnlineJobs.ph: {exc}") from exc
                break
            page_leads = parse_listing(html)
            if not page_leads:
                break
            for lead in page_leads:
                if lead.id not in seen:
                    seen.add(lead.id)
                    leads.append(lead)
            if len(leads) >= limit:
                break

        leads = leads[:limit]
        # Enrich the newest few with the full description (better personalisation).
        for lead in leads[:15]:
            time.sleep(REQUEST_DELAY)
            try:
                text, email = parse_detail(utils.get_text(lead.url))
            except Exception:  # noqa: BLE001 - enrichment is optional
                continue
            if text:
                lead.description = text
                lead.summary = truncate(text, 300)
            if email:
                lead.email = email
        return leads
