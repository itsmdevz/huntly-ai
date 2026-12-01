from dataclasses import replace

from huntly.models import Lead
from huntly.scoring import is_geo_restricted, score_lead
from huntly.sources.csv_import import CsvInboxSource, import_csv
from huntly.sources.onlinejobs import parse_detail, parse_listing
from huntly.sources.remote import parse_himalayas, parse_jobicy, parse_remoteok, parse_remotive
from huntly.sources.youtube import build_channel_lead, parse_uploads
from huntly.utils import iso, now_utc

from conftest import channel_lead, job_lead

ONLINEJOBS_HTML = """
<div id="results">
 <div class="jobpost-cat-box">
  <a href="/jobseekers/job/Video-Editor-1739847"><h4>Video Editor <span class="badge">Full Time</span></h4></a>
  <p><em>Posted on 2026-12-01 10:59:18</em></p>
  <p>Edit YouTube videos. $800/month</p>
 </div>
 <div class="jobpost-cat-box">
  <a href="/jobseekers/job/Short-Form-Editor-1739000"><h4>Short Form Editor</h4></a>
  <em>Posted on 2026-11-28 08:00:00</em> <span>Gig</span> €0.10 per minute of footage
 </div>
 <a href="/jobseekers/job/Video-Editor-1739847">duplicate link</a>
</div>
"""


def test_onlinejobs_listing_parser():
    leads = parse_listing(ONLINEJOBS_HTML)
    assert [l.title for l in leads] == ["Video Editor", "Short Form Editor"]
    first = leads[0]
    assert first.url == "https://www.onlinejobs.ph/jobseekers/job/Video-Editor-1739847"
    assert first.posted_at.startswith("2026-12-01") and first.budget == "$800/month"
    assert first.context["job_id"] == "1739847" and first.context["job_type"].lower().startswith("full")
    assert leads[1].budget.startswith("€0.10") and leads[1].context["job_type"] == "Gig"
    assert all(l.email == "" for l in leads)


def test_onlinejobs_detail_extracts_public_email():
    text, email = parse_detail("<main><p>Apply: Hiring@Studio.com now</p></main>")
    assert "Apply" in text and email == "hiring@studio.com"


def test_remotive_parser_filters_non_video_jobs():
    payload = {"jobs": [
        {"title": "Video Editor", "company_name": "Acme", "url": "https://remotive.com/j/1", "description": "<p>Cut videos</p>",
         "candidate_required_location": "Worldwide", "salary": "$2k", "publication_date": "2026-12-01T00:00:00"},
        {"title": "Python Developer", "company_name": "X", "url": "u", "description": "code"},
    ]}
    leads = parse_remotive(payload)
    assert len(leads) == 1 and leads[0].name == "Acme" and leads[0].source == "remotive"
    assert leads[0].location == "Worldwide" and leads[0].posted_at.startswith("2026-12-01")


def test_remoteok_parser_skips_legal_notice():
    payload = [{"legal": "notice"}, {"position": "Video Editor", "company": "Y", "url": "https://remoteok.com/1",
                                      "tags": ["video"], "description": "<p>Edit</p>", "salary_min": 30000,
                                      "salary_max": 50000, "date": "2026-12-01T00:00:00+00:00", "apply_url": "https://a"}]
    leads = parse_remoteok(payload)
    assert len(leads) == 1 and leads[0].budget == "$ 30,000-50,000 /yr"
    assert leads[0].context["apply_url"] == "https://a"


def test_jobicy_and_himalayas_parsers():
    jobicy = parse_jobicy({"jobs": [{"jobTitle": "Video Editor", "companyName": "Z", "url": "https://jobicy.com/1",
                                     "jobGeo": "Anywhere", "jobDescription": "<p>Edit</p>", "pubDate": "2026-12-01 09:00:00"}]})
    assert jobicy[0].location == "Anywhere" and jobicy[0].name == "Z"
    himalayas = parse_himalayas({"jobs": [
        {"title": "Video Editor", "companyName": "H", "applicationLink": "https://himalayas.app/apply/1",
         "description": "<p>Edit</p>", "pubDate": 1764547200, "locationRestrictions": []},
        {"title": "Video Editor", "companyName": "NoLink", "description": "x"},
    ]})
    assert len(himalayas) == 1 and himalayas[0].url == "https://himalayas.app/apply/1" and himalayas[0].location == "Worldwide"


def test_youtube_channel_lead_and_uploads(settings):
    item = {"id": "UC1", "snippet": {"title": "Creator", "customUrl": "@creator", "country": "US",
                                     "description": "Collabs: Collab@creator.com"},
            "statistics": {"subscriberCount": "12000", "videoCount": "90"}}
    recent = iso(now_utc())
    uploads = parse_uploads({"items": [
        {"snippet": {"title": "Video A"}, "contentDetails": {"videoPublishedAt": recent}},
        {"snippet": {"title": "Video B"}, "contentDetails": {"videoPublishedAt": "2020-01-01T00:00:00Z"}},
    ]})
    assert uploads[0] == 1 and uploads[1] == ["Video A", "Video B"]
    lead = build_channel_lead(item, uploads, settings)
    assert lead.email == "collab@creator.com" and lead.url == "https://www.youtube.com/@creator"
    assert lead.context["subs"] == 12000 and lead.context["recent_30d"] == 1


def test_youtube_filters(settings):
    base = {"id": "UC1", "snippet": {"title": "C", "description": "no email here"}, "statistics": {"subscriberCount": "5000"}}
    assert build_channel_lead(base, None, settings) is None  # email required
    relaxed = replace(settings, youtube_require_email=False)
    assert build_channel_lead(base, None, relaxed) is not None
    huge = {**base, "statistics": {"subscriberCount": "9000000"}}
    assert build_channel_lead(huge, None, relaxed) is None
    hidden = {**base, "statistics": {"hiddenSubscriberCount": True}}
    assert build_channel_lead(hidden, None, relaxed) is None


def test_csv_import_flexible_columns(tmp_path):
    path = tmp_path / "linkedin.csv"
    path.write_text(
        "Job Title,Company Name,Job URL,Location,Description,Date Posted\n"
        'Video Editor,Acme,https://linkedin.example/1,Remote,"Contact hiring@acme.com for details",2026-12-01\n'
        ",,,,,\n",
        encoding="utf-8-sig",
    )
    leads = import_csv(path, "linkedin")
    assert len(leads) == 1
    lead = leads[0]
    assert lead.source == "linkedin" and lead.email == "hiring@acme.com" and lead.name == "Acme" and lead.kind == "job"


def test_csv_import_rejects_unknown_columns(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("foo,bar\n1,2\n", encoding="utf-8")
    try:
        import_csv(path)
    except ValueError as exc:
        assert "recognisable" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_csv_inbox_archives_after_commit(settings):
    settings.imports_dir.mkdir(parents=True)
    (settings.imports_dir / "jobs.csv").write_text("title,company\nVideo Editor,Acme\n", encoding="utf-8")
    source = CsvInboxSource(settings)
    assert len(source.fetch()) == 1
    assert (settings.imports_dir / "jobs.csv").exists()
    source.commit()
    assert (settings.imports_dir / "done" / "jobs.csv").exists()


def test_geo_restriction_and_scoring(settings):
    assert is_geo_restricted("USA only") and is_geo_restricted("US, Canada")
    assert not is_geo_restricted("Worldwide") and not is_geo_restricted("") and not is_geo_restricted("APAC")
    assert score_lead(channel_lead(), settings) >= 90
    fresh = job_lead(posted_at=iso(now_utc()))
    restricted = job_lead(posted_at=iso(now_utc()), location="USA only", source="remoteok")
    assert score_lead(fresh, settings) >= 70
    assert score_lead(restricted, settings) < settings.min_score
    assert score_lead(job_lead(title="Account Manager", source="remoteok", posted_at="2020-01-01"), settings) < settings.min_score
