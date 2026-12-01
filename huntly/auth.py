"""Google OAuth2 (Gmail + Sheets) using the installed-app flow."""

from __future__ import annotations

import os
from typing import Any

from huntly.config import Settings
from huntly.errors import ConfigError

SCOPES = [
    "https://www.googleapis.com/auth/gmail.compose",   # create drafts and send
    "https://www.googleapis.com/auth/gmail.readonly",  # detect replies / sent drafts
    "https://www.googleapis.com/auth/spreadsheets",    # the Google Sheets CRM
]

_MISSING = "Google client libraries are not installed. Run: pip install -e ."


def get_credentials(settings: Settings, interactive: bool = True) -> Any:
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError as exc:
        raise ConfigError(_MISSING) from exc

    creds = None
    token_path = settings.token_file
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except (ValueError, OSError):
            creds = None
        if creds is not None and not set(SCOPES) <= set(creds.scopes or []):
            creds = None  # scopes changed: authorise again

    if creds is not None and creds.valid:
        return creds
    if creds is not None and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save(token_path, creds)
            return creds
        except Exception:  # noqa: BLE001 - fall through to a fresh login
            creds = None

    if not interactive:
        raise ConfigError("Not signed in to Google. Run `huntly auth` first.")
    if not settings.credentials_file.exists():
        raise ConfigError(
            f"{settings.credentials_file} not found. Create an OAuth 'Desktop app' client in Google "
            "Cloud Console and download it as credentials.json (see README > Google setup)."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(settings.credentials_file), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent")
    _save(token_path, creds)
    return creds


def _save(path, creds) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def build_service(settings: Settings, name: str, version: str) -> Any:
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise ConfigError(_MISSING) from exc
    return build(name, version, credentials=get_credentials(settings, interactive=False), cache_discovery=False)
