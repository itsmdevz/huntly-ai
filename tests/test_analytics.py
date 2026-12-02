from datetime import datetime, timezone

from huntly import analytics
from huntly.demo import demo_leads
from huntly.models import Lead, Status

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def mk(status, source="youtube", score=70, created="2026-12-01T10:00:00Z", **kw):
    return Lead(source=source, kind="channel", name=f"{source}-{status}-{score}-{kw.get('email', '')}", status=status,
                score=score, created_at=created, **kw)


def test_empty_pipeline_is_safe():
    data = analytics.summarize([], now=NOW)
    assert data["totals"]["leads"] == 0
    assert data["totals"]["reply_rate"] == 0.0
    assert [s["count"] for s in data["funnel"]] == [0] * 6
    assert len(data["activity"]) == 30


def test_funnel_is_cumulative_and_ignores_skipped():
    leads = [mk(Status.NEW, score=1), mk(Status.DRAFTED, score=2), mk(Status.SENT, score=3), mk(Status.REPLIED, score=4),
             mk(Status.MEETING, score=5), mk(Status.WON, score=6), mk(Status.SKIPPED, score=7), mk(Status.DISCARDED, score=8)]
    counts = {s["stage"]: s["count"] for s in analytics.funnel(leads)}
    assert counts == {"Found": 6, "Prepared": 5, "Contacted": 4, "Replied": 3, "Meeting": 2, "Won": 1}
    counts_only = [s["count"] for s in analytics.funnel(leads)]
    assert counts_only == sorted(counts_only, reverse=True)


def test_reply_rate_and_totals():
    leads = [mk(Status.SENT, score=1), mk(Status.SENT, score=2), mk(Status.F1_SENT, score=3), mk(Status.REPLIED, score=4)]
    t = analytics.summarize(leads, now=NOW)["totals"]
    assert t["contacted"] == 4 and t["replied"] == 1 and t["reply_rate"] == 0.25
    assert t["avg_score"] == 2.5


def test_by_source_sorted_by_replies():
    leads = [mk(Status.REPLIED, "a", 1), mk(Status.SENT, "a", 2), mk(Status.SENT, "b", 3), mk(Status.SENT, "b", 4), mk(Status.APPLIED, "c", 5)]
    rows = analytics.by_source(leads)
    assert rows[0]["source"] == "a" and rows[0]["reply_rate"] == 0.5
    assert {r["source"]: r["leads"] for r in rows} == {"a": 2, "b": 2, "c": 1}


def test_score_buckets_cover_every_lead_and_clamp():
    leads = [mk(Status.SENT, score=s) for s in (0, 49, 50, 99, 100, 150)]
    dist = analytics.score_distribution(leads)
    assert sum(b["leads"] for b in dist) == 6
    assert dist[-1]["leads"] == 3  # 99, 100, and 150 (clamped)


def test_activity_zero_fills_and_counts_by_day():
    leads = [mk(Status.NEW, created="2026-12-02T01:00:00Z", score=1), mk(Status.NEW, created="2026-12-02T09:00:00Z", score=2),
             mk(Status.NEW, created="2025-01-01T00:00:00Z", score=3)]
    series = analytics.activity(leads, 5, NOW)
    assert [d["date"] for d in series] == ["2026-11-28", "2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"]
    assert [d["leads"] for d in series] == [0, 0, 0, 0, 2]


def test_next_actions_flags_stale_sends():
    old = mk(Status.SENT, score=9, last_sent_at="2026-11-10T00:00:00Z")
    fresh = mk(Status.SENT, score=8, last_sent_at="2026-12-01T00:00:00Z")
    acts = analytics.next_actions([old, fresh, mk(Status.REPLIED, score=7), mk(Status.APPLY_READY, score=6), mk(Status.F1_DRAFTED, score=5)], NOW)
    assert acts["stale"]["ids"] == [old.id]
    assert acts["replies"]["count"] == acts["apply"]["count"] == acts["drafts"]["count"] == 1


def test_demo_data_covers_all_dashboard_states():
    data = analytics.summarize(demo_leads(NOW), now=NOW)
    assert data["totals"]["leads"] > 30
    assert all(data["next_actions"][k]["count"] > 0 for k in ("replies", "drafts", "apply", "stale"))
    assert data["funnel"][-1]["count"] >= 1
