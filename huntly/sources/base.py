"""Base class for lead sources."""

from __future__ import annotations

from huntly.config import Settings
from huntly.models import Lead


class Source:
    """A lead source. Subclasses implement fetch()."""

    name = "base"

    def __init__(self, settings: Settings):
        self.settings = settings

    def fetch(self, limit: int = 50) -> list[Lead]:
        raise NotImplementedError

    def commit(self) -> None:
        """Called after the pipeline has safely stored the leads (e.g. to archive CSV files)."""
