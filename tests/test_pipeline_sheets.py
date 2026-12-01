from dataclasses import replace

import pytest

from huntly import pipeline
from huntly.models import HEADERS, Lead, Status
from huntly.sheets import MemoryCRM, SheetsCRM
from huntly.utils import iso, now_utc

from conftest import FakeGmail, FakeSource, GOOD_AI_JSON, channel_lead, job_lead, make_ai


def _batch(settings):
    return [
        channel_lead(),
        channel_lead(),  # exact duplicate of the first
        job_lead(posted_at=iso(now_utc())),
        job_lead(title="Account Manager", source="remoteok", url="https://r/1", posted_at="2020-01-01", location="USA only"),
    ]


def test_draft_mode_full_cycle_and_dedupe(settings):
    crm, gmail = MemoryCRM(), FakeGmail()
    source = FakeSource(settings, _batch(settings))
    report = pipeline.run_auto(settings, "all", crm, gmail, make_ai(GOOD_AI_JSON), sources=[source])

    assert report.drafted == 1 and report.apply_ready == 1 and report.low_score == 1 and report.duplicates == 1
    assert len(gmail.drafts) == 1 and gmail.sent == []
    assert "An idea for your next upload" == gmail.drafts[0]["subject"]
    by_status = {lead.status for lead in crm.leads}
    assert by_status == {Status.DRAFTED, Status.APPLY_READY} and source.committed
    drafted = next(l for l in crm.leads if l.status == Status.DRAFTED)
    assert drafted.thread_id and drafted.draft_id and drafted.message.endswith("no thanks\" and I won't email again.")

    again = pipeline.run_auto(settings, "all", crm, gmail, None, sources=[FakeSource(settings, _batch(settings))])
    assert again.drafted == 0 and again.apply_ready == 0 and len(crm.leads) == 2 and len(gmail.drafts) == 1


def test_send_mode_respects_daily_limit_and_queues_rest(settings):
    send = replace(settings, mode="send", daily_limit=1)
    crm, gmail = MemoryCRM(), FakeGmail()
    leads = [channel_lead(), channel_lead(name="Creator B", email="biz@creatorb.com", url="https://www.youtube.com/@b")]
    report = pipeline.run_auto(send, "youtube", crm, gmail, None, sources=[FakeSource(send, leads)])
    assert report.sent == 1 and report.queued == 1 and len(gmail.sent) == 1
    sent = next(l for l in crm.leads if l.status == Status.SENT)
    assert sent.first_sent_at and sent.thread_id.startswith("st")
    queued = next(l for l in crm.leads if l.status == Status.NEW)
    assert "daily limit" in queued.notes and queued.email == "biz@creatorb.com"

    # next "day": the queued lead is retried automatically
    sent.last_sent_at = "2020-01-01T00:00:00Z"
    retry = pipeline.run_auto(send, "youtube", crm, gmail, None, sources=[FakeSource(send, [])])
    assert retry.sent == 1 and queued.status == Status.SENT


def test_dry_run_never_touches_gmail_or_archives_sources(settings):
    crm = MemoryCRM()
    source = FakeSource(settings, [channel_lead()])
    report = pipeline.run_auto(settings, "all", crm, None, None, dry_run=True, sources=[source])
    assert len(report.leads) == 1 and report.leads[0].message and not source.committed


def test_gmail_required_when_not_dry_run(settings):
    with pytest.raises(Exception):
        pipeline.run_auto(settings, "all", MemoryCRM(), None, None, sources=[])


def test_failing_source_is_reported_not_fatal(settings):
    class Broken(FakeSource):
        def fetch(self, limit=50):
            raise RuntimeError("boom")

    report = pipeline.run_auto(settings, "all", MemoryCRM(), FakeGmail(), None,
                               sources=[Broken(settings, []), FakeSource(settings, [channel_lead()])])
    assert any("boom" in e for e in report.errors) and report.drafted == 1


def test_suppressed_contacts_are_never_emailed(settings):
    crm = MemoryCRM([channel_lead(name="Old", url="https://y/old", email="stop@old.com", status=Status.UNSUBSCRIBED)])
    gmail = FakeGmail()
    report = pipeline.run_auto(settings, "all", crm, gmail, None,
                               sources=[FakeSource(settings, [channel_lead(name="New", url="https://y/new", email="stop@old.com")])])
    assert gmail.drafts == [] and report.duplicates + report.suppressed == 1


# ------------------------------------------------------------ Sheets (fake API)


class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeSheetsApi:
    def __init__(self):
        self.rows: list[list[str]] = []
        self.created = None

    def spreadsheets(self):
        api = self

        class Spreadsheets:
            def create(self, body):
                def run():
                    api.created = body
                    return {"spreadsheetId": "SID123", "sheets": [{"properties": {"sheetId": 0}}, {"properties": {"sheetId": 1}}]}
                return _Req(run)

            def batchUpdate(self, spreadsheetId, body):
                return _Req(lambda: {})

            def values(self):
                return Values()

        class Values:
            def update(self, spreadsheetId, range, valueInputOption, body):
                def run():
                    if range.startswith("Leads!A1"):
                        api.rows = [body["values"][0]]
                    return {}
                return _Req(run)

            def get(self, spreadsheetId, range):
                return _Req(lambda: {"values": [api.rows[0]]} if range.endswith("!1:1") else {"values": api.rows})

            def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
                def run():
                    start = len(api.rows) + 1
                    api.rows.extend(body["values"])
                    return {"updates": {"updatedRange": f"Leads!A{start}:W{len(api.rows)}"}}
                return _Req(run)

            def batchUpdate(self, spreadsheetId, body):
                def run():
                    for item in body["data"]:
                        row = int(item["range"].split("!A")[1].split(":")[0])
                        api.rows[row - 1] = item["values"][0]
                    return {}
                return _Req(run)

        return Spreadsheets()


def test_sheets_crm_roundtrip(settings):
    api = FakeSheetsApi()
    crm = SheetsCRM(settings, service=api)
    lead = channel_lead(score=88, status=Status.DRAFTED, thread_id="t1")

    crm.append([lead])
    assert crm.sheet_id == "SID123" and api.created["properties"]["title"] == "Huntly AI CRM"
    assert api.rows[0] == HEADERS and lead.row == 2
    assert settings.state_file.exists()  # sheet id remembered for next time

    loaded = crm.load()
    assert len(loaded) == 1 and loaded[0].email == "biz@creatora.com" and loaded[0].score == 88 and loaded[0].row == 2
    assert loaded[0].context["subs"] == 20000

    loaded[0].status = Status.SENT
    crm.update(loaded)
    assert api.rows[1][HEADERS.index("status")] == "sent"
