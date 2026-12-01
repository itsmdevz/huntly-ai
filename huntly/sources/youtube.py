"""YouTube source: finds creator channels that publish regularly and extracts the
business email they have written publicly in their channel description.

Uses the official YouTube Data API v3 (free quota: 10,000 units/day).
  - search.list    = 100 units per call  (capped by HUNTLY_YOUTUBE_MAX_SEARCHES)
  - channels.list  = 1 unit per call (50 channels)
  - playlistItems  = 1 unit per channel
"""

from __future__ import annotations

from typing import Any

from huntly import utils
from huntly.config import Settings, load_state, save_state
from huntly.errors import HttpStatusError, QuotaExceeded, SourceError
from huntly.models import Lead
from huntly.sources.base import Source
from huntly.utils import days_since, extract_emails, iso, parse_date, pick_best_email, truncate

API = "https://www.googleapis.com/youtube/v3"


def parse_uploads(payload: dict[str, Any], now=None) -> tuple[int, list[str], str]:
    """From a playlistItems response -> (uploads in last 30 days, recent titles, latest date)."""
    recent = 0
    titles: list[str] = []
    latest = ""
    for item in payload.get("items", []):
        published = (item.get("contentDetails") or {}).get("videoPublishedAt") or (
            item.get("snippet") or {}
        ).get("publishedAt", "")
        title = (item.get("snippet") or {}).get("title", "")
        if title and title not in ("Private video", "Deleted video") and len(titles) < 3:
            titles.append(title)
        age = days_since(published, now)
        if age is not None and age <= 30:
            recent += 1
        if published and not latest:
            latest = published
    return recent, titles, latest


def build_channel_lead(item: dict[str, Any], uploads: tuple[int, list[str], str] | None,
                       settings: Settings) -> Lead | None:
    """Convert a channels.list item into a Lead, applying the configured filters."""
    snippet = item.get("snippet") or {}
    stats = item.get("statistics") or {}
    if stats.get("hiddenSubscriberCount"):
        return None
    try:
        subs = int(stats.get("subscriberCount", 0))
    except (TypeError, ValueError):
        return None
    if not (settings.youtube_min_subs <= subs <= settings.youtube_max_subs):
        return None

    description = snippet.get("description", "") or ""
    email = pick_best_email(extract_emails(description))
    if settings.youtube_require_email and not email:
        return None

    channel_id = item.get("id", "")
    custom = snippet.get("customUrl", "")
    url = f"https://www.youtube.com/{custom}" if custom.startswith("@") else f"https://www.youtube.com/channel/{channel_id}"
    recent, titles, latest = uploads if uploads else (None, [], "")

    context: dict[str, Any] = {
        "subs": subs,
        "videos": int(stats.get("videoCount", 0) or 0),
        "country": snippet.get("country", ""),
    }
    if recent is not None:
        context["recent_30d"] = recent
        context["recent_titles"] = titles
    return Lead(
        source="youtube",
        kind="channel",
        name=snippet.get("title", "") or channel_id,
        email=email,
        url=url,
        location=snippet.get("country", ""),
        posted_at=latest,
        summary=truncate(description, 300),
        description=description,
        context=context,
        id="",
    )


class YouTubeSource(Source):
    name = "youtube"

    # ---------------------------------------------------------------- api
    def _call(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        params = dict(params, key=self.settings.youtube_api_key)
        try:
            return utils.get_json(f"{API}/{endpoint}", params=params)
        except HttpStatusError as exc:
            body = exc.body.lower()
            if exc.status == 403 and ("quota" in body or "ratelimit" in body):
                raise QuotaExceeded("YouTube API daily quota used up. Try again tomorrow.") from exc
            if exc.status in (400, 403):
                raise SourceError(f"YouTube API rejected the request (check YOUTUBE_API_KEY): {exc}") from exc
            raise

    def _next_queries(self) -> list[str]:
        queries = self.settings.youtube_queries
        count = min(self.settings.youtube_max_searches, len(queries))
        state = load_state(self.settings)
        start = int(state.get("youtube_cursor", 0)) % max(1, len(queries))
        chosen = [queries[(start + i) % len(queries)] for i in range(count)]
        save_state(self.settings, youtube_cursor=(start + count) % len(queries))
        return chosen

    def _search_channels(self, query: str) -> list[str]:
        payload = self._call(
            "search",
            {"part": "snippet", "type": "channel", "q": query, "maxResults": 25},
        )
        return [
            (item.get("id") or {}).get("channelId", "")
            for item in payload.get("items", [])
            if (item.get("id") or {}).get("channelId")
        ]

    def _channel_details(self, ids: list[str]) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for start in range(0, len(ids), 50):
            batch = ids[start:start + 50]
            payload = self._call(
                "channels",
                {"part": "snippet,statistics,contentDetails", "id": ",".join(batch), "maxResults": 50},
            )
            details.extend(payload.get("items", []))
        return details

    def _uploads(self, channel: dict[str, Any]) -> tuple[int, list[str], str] | None:
        playlist = ((channel.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
        if not playlist:
            return None
        try:
            payload = self._call(
                "playlistItems",
                {"part": "snippet,contentDetails", "playlistId": playlist, "maxResults": 10},
            )
        except QuotaExceeded:
            raise
        except Exception:  # noqa: BLE001 - recency is a bonus signal, never fatal
            return None
        return parse_uploads(payload)

    # -------------------------------------------------------------- fetch
    def fetch(self, limit: int = 50) -> list[Lead]:
        if not self.settings.youtube_api_key:
            raise SourceError("YOUTUBE_API_KEY is not set (free key: Google Cloud Console > YouTube Data API v3).")

        channel_ids: list[str] = []
        quota_hit = False
        for query in self._next_queries():
            try:
                for cid in self._search_channels(query):
                    if cid not in channel_ids:
                        channel_ids.append(cid)
            except QuotaExceeded:
                quota_hit = True
                break
        if not channel_ids:
            if quota_hit:
                raise QuotaExceeded("YouTube API daily quota used up. Try again tomorrow.")
            return []

        leads: list[Lead] = []
        for channel in self._channel_details(channel_ids):
            # cheap pre-filter first so we only spend quota on promising channels
            pre = build_channel_lead(channel, None, self.settings)
            if pre is None:
                continue
            try:
                uploads = self._uploads(channel)
            except QuotaExceeded:
                uploads = None
            lead = build_channel_lead(channel, uploads, self.settings)
            if lead:
                leads.append(lead)
            if len(leads) >= limit:
                break
        return leads
