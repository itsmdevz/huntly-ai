"""Free remote-job APIs: Remotive, RemoteOK, Jobicy, Himalayas.

Each provider has published usage rules, so responses are cached on disk to stay far
below their rate limits, and every lead keeps a link back to the original listing
(use it to apply - that is what the providers' terms ask for):

  Remotive   max ~4 requests/day, jobs delayed 24h      -> cached 6h
  RemoteOK   one request returns the whole board         -> cached 1h
  Jobicy     at most one sync per hour                   -> cached 1h
  Himalayas  data refreshes every 24h; apply via applicationLink -> cached 24h
"""

from __future__ import annotations

import time
from typing import Any

from huntly import utils
from huntly.errors import SourceError
from huntly.models import Lead
from huntly.sources.base import Source
from huntly.utils import (extract_emails, html_to_text, is_video_job, iso, parse_date,
                          pick_best_email, truncate)

HOUR = 3600


def _money(low: Any, high: Any, currency: str = "", period: str = "") -> str:
    def fmt(value: Any) -> str:
        try:
            return f"{int(float(value)):,}"
        except (TypeError, ValueError):
            return ""

    lo, hi = fmt(low), fmt(high)
    if not lo and not hi:
        return ""
    amount = f"{lo}-{hi}" if lo and hi and lo != hi else (lo or hi)
    return " ".join(p for p in (currency, amount, f"/{period}" if period else "") if p).strip()


def _lead(source: str, *, title: str, company: str, url: str, description_html: str, location: str,
          budget: str, posted: Any, extra: dict[str, Any] | None = None) -> Lead | None:
    text = html_to_text(description_html or "")
    if not is_video_job(title, text):
        return None
    posted_dt = parse_date(posted)
    return Lead(
        source=source,
        kind="job",
        name=company or "Unknown company",
        title=title.strip(),
        email=pick_best_email(extract_emails(text)),
        url=url,
        location=location or "",
        budget=budget,
        posted_at=iso(posted_dt) if posted_dt else "",
        summary=truncate(text, 300),
        description=truncate(text, 4000),
        context=extra or {},
    )


# ----------------------------------------------------------------- parsers


def parse_remotive(payload: dict[str, Any]) -> list[Lead]:
    leads = []
    for job in payload.get("jobs", []):
        lead = _lead(
            "remotive", title=job.get("title", ""), company=job.get("company_name", ""),
            url=job.get("url", ""), description_html=job.get("description", ""),
            location=job.get("candidate_required_location", ""), budget=job.get("salary", "") or "",
            posted=job.get("publication_date"), extra={"job_type": job.get("job_type", "")},
        )
        if lead:
            leads.append(lead)
    return leads


def parse_remoteok(payload: list[Any]) -> list[Lead]:
    leads = []
    for job in payload:
        if not isinstance(job, dict) or not job.get("position"):
            continue  # first element is a legal notice
        tags = job.get("tags") or []
        title = job.get("position", "")
        text_hint = " ".join(tags) if isinstance(tags, list) else str(tags)
        lead = _lead(
            "remoteok", title=title, company=job.get("company", ""), url=job.get("url", ""),
            description_html=f"{text_hint}. {job.get('description', '')}",
            location=job.get("location", ""), budget=_money(job.get("salary_min"), job.get("salary_max"), "$", "yr"),
            posted=job.get("date") or job.get("epoch"),
            extra={"apply_url": job.get("apply_url", ""), "tags": tags if isinstance(tags, list) else []},
        )
        if lead:
            leads.append(lead)
    return leads


def parse_jobicy(payload: dict[str, Any]) -> list[Lead]:
    leads = []
    for job in payload.get("jobs", []):
        geo = job.get("jobGeo", "")
        lead = _lead(
            "jobicy", title=job.get("jobTitle", ""), company=job.get("companyName", ""),
            url=job.get("url", ""),
            description_html=job.get("jobDescription") or job.get("jobExcerpt", ""),
            location=", ".join(geo) if isinstance(geo, list) else str(geo or ""),
            budget=_money(job.get("salaryMin"), job.get("salaryMax"), job.get("salaryCurrency", ""),
                          job.get("salaryPeriod", "")),
            posted=job.get("pubDate"), extra={"job_type": job.get("jobType", "")},
        )
        if lead:
            leads.append(lead)
    return leads


def parse_himalayas(payload: dict[str, Any]) -> list[Lead]:
    leads = []
    for job in payload.get("jobs", []):
        restrictions = job.get("locationRestrictions") or []
        location = ", ".join(restrictions) if isinstance(restrictions, list) and restrictions else "Worldwide"
        lead = _lead(
            "himalayas", title=job.get("title", ""), company=job.get("companyName", ""),
            url=job.get("applicationLink") or "",  # Himalayas requires applying via applicationLink
            description_html=job.get("description") or job.get("excerpt", ""),
            location=location,
            budget=_money(job.get("minSalary"), job.get("maxSalary"), job.get("currency", ""),
                          job.get("salaryPeriod", "")),
            posted=job.get("pubDate"), extra={"employment_type": job.get("employmentType", "")},
        )
        if lead and lead.url:
            leads.append(lead)
    return leads


# ----------------------------------------------------------------- sources


class _RemoteSource(Source):
    ttl = HOUR

    def _cached(self, key: str, fetch) -> Any:
        try:
            return utils.cached_json(self.settings.cache_dir, key, fetch, self.ttl)
        except Exception as exc:  # noqa: BLE001
            raise SourceError(f"{self.name}: {exc}") from exc


class RemotiveSource(_RemoteSource):
    name = "remotive"
    ttl = 6 * HOUR

    def fetch(self, limit: int = 50) -> list[Lead]:
        data = self._cached(
            "remotive_video",
            lambda: utils.get_json("https://remotive.com/api/remote-jobs", params={"search": "video", "limit": 100}),
        )
        return parse_remotive(data)[:limit]


class RemoteOKSource(_RemoteSource):
    name = "remoteok"

    def fetch(self, limit: int = 50) -> list[Lead]:
        data = self._cached("remoteok_all", lambda: utils.get_json("https://remoteok.com/api"))
        return parse_remoteok(data)[:limit]


class JobicySource(_RemoteSource):
    name = "jobicy"

    def fetch(self, limit: int = 50) -> list[Lead]:
        leads: dict[str, Lead] = {}
        for index, tag in enumerate(("video editor", "video editing")):
            if index:
                time.sleep(2)
            data = self._cached(
                f"jobicy_{tag.replace(' ', '_')}",
                lambda tag=tag: utils.get_json("https://jobicy.com/api/jobs", params={"count": 100, "tag": tag}),
            )
            for lead in parse_jobicy(data):
                leads.setdefault(lead.id, lead)
        return list(leads.values())[:limit]


class HimalayasSource(_RemoteSource):
    name = "himalayas"
    ttl = 24 * HOUR

    def fetch(self, limit: int = 50) -> list[Lead]:
        leads: dict[str, Lead] = {}
        for page in (1, 2):
            if page > 1:
                time.sleep(1)
            data = self._cached(
                f"himalayas_video_editor_p{page}",
                lambda page=page: utils.get_json(
                    "https://himalayas.app/jobs/api/search", params={"q": "video editor", "page": page}
                ),
            )
            for lead in parse_himalayas(data):
                leads.setdefault(lead.id, lead)
        return list(leads.values())[:limit]
