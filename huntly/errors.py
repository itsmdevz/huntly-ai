"""Exception types used across Huntly AI."""

from __future__ import annotations


class HuntlyError(Exception):
    """Base error. The CLI prints these as friendly messages (no traceback)."""


class ConfigError(HuntlyError):
    """Missing or invalid configuration."""


class SourceError(HuntlyError):
    """A lead source could not be fetched or parsed."""


class QuotaExceeded(SourceError):
    """An API quota (for example YouTube Data API) has been used up."""


class HttpStatusError(HuntlyError):
    """An HTTP request returned a non-success status code."""

    def __init__(self, status: int, url: str, body: str = ""):
        from huntly.utils import redact  # local import: utils imports this module

        super().__init__(redact(f"HTTP {status} for {url}: {body[:200]}"))
        self.status = status
        self.url = url
        self.body = body
