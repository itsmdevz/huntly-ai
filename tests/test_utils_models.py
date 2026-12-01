from datetime import datetime, timedelta, timezone

from huntly.models import HEADERS, Lead, Status, make_id
from huntly.utils import (cached_json, days_since, extract_emails, html_to_text, is_video_job, iso,
                          parse_date, pick_best_email, truncate)


def test_extract_emails_filters_junk_and_deobfuscates():
    text = "Business: Biz@Studio.com, john [at] mail [dot] com. logo@2x.png noreply@brand.com test@example.com"
    assert extract_emails(text) == ["biz@studio.com", "john@mail.com"]


def test_pick_best_email_prefers_business_addresses():
    assert pick_best_email(["jane@gmail.com", "business@jane.com", "info@jane.com"]) == "business@jane.com"
    assert pick_best_email([]) == ""


def test_is_video_job():
    assert is_video_job("Video Editor")
    assert is_video_job("Senior Motion Graphics Designer")
    assert is_video_job("Editor", "we need someone to cut YouTube video content")
    assert not is_video_job("Copy Editor")
    assert not is_video_job("Photo Editor")
    assert is_video_job("Photo & Video Editor")
    assert not is_video_job("Account Manager")


def test_parse_date_variants():
    assert parse_date("2026-12-01 10:59:18").year == 2026
    assert parse_date("2026-12-01T10:59:18Z").tzinfo is not None
    assert parse_date(1764547200).year == 2025
    assert parse_date(1764547200000).year == 2025
    assert parse_date("Tue, 01 Dec 2026 10:00:00 +0000").month == 12
    assert parse_date("not a date") is None
    assert parse_date("") is None


def test_days_since():
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    assert round(days_since("2026-12-07T00:00:00Z", now)) == 3
    assert days_since("", now) is None


def test_text_helpers():
    assert truncate("a  b   c", 100) == "a b c"
    assert truncate("x" * 50, 10).endswith("…") and len(truncate("x" * 50, 10)) == 10
    assert html_to_text("<p>Hello</p><script>x()</script><p>World</p>") == "Hello\nWorld"


def test_cached_json_uses_cache(tmp_path):
    calls = []

    def fetch():
        calls.append(1)
        return {"a": 1}

    assert cached_json(tmp_path, "k", fetch, 3600) == {"a": 1}
    assert cached_json(tmp_path, "k", fetch, 3600) == {"a": 1}
    assert len(calls) == 1
    cached_json(tmp_path, "k", fetch, 0)
    assert len(calls) == 2


def test_lead_row_roundtrip_and_id():
    lead = Lead(source="youtube", kind="channel", name="A", email="A@B.com", url="https://x.test/a",
                context={"subs": 10, "recent_titles": ["t"]}, score=77, status=Status.DRAFTED)
    row = lead.to_row()
    assert len(row) == len(HEADERS)
    back = Lead.from_row(HEADERS, row, row_number=5)
    assert back.email == "a@b.com" and back.score == 77 and back.row == 5
    assert back.context["subs"] == 10 and back.id == lead.id
    assert make_id("channel", "https://X.test/a") == make_id("channel", "https://x.test/a")


def test_context_is_capped():
    lead = Lead(source="s", kind="job", name="n", context={"big": "x" * 5000, "small": 1})
    assert len(lead.to_row()[HEADERS.index("context")]) <= 2000
    assert iso(datetime(2026, 1, 1, tzinfo=timezone.utc)) == "2026-01-01T00:00:00Z"
