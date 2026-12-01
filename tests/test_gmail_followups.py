import base64
from datetime import timedelta
from email import message_from_bytes

from huntly import followups
from huntly.followups import classify_reply, due_stage, run_followups, status_from_thread, sync_threads
from huntly.gmail import ThreadSummary, build_raw_message, summarize_thread
from huntly.models import Status
from huntly.sheets import MemoryCRM
from huntly.utils import iso, now_utc

from conftest import FakeGmail, channel_lead

THREAD = {"messages": [
    {"labelIds": ["SENT"], "internalDate": "1764547200000",
     "payload": {"headers": [{"name": "From", "value": "me@gmail.com"}]}, "snippet": "hi"},
    {"labelIds": ["INBOX"], "internalDate": "1764633600000",
     "payload": {"headers": [{"name": "From", "value": "Creator <biz@a.com>"}]}, "snippet": "Sounds good!"},
    {"labelIds": ["DRAFT"], "payload": {"headers": []}},
]}


def test_summarize_thread_detects_sent_reply_and_draft():
    summary = summarize_thread(THREAD, "me@gmail.com")
    assert len(summary.sent_at) == 1 and summary.replies == ["Sounds good!"] and summary.has_draft
    assert not summary.bounced


def test_summarize_thread_detects_bounce():
    bounce = {"messages": [{"labelIds": ["INBOX"], "payload": {"headers": [
        {"name": "From", "value": "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"}]}, "snippet": "failed"}]}
    assert summarize_thread(bounce, "me@gmail.com").bounced


def test_build_raw_message_threading_headers():
    raw = build_raw_message("a@b.com", "Re: Hi", "Body text", "<id@mail>", "<id@mail>")
    msg = message_from_bytes(base64.urlsafe_b64decode(raw))
    assert msg["To"] == "a@b.com" and msg["Subject"] == "Re: Hi" and msg["In-Reply-To"] == "<id@mail>"
    assert "Body text" in msg.get_payload(decode=True).decode()


def test_reply_classification():
    assert classify_reply("Out of office until Monday") == "ignore"
    assert classify_reply("No thanks, please remove me") == "optout"
    assert classify_reply("Sure, send the sample!") == "reply"


def test_status_from_thread():
    t = now_utc()
    assert status_from_thread(ThreadSummary(has_draft=True)) == Status.DRAFTED
    assert status_from_thread(ThreadSummary()) == Status.DISCARDED
    assert status_from_thread(ThreadSummary(sent_at=[t])) == Status.SENT
    assert status_from_thread(ThreadSummary(sent_at=[t], has_draft=True)) == Status.F1_DRAFTED
    assert status_from_thread(ThreadSummary(sent_at=[t, t])) == Status.F1_SENT
    assert status_from_thread(ThreadSummary(sent_at=[t, t, t])) == Status.F2_SENT
    assert status_from_thread(ThreadSummary(sent_at=[t], replies=["Interested!"])) == Status.REPLIED
    assert status_from_thread(ThreadSummary(sent_at=[t], replies=["no thanks"])) == Status.UNSUBSCRIBED
    assert status_from_thread(ThreadSummary(sent_at=[t], replies=["Automatic reply: away from desk"])) == Status.SENT
    assert status_from_thread(ThreadSummary(sent_at=[t], bounced=True)) == Status.BOUNCED


def _sent_lead(days_ago, status=Status.SENT):
    first = iso(now_utc() - timedelta(days=days_ago))
    return channel_lead(status=status, thread_id="t1", first_sent_at=first, last_sent_at=first, subject="Editing help for Creator A")


def test_due_stage_day3_and_day7():
    assert due_stage(_sent_lead(2), (3, 7)) is None
    assert due_stage(_sent_lead(3.1), (3, 7)) == 1
    assert due_stage(_sent_lead(5, Status.F1_SENT), (3, 7)) is None
    assert due_stage(_sent_lead(7.2, Status.F1_SENT), (3, 7)) == 2
    assert due_stage(_sent_lead(30, Status.F2_SENT), (3, 7)) is None
    assert due_stage(_sent_lead(30, Status.REPLIED), (3, 7)) is None
    assert due_stage(channel_lead(status=Status.SENT, thread_id="t1"), (3, 7)) is None


def test_run_followups_creates_threaded_drafts(settings):
    lead = _sent_lead(4)
    gmail, crm = FakeGmail(), MemoryCRM([lead])
    report = run_followups(crm, gmail, None, settings, [lead])
    assert report.drafted == 1 and lead.status == Status.F1_DRAFTED and lead.draft_id == "d1"
    draft = gmail.drafts[0]
    assert draft["thread_id"] == "t1" and draft["subject"] == "Re: Editing help for Creator A"
    assert draft["to"] == "biz@creatora.com"
    assert run_followups(crm, gmail, None, settings, [lead]).drafted == 0  # not due again until sent


def test_sync_tracks_sent_replied_and_discarded(settings):
    sent_time = now_utc() - timedelta(days=1)
    drafted = channel_lead(name="D", url="https://y/d", status=Status.DRAFTED, thread_id="t1", draft_id="d1")
    replying = channel_lead(name="R", url="https://y/r", status=Status.SENT, thread_id="t2")
    deleted = channel_lead(name="X", url="https://y/x", status=Status.DRAFTED, thread_id="t3", draft_id="d3")
    gmail = FakeGmail()
    gmail.summaries["t1"] = ThreadSummary(sent_at=[sent_time])
    gmail.summaries["t2"] = ThreadSummary(sent_at=[sent_time], replies=["Yes please"])
    leads = [drafted, replying, deleted]  # t3 missing -> thread no longer exists
    crm = MemoryCRM(leads)
    report = sync_threads(crm, gmail, leads)
    assert drafted.status == Status.SENT and drafted.draft_id == "" and drafted.first_sent_at == iso(sent_time)
    assert replying.status == Status.REPLIED and deleted.status == Status.DISCARDED
    assert report.synced == 3 and report.replies == 1
