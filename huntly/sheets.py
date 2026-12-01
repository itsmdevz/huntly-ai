"""Google Sheets CRM (plus an in-memory CRM used by --dry-run and tests)."""

from __future__ import annotations

import re
import time
from typing import Any, Protocol

from huntly.auth import build_service
from huntly.config import Settings, save_state
from huntly.errors import ConfigError
from huntly.models import HEADERS, Lead, Status

MAX_ROWS = 5000


class CRM(Protocol):
    def load(self) -> list[Lead]: ...
    def append(self, leads: list[Lead]) -> None: ...
    def update(self, leads: list[Lead]) -> None: ...


def col_letter(number: int) -> str:
    """1 -> A, 26 -> Z, 27 -> AA."""
    letters = ""
    while number > 0:
        number, rem = divmod(number - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


class MemoryCRM:
    """Keeps leads in memory. Used for --dry-run and unit tests."""

    def __init__(self, leads: list[Lead] | None = None):
        self.leads: list[Lead] = list(leads or [])

    def load(self) -> list[Lead]:
        return list(self.leads)

    def append(self, leads: list[Lead]) -> None:
        known = {lead.id for lead in self.leads}
        self.leads.extend(lead for lead in leads if lead.id not in known)

    def update(self, leads: list[Lead]) -> None:
        index = {lead.id: i for i, lead in enumerate(self.leads)}
        for lead in leads:
            if lead.id in index:
                self.leads[index[lead.id]] = lead


class SheetsCRM:
    """Stores every lead as a row in a Google Sheet, with a Dashboard tab of live counts."""

    def __init__(self, settings: Settings, service: Any = None):
        self.settings = settings
        self._service = service
        self.sheet_id = settings.sheet_id
        self.tab = settings.sheet_tab
        self._headers: list[str] = []
        self._ready = False

    # ----------------------------------------------------------- plumbing
    @property
    def service(self) -> Any:
        if self._service is None:
            self._service = build_service(self.settings, "sheets", "v4")
        return self._service

    @property
    def url(self) -> str:
        return f"https://docs.google.com/spreadsheets/d/{self.sheet_id}/edit" if self.sheet_id else ""

    @staticmethod
    def _execute(request: Any, retries: int = 4) -> Any:
        delay = 3.0
        for attempt in range(retries):
            try:
                return request.execute()
            except Exception as exc:  # noqa: BLE001 - googleapiclient.errors.HttpError
                status = getattr(getattr(exc, "resp", None), "status", None)
                if status in (429, 500, 502, 503) and attempt < retries - 1:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise
        raise ConfigError("Google Sheets request failed")  # pragma: no cover

    def _values(self) -> Any:
        return self.service.spreadsheets().values()

    # -------------------------------------------------------------- setup
    def ensure(self) -> str:
        """Create the spreadsheet (first run) or verify the tab + headers exist."""
        if self._ready:
            return self.sheet_id
        if not self.sheet_id:
            self._create()
        else:
            self._verify_tab()
        self._read_headers()
        self._ready = True
        return self.sheet_id

    def _create(self) -> None:
        body = {
            "properties": {"title": "Huntly AI CRM"},
            "sheets": [
                {"properties": {"title": self.tab, "gridProperties": {"frozenRowCount": 1}}},
                {"properties": {"title": "Dashboard"}},
            ],
        }
        created = self._execute(self.service.spreadsheets().create(body=body))
        self.sheet_id = created["spreadsheetId"]
        save_state(self.settings, sheet_id=self.sheet_id)
        self._write_headers()
        self._format(created["sheets"][0]["properties"]["sheetId"])
        self._write_dashboard(created["sheets"][1]["properties"]["sheetId"])

    def _verify_tab(self) -> None:
        meta = self._execute(self.service.spreadsheets().get(spreadsheetId=self.sheet_id, fields="sheets.properties"))
        titles = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta.get("sheets", [])}
        if self.tab not in titles:
            reply = self._execute(
                self.service.spreadsheets().batchUpdate(
                    spreadsheetId=self.sheet_id,
                    body={"requests": [{"addSheet": {"properties": {"title": self.tab, "gridProperties": {"frozenRowCount": 1}}}}]},
                )
            )
            sheet_gid = reply["replies"][0]["addSheet"]["properties"]["sheetId"]
            self._write_headers()
            self._format(sheet_gid)
            return
        first = self._execute(self._values().get(spreadsheetId=self.sheet_id, range=f"{self.tab}!A1:{col_letter(len(HEADERS))}1"))
        if not first.get("values"):
            self._write_headers()
            self._format(titles[self.tab])

    def _write_headers(self) -> None:
        self._execute(
            self._values().update(
                spreadsheetId=self.sheet_id, range=f"{self.tab}!A1", valueInputOption="RAW", body={"values": [HEADERS]}
            )
        )

    def _read_headers(self) -> None:
        reply = self._execute(self._values().get(spreadsheetId=self.sheet_id, range=f"{self.tab}!1:1"))
        rows = reply.get("values", [])
        self._headers = [h.strip() for h in rows[0]] if rows else list(HEADERS)
        missing = [h for h in HEADERS if h not in self._headers]
        if missing:
            raise ConfigError(
                f"Sheet tab '{self.tab}' is missing columns: {', '.join(missing)}. "
                "Delete the tab (or point HUNTLY_SHEET_TAB at a new name) so Huntly can recreate it."
            )

    def _format(self, gid: int) -> None:
        status_idx = HEADERS.index("status")
        widths = {"name": 180, "title": 220, "email": 200, "url": 200, "subject": 240, "message": 420, "summary": 260}
        requests: list[dict[str, Any]] = [
            {"repeatCell": {
                "range": {"sheetId": gid, "startRowIndex": 0, "endRowIndex": 1},
                "cell": {"userEnteredFormat": {
                    "backgroundColor": {"red": 0.10, "green": 0.13, "blue": 0.20},
                    "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                }},
                "fields": "userEnteredFormat(backgroundColor,textFormat)",
            }},
            {"repeatCell": {
                "range": {"sheetId": gid, "startRowIndex": 1, "endRowIndex": MAX_ROWS},
                "cell": {"userEnteredFormat": {"wrapStrategy": "CLIP"}},
                "fields": "userEnteredFormat.wrapStrategy",
            }},
            {"setBasicFilter": {"filter": {"range": {
                "sheetId": gid, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": len(HEADERS)}}}},
            {"setDataValidation": {
                "range": {"sheetId": gid, "startRowIndex": 1, "endRowIndex": MAX_ROWS,
                          "startColumnIndex": status_idx, "endColumnIndex": status_idx + 1},
                "rule": {"condition": {"type": "ONE_OF_LIST",
                                       "values": [{"userEnteredValue": s} for s in Status.ALL]},
                         "showCustomUi": True, "strict": False},
            }},
        ]
        for header, width in widths.items():
            idx = HEADERS.index(header)
            requests.append({"updateDimensionProperties": {
                "range": {"sheetId": gid, "dimension": "COLUMNS", "startIndex": idx, "endIndex": idx + 1},
                "properties": {"pixelSize": width}, "fields": "pixelSize"}})
        self._execute(self.service.spreadsheets().batchUpdate(spreadsheetId=self.sheet_id, body={"requests": requests}))

    def _write_dashboard(self, gid: int) -> None:
        col = col_letter(HEADERS.index("status") + 1)
        tab = self.tab

        def count(status: str) -> str:
            return f'=COUNTIF({tab}!{col}:{col},"{status}")'

        sent_like = "+".join(count(s)[1:] for s in (Status.SENT, Status.F1_SENT, Status.F2_SENT))
        positive = "+".join(count(s)[1:] for s in (Status.REPLIED, Status.MEETING, Status.WON))
        rows: list[list[str]] = [
            ["Huntly AI - pipeline", ""],
            ["Total leads", f"=COUNTA({tab}!A2:A)"],
            ["Emails sent (all stages)", f"={sent_like}"],
            ["Positive outcomes (replied + meeting + won)", f"={positive}"],
            ["Reply rate", f"=IFERROR(({positive})/({sent_like}+{positive}),0)"],
            ["", ""],
            ["Status", "Count"],
        ]
        rows.extend([[status, count(status)] for status in Status.ALL])
        self._execute(
            self._values().update(
                spreadsheetId=self.sheet_id, range="Dashboard!A1", valueInputOption="USER_ENTERED", body={"values": rows}
            )
        )
        self._execute(
            self.service.spreadsheets().batchUpdate(
                spreadsheetId=self.sheet_id,
                body={"requests": [
                    {"repeatCell": {
                        "range": {"sheetId": gid, "startRowIndex": 4, "endRowIndex": 5, "startColumnIndex": 1, "endColumnIndex": 2},
                        "cell": {"userEnteredFormat": {"numberFormat": {"type": "PERCENT", "pattern": "0.0%"}}},
                        "fields": "userEnteredFormat.numberFormat"}},
                    {"repeatCell": {
                        "range": {"sheetId": gid, "startRowIndex": 0, "endRowIndex": 1},
                        "cell": {"userEnteredFormat": {"textFormat": {"bold": True, "fontSize": 14}}},
                        "fields": "userEnteredFormat.textFormat"}},
                    {"updateDimensionProperties": {
                        "range": {"sheetId": gid, "dimension": "COLUMNS", "startIndex": 0, "endIndex": 1},
                        "properties": {"pixelSize": 320}, "fields": "pixelSize"}},
                ]},
            )
        )

    # --------------------------------------------------------------- data
    def _row_for(self, lead: Lead) -> list[str]:
        mapping = dict(zip(HEADERS, lead.to_row()))
        return [mapping.get(header, "") for header in self._headers]

    def load(self) -> list[Lead]:
        self.ensure()
        reply = self._execute(self._values().get(spreadsheetId=self.sheet_id, range=f"{self.tab}!A1:{col_letter(len(self._headers))}"))
        rows = reply.get("values", [])
        if len(rows) < 2:
            return []
        headers = [h.strip() for h in rows[0]]
        leads: list[Lead] = []
        for offset, row in enumerate(rows[1:], start=2):
            if not any(cell.strip() for cell in row):
                continue
            lead = Lead.from_row(headers, row, row_number=offset)
            if lead.id:
                leads.append(lead)
        return leads

    def append(self, leads: list[Lead]) -> None:
        if not leads:
            return
        self.ensure()
        reply = self._execute(
            self._values().append(
                spreadsheetId=self.sheet_id, range=f"{self.tab}!A1", valueInputOption="RAW",
                insertDataOption="INSERT_ROWS", body={"values": [self._row_for(lead) for lead in leads]},
            )
        )
        match = re.search(r"!?[A-Z]+(\d+):[A-Z]+(\d+)", (reply.get("updates") or {}).get("updatedRange", ""))
        if match:
            start = int(match.group(1))
            for i, lead in enumerate(leads):
                lead.row = start + i

    def update(self, leads: list[Lead]) -> None:
        rows = [lead for lead in leads if lead.row > 0]
        if not rows:
            return
        self.ensure()
        last = col_letter(len(self._headers))
        data = [{"range": f"{self.tab}!A{lead.row}:{last}{lead.row}", "values": [self._row_for(lead)]} for lead in rows]
        for start in range(0, len(data), 100):
            self._execute(
                self._values().batchUpdate(
                    spreadsheetId=self.sheet_id,
                    body={"valueInputOption": "RAW", "data": data[start:start + 100]},
                )
            )
