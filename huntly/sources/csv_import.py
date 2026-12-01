"""CSV import - for LinkedIn, Indeed, JobStreet, Glassdoor and anything else.

Those sites have no free public API and aggressively block scrapers, so Huntly never
scrapes them. Instead, export/copy listings into a CSV (many job-alert tools, browser
extensions and spreadsheets can do this) and drop the file into the `imports/` folder
or run `huntly import-csv FILE`. Column names are matched flexibly.
"""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

from huntly.errors import SourceError
from huntly.models import Lead
from huntly.sources.base import Source
from huntly.utils import extract_emails, iso, parse_date, pick_best_email, truncate

COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "title": ("title", "job title", "job_title", "position", "role", "job"),
    "company": ("company", "company name", "company_name", "employer", "organization", "organisation"),
    "email": ("email", "contact email", "e-mail", "contact_email", "apply email"),
    "contact": ("contact", "contact name", "contact_name", "recruiter", "hiring manager"),
    "url": ("url", "link", "job url", "job_url", "apply url", "apply_url", "job link", "posting url"),
    "location": ("location", "job location", "city", "country"),
    "description": ("description", "job description", "details", "snippet", "summary", "job_description"),
    "posted": ("date", "posted", "date posted", "posted_at", "date_posted", "posting date"),
    "budget": ("salary", "budget", "pay", "compensation", "rate"),
    "source": ("source", "platform", "site", "board"),
    "kind": ("kind", "type"),
}


def _normalise(name: str) -> str:
    return (name or "").strip().lower().replace("﻿", "")


def _pick(row: dict[str, str], key: str) -> str:
    for alias in COLUMN_ALIASES[key]:
        value = row.get(alias)
        if value and value.strip():
            return value.strip()
    return ""


def import_csv(path: Path, default_source: str = "") -> list[Lead]:
    """Read a CSV file into leads. Raises ValueError if no recognisable columns exist."""
    path = Path(path)
    source_label = default_source or f"csv:{path.stem}"
    leads: list[Lead] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        if not reader.fieldnames:
            raise ValueError(f"{path.name} has no header row")
        headers = {_normalise(h) for h in reader.fieldnames}
        known = {alias for aliases in COLUMN_ALIASES.values() for alias in aliases}
        if not headers & known:
            raise ValueError(
                f"{path.name}: no recognisable columns. Expected some of: title, company, email, url, description"
            )
        for raw in reader:
            row = {_normalise(k): (v or "") for k, v in raw.items() if k}
            title = _pick(row, "title")
            company = _pick(row, "company")
            url = _pick(row, "url")
            if not (title or company or url):
                continue
            description = _pick(row, "description")
            email = _pick(row, "email") or pick_best_email(extract_emails(f"{description} {title}"))
            posted = parse_date(_pick(row, "posted"))
            kind = "channel" if (_pick(row, "kind").lower() == "channel" or "youtube.com" in url) else "job"
            leads.append(
                Lead(
                    source=_pick(row, "source") or source_label,
                    kind=kind,
                    name=company or ("Unknown company" if kind == "job" else title),
                    title=title,
                    email=email,
                    url=url,
                    contact_name=_pick(row, "contact"),
                    location=_pick(row, "location"),
                    budget=_pick(row, "budget"),
                    posted_at=iso(posted) if posted else _pick(row, "posted"),
                    summary=truncate(description, 300),
                    description=description,
                )
            )
    return leads


class CsvInboxSource(Source):
    """Auto-imports every *.csv in the imports folder, then archives it to imports/done/."""

    name = "csv"

    def __init__(self, settings):
        super().__init__(settings)
        self._processed: list[Path] = []

    def fetch(self, limit: int = 50) -> list[Lead]:
        folder = self.settings.imports_dir
        if not folder.exists():
            return []
        leads: list[Lead] = []
        for path in sorted(folder.glob("*.csv")):
            try:
                leads.extend(import_csv(path))
                self._processed.append(path)
            except (ValueError, OSError, csv.Error) as exc:
                raise SourceError(f"{path.name}: {exc}") from exc
        return leads

    def commit(self) -> None:
        if not self._processed:
            return
        done = self.settings.imports_dir / "done"
        done.mkdir(parents=True, exist_ok=True)
        for path in self._processed:
            try:
                shutil.move(str(path), str(done / path.name))
            except OSError:
                pass
        self._processed.clear()
