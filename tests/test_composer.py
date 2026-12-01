from huntly.composer import (OPT_OUT, compose_application, compose_email, compose_followup, matched_requirements,
                             parse_ai_json, valid_ai_output)

from conftest import GOOD_AI_BODY, GOOD_AI_JSON, channel_lead, job_lead, make_ai


def test_template_channel_email_is_complete_and_honest(settings):
    subject, body = compose_email(channel_lead(), settings, None)
    assert "Creator A" in subject
    assert "How I grew to 20k" in body  # real recent-video hook
    assert "Alex Rivera" in body and "alexedits.example/portfolio" in body
    assert body.rstrip().endswith(OPT_OUT)
    assert "[" not in body and "{" not in body


def test_ai_output_is_used_but_signature_is_added_by_code(settings):
    ai = make_ai(GOOD_AI_JSON)
    subject, body = compose_email(channel_lead(), settings, ai)
    assert subject == "An idea for your next upload"
    assert GOOD_AI_BODY in body
    assert body.count("Alex Rivera") == 1 and OPT_OUT in body


def test_bad_ai_output_falls_back_to_template(settings):
    for reply in ("not json at all", '{"subject": "x", "body": "too short"}',
                  '{"subject": "Hi", "body": "' + "word " * 60 + 'visit https://evil.example now"}'):
        subject, body = compose_email(channel_lead(), settings, make_ai(reply))
        assert "https://evil.example" not in body
        assert "I came across Creator A" in body


def test_ai_signoff_is_stripped():
    parsed = parse_ai_json('```json\n{"subject": "s", "body": "Hello there.\\n\\nBest,\\nSomeone Else"}\n```')
    assert parsed == ("s", "Hello there.")


def test_validation_rules():
    assert valid_ai_output("Subject", GOOD_AI_BODY)
    assert not valid_ai_output("", GOOD_AI_BODY)
    assert not valid_ai_output("S", "Hi [Name], " + GOOD_AI_BODY)
    assert not valid_ai_output("S", "short body")


def test_application_message_for_job_without_email(settings):
    subject, message = compose_application(job_lead(), settings, None)
    assert subject == "Application: Video Editor"
    assert "Premiere Pro" in message  # skill in posting AND in the sender's own profile
    assert "alexedits.example/portfolio" in message and "Alex Rivera" in message
    assert OPT_OUT not in message  # pasted into a job platform, not a cold email


def test_requirements_never_overclaim(settings):
    assert matched_requirements("Needs Premiere, After Effects and DaVinci", settings) == [
        "Premiere Pro", "After Effects", "DaVinci Resolve"]
    assert matched_requirements("Needs Final Cut Pro and CapCut", settings) == []


def test_job_email_template(settings):
    lead = job_lead(name="Acme Media", email="jobs@acme.com")
    subject, body = compose_email(lead, settings, None)
    assert "Acme Media" in body and "Video Editor" in subject and OPT_OUT in body


def test_followup_templates(settings):
    lead = channel_lead(message="original email")
    day3 = compose_followup(lead, 1, settings, None)
    day7 = compose_followup(lead, 2, settings, None)
    assert "floating this back" in day3 and "Last note" in day7
    assert all(OPT_OUT in text and "Alex Rivera" in text for text in (day3, day7))
