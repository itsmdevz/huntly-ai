"""Shared fixtures and fakes (no network, no Google, no real AI)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from huntly.ai import AIClient, Provider  # noqa: E402
from huntly.config import Settings, get_settings  # noqa: E402
from huntly.gmail import SendResult, ThreadSummary  # noqa: E402
from huntly.models import Lead  # noqa: E402
from huntly.sources.base import Source  # noqa: E402


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    for key in list(__import__("os").environ):
        if key.startswith(("HUNTLY_", "GROQ_", "GEMINI_", "OPENROUTER_", "YOUTUBE_", "GOOGLE_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HUNTLY_HOME", str(tmp_path / ".huntly"))
    monkeypatch.setenv("HUNTLY_IMPORTS_DIR", str(tmp_path / "imports"))
    monkeypatch.setenv("HUNTLY_SENDER_NAME", "Alex Rivera")
    monkeypatch.setenv("HUNTLY_PORTFOLIO_URL", "https://alexedits.example/portfolio")
    monkeypatch.setenv("HUNTLY_EXPERIENCE", "3 years editing for coaches and podcasters")
    monkeypatch.setenv("HUNTLY_AI_PROVIDER", "none")
    monkeypatch.setenv("HUNTLY_SEND_DELAY_SECONDS", "0")
    return get_settings()


class FakeGmail:
    """Records what would have been drafted/sent."""

    def __init__(self):
        self.drafts: list[dict] = []
        self.sent: list[dict] = []
        self.summaries: dict[str, ThreadSummary] = {}
        self.email = "me@gmail.com"

    def create_draft(self, to, subject, body, thread_id=""):
        n = len(self.drafts) + 1
        self.drafts.append({"to": to, "subject": subject, "body": body, "thread_id": thread_id})
        return SendResult(message_id=f"m{n}", thread_id=thread_id or f"t{n}", draft_id=f"d{n}")

    def send(self, to, subject, body, thread_id=""):
        n = len(self.sent) + 1
        self.sent.append({"to": to, "subject": subject, "body": body, "thread_id": thread_id})
        return SendResult(message_id=f"s{n}", thread_id=thread_id or f"st{n}")

    def thread_summary(self, thread_id):
        return self.summaries.get(thread_id, ThreadSummary(exists=False))


class FakeSource(Source):
    name = "fake"

    def __init__(self, settings, leads):
        super().__init__(settings)
        self._leads = leads
        self.committed = False

    def fetch(self, limit=50):
        return list(self._leads)

    def commit(self):
        self.committed = True


class ScriptedProvider(Provider):
    name = "scripted"

    def __init__(self, reply: str):
        self.reply = reply
        self.calls = 0

    def complete(self, system, prompt, max_tokens, temperature):
        self.calls += 1
        return self.reply


def make_ai(reply: str) -> AIClient:
    return AIClient([ScriptedProvider(reply)], min_interval=0)


GOOD_AI_BODY = (
    "Hi there, I came across your channel and noticed your recent video about growing an audience. "
    "I edit long-form YouTube videos and Shorts, and I could take some of the editing work off your plate "
    "so you can spend more time creating. I would be glad to send a free short sample edit of one of your "
    "videos so you can judge the quality before deciding anything. Would that be useful?"
)
GOOD_AI_JSON = json.dumps({"subject": "An idea for your next upload", "body": GOOD_AI_BODY})


def channel_lead(**overrides) -> Lead:
    data = dict(
        source="youtube", kind="channel", name="Creator A", email="biz@creatora.com",
        url="https://www.youtube.com/@creatora", summary="Weekly videos. Business inquiries: biz@creatora.com",
        context={"subs": 20000, "videos": 120, "recent_30d": 5, "recent_titles": ["How I grew to 20k"]},
    )
    data.update(overrides)
    return Lead(**data)


def job_lead(**overrides) -> Lead:
    data = dict(
        source="onlinejobs", kind="job", name="OnlineJobs.ph employer", title="Video Editor",
        url="https://www.onlinejobs.ph/jobseekers/job/Video-Editor-1739847",
        summary="Edit YouTube videos in Premiere Pro. Short-form and long-form.",
        description="Edit YouTube videos in Premiere Pro. Short-form and long-form content with captions.",
    )
    data.update(overrides)
    return Lead(**data)
