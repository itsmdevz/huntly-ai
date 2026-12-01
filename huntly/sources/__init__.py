"""Lead source registry and the `auto` source groups."""

from __future__ import annotations

from huntly.config import Settings
from huntly.errors import ConfigError
from huntly.sources.base import Source
from huntly.sources.csv_import import CsvInboxSource
from huntly.sources.onlinejobs import OnlineJobsSource
from huntly.sources.remote import HimalayasSource, JobicySource, RemoteOKSource, RemotiveSource
from huntly.sources.youtube import YouTubeSource

REGISTRY: dict[str, type[Source]] = {
    "youtube": YouTubeSource,
    "onlinejobs": OnlineJobsSource,
    "remotive": RemotiveSource,
    "remoteok": RemoteOKSource,
    "jobicy": JobicySource,
    "himalayas": HimalayasSource,
    "csv": CsvInboxSource,
}

GROUPS: dict[str, list[str]] = {
    "youtube": ["youtube"],
    "onlinejobs": ["onlinejobs"],
    "remote": ["remotive", "remoteok", "jobicy", "himalayas"],
    # every job board: OnlineJobs.ph + remote APIs + any CSVs waiting in imports/
    "jobs": ["onlinejobs", "remotive", "remoteok", "jobicy", "himalayas", "csv"],
    "all": ["youtube", "onlinejobs", "remotive", "remoteok", "jobicy", "himalayas", "csv"],
}


def build_sources(group: str, settings: Settings) -> list[Source]:
    names = GROUPS.get(group)
    if names is None:
        raise ConfigError(f"Unknown source '{group}'. Choose from: {', '.join(GROUPS)}")
    return [REGISTRY[name](settings) for name in names]
