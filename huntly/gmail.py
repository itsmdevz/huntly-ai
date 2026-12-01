"""Gmail API wrapper: drafts, sending, and thread inspection (reply / sent detection)."""

from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any

from huntly.auth import build_service
from huntly.config import Settings
from huntly.errors import HuntlyError


@dataclass
class SendResult:
    message_id: str = ""
    thread_id: str = ""
    draft_id: str = ""


@dataclass
class ThreadSummary:
    exists: bool = True
    sent_at: list[datetime] = field(default_factory=list)
    has_draft: bool = False
    replies: list[str] = field(default_factory=list)  # snippets of messages from other people
    bounced: bool = False


def build_raw_message(to: str, subject: str, body: str, in_reply_to: str = "", references: str = "") -> str:
    message = EmailMessage()
    message["To"] = to
    message["Subject"] = subject
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
        message["References"] = references or in_reply_to
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


def summarize_thread(thread: dict[str, Any], my_email: str) -> ThreadSummary:
    """Pure function: turn a Gmail `threads.get` payload into a ThreadSummary."""
    summary = ThreadSummary()
    me = (my_email or "").lower()
    for message in thread.get("messages", []):
        labels = set(message.get("labelIds", []))
        headers = {h.get("name", "").lower(): h.get("value", "") for h in (message.get("payload") or {}).get("headers", [])}
        if "DRAFT" in labels:
            summary.has_draft = True
            continue
        if "SENT" in labels:
            try:
                millis = int(message.get("internalDate", 0))
                summary.sent_at.append(datetime.fromtimestamp(millis / 1000.0, tz=timezone.utc))
            except (TypeError, ValueError):
                summary.sent_at.append(datetime.now(timezone.utc))
            continue
        sender = headers.get("from", "").lower()
        if "mailer-daemon" in sender or "postmaster" in sender:
            summary.bounced = True
        elif me and me not in sender:
            summary.replies.append(message.get("snippet", ""))
    summary.sent_at.sort()
    return summary


class GmailClient:
    def __init__(self, settings: Settings, service: Any = None):
        self.settings = settings
        self._service = service
        self._email = ""

    # ----------------------------------------------------------- plumbing
    @property
    def service(self) -> Any:
        if self._service is None:
            self._service = build_service(self.settings, "gmail", "v1")
        return self._service

    @property
    def email(self) -> str:
        if not self._email:
            profile = self._execute(self.service.users().getProfile(userId="me"))
            self._email = profile.get("emailAddress", "")
        return self._email

    @staticmethod
    def _execute(request: Any, retries: int = 3) -> Any:
        delay = 2.0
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
        raise HuntlyError("Gmail request failed")  # pragma: no cover

    # ------------------------------------------------------------ actions
    def _reply_headers(self, thread_id: str) -> tuple[str, str]:
        """Message-ID of the last sent message in a thread, for proper reply threading."""
        thread = self._execute(
            self.service.users().threads().get(
                userId="me", id=thread_id, format="metadata", metadataHeaders=["Message-ID", "Message-Id"]
            )
        )
        last = ""
        for message in thread.get("messages", []):
            if "DRAFT" in message.get("labelIds", []):
                continue
            for header in (message.get("payload") or {}).get("headers", []):
                if header.get("name", "").lower() == "message-id":
                    last = header.get("value", "")
        return last, last

    def create_draft(self, to: str, subject: str, body: str, thread_id: str = "") -> SendResult:
        reply_to, refs = self._reply_headers(thread_id) if thread_id else ("", "")
        message: dict[str, Any] = {"raw": build_raw_message(to, subject, body, reply_to, refs)}
        if thread_id:
            message["threadId"] = thread_id
        draft = self._execute(self.service.users().drafts().create(userId="me", body={"message": message}))
        msg = draft.get("message", {})
        return SendResult(message_id=msg.get("id", ""), thread_id=msg.get("threadId", thread_id), draft_id=draft.get("id", ""))

    def send(self, to: str, subject: str, body: str, thread_id: str = "") -> SendResult:
        reply_to, refs = self._reply_headers(thread_id) if thread_id else ("", "")
        payload: dict[str, Any] = {"raw": build_raw_message(to, subject, body, reply_to, refs)}
        if thread_id:
            payload["threadId"] = thread_id
        sent = self._execute(self.service.users().messages().send(userId="me", body=payload))
        return SendResult(message_id=sent.get("id", ""), thread_id=sent.get("threadId", thread_id))

    def thread_summary(self, thread_id: str) -> ThreadSummary:
        try:
            thread = self._execute(
                self.service.users().threads().get(
                    userId="me", id=thread_id, format="metadata", metadataHeaders=["From", "Subject"]
                )
            )
        except Exception as exc:  # noqa: BLE001
            if getattr(getattr(exc, "resp", None), "status", None) == 404:
                return ThreadSummary(exists=False)
            raise
        return summarize_thread(thread, self.email)
