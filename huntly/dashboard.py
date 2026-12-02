"""Huntly AI web dashboard (standard library only: no extra packages needed).

Start it with:   python -m huntly.dashboard
Phone access:    python -m huntly.dashboard --lan      (password from HUNTLY_DASHBOARD_PASSWORD in .env)
Preview only:    python -m huntly.dashboard --demo

Security model
--------------
* Binds to 127.0.0.1 unless ``--lan`` is given; ``--lan`` refuses to start without a password (8+ chars).
* Localhost mode rejects unexpected ``Host`` headers (DNS-rebinding protection).
* Every POST must be ``application/json`` and same-origin (CSRF protection: browsers attach Basic-auth
  credentials automatically, so the Origin / Sec-Fetch-Site check is what stops other websites).
* Wrong passwords are throttled per client address.
* Strict CSP (no inline script/style; the only third party is Google Fonts for typography), nosniff, no framing, no referrer.
* Internal errors never reach the browser; messages are scrubbed of API keys.
* The UI is built with DOM APIs (never ``innerHTML`` with data) and only ``http(s)`` links are rendered.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import hmac
import json
import logging
import os
import secrets
import socket
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from huntly import analytics, pipeline
from huntly.ai import AIClient
from huntly.config import get_settings
from huntly.demo import demo_leads
from huntly.errors import HuntlyError
from huntly.models import Lead, Status
from huntly.sheets import MemoryCRM, SheetsCRM
from huntly.sources import GROUPS
from huntly.utils import redact

log = logging.getLogger("huntly.dashboard")

LOCK = threading.RLock()  # Google API clients are not thread-safe: one operation at a time
RUN_LOCK = threading.Lock()  # guards RUN only (never held while doing slow work)
RUN: dict = {"running": False, "log": "", "report": None, "error": ""}
STATE: dict = {"crm": None, "demo": False, "snapshot": None, "lan": False, "sessions": {}}

WEB_DIR = Path(__file__).parent / "web"
STATIC = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/app.css": ("app.css", "text/css"),
    "/app.js": ("app.js", "application/javascript"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}

MAX_BODY = 64 * 1024
MAX_MARK_IDS = 500
MIN_PASSWORD = 8
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
FAIL_LIMIT, FAIL_WINDOW, FAIL_LOCK = 5, 300.0, 60.0  # 5 bad passwords in 5 min -> 60 s lock-out

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; img-src 'self' data:; "
    "font-src https://fonts.gstatic.com; "
    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cache-Control": "no-store",
}

LEAD_FIELDS = ["id", "status", "score", "source", "kind", "name", "contact_name", "email", "title", "url",
               "location", "budget", "posted_at", "summary", "subject", "message", "notes", "created_at",
               "first_sent_at", "last_sent_at"]


# ------------------------------------------------------------------ data


def safe_url(value: str) -> str:
    """Only http(s) links may reach the browser (blocks javascript:, data:, vbscript: ...)."""
    value = (value or "").strip()
    return value if urlsplit(value).scheme.lower() in ("http", "https") and len(value) < 2048 else ""


def _demo_crm() -> MemoryCRM:
    return MemoryCRM(demo_leads())


def get_crm():
    if STATE["crm"] is None:
        STATE["crm"] = _demo_crm() if STATE["demo"] else SheetsCRM(get_settings())
    return STATE["crm"]


def lead_dict(lead: Lead) -> dict:
    data = {k: getattr(lead, k, "") for k in LEAD_FIELDS}
    data["url"] = safe_url(data["url"])
    return data


def _build_leads_payload(leads: list[Lead], crm) -> dict:
    counts: dict[str, int] = {}
    for lead in leads:
        counts[lead.status] = counts.get(lead.status, 0) + 1
    daily_limit = 0 if STATE["demo"] else get_settings().daily_limit
    return {
        "leads": [lead_dict(l) for l in sorted(leads, key=lambda l: l.score, reverse=True)],
        "counts": counts,
        "statuses": Status.ALL,
        "sheet_url": safe_url(getattr(crm, "url", "")),
        "demo": STATE["demo"],
        "daily_limit": daily_limit,
        "analytics": analytics.summarize(leads, daily_limit=daily_limit),
        "stale": False,
    }


def api_leads() -> dict:
    """Leads + analytics. While a run holds the Google client, serve the last snapshot instead of hanging."""
    if not LOCK.acquire(timeout=0.5):
        snap = STATE.get("snapshot")
        if snap is not None:
            return dict(snap, stale=True)
        if not LOCK.acquire(timeout=30):
            raise HuntlyError("Abala pa ang Huntly sa pagtakbo. Subukan ulit mamaya.")
    try:
        crm = get_crm()
        payload = _build_leads_payload(crm.load(), crm)
    finally:
        LOCK.release()
    STATE["snapshot"] = payload
    return payload


def api_analytics() -> dict:
    return api_leads()["analytics"]


def api_mark(ids: list, status: str) -> dict:
    if status not in Status.ALL:
        raise HuntlyError("Unknown status.")
    if not ids or len(ids) > MAX_MARK_IDS or not all(isinstance(i, str) and 0 < len(i) <= 64 for i in ids):
        raise HuntlyError("Invalid lead ids.")
    if not LOCK.acquire(timeout=10):
        raise HuntlyError("Abala pa ang Huntly sa pagtakbo. Subukan ulit mamaya.")
    try:
        crm = get_crm()
        wanted = set(ids)
        picked = [l for l in crm.load() if l.id in wanted]
        for lead in picked:
            lead.status = status
        crm.update(picked)
    finally:
        LOCK.release()
    STATE["snapshot"] = None
    return {"updated": len(picked)}


def _set_run(**fields) -> None:
    with RUN_LOCK:
        RUN.update(fields)


def run_snapshot() -> dict:
    with RUN_LOCK:
        return dict(RUN)


def _run_worker(kind: str, opts: dict) -> None:
    try:
        with LOCK:
            settings = dataclasses.replace(get_settings(), mode="draft")  # dashboard never sends emails by itself
            dry = bool(opts.get("dry_run")) or STATE["demo"]
            ai = AIClient.from_settings(settings)
            if dry:
                crm, gmail = MemoryCRM(), None
            else:
                from huntly.gmail import GmailClient
                crm, gmail = get_crm(), GmailClient(settings)
            if kind == "sync":
                report = pipeline.run_sync_and_followups(settings, crm, gmail, ai, dry_run=dry)
            else:
                report = pipeline.run_auto(settings, opts["source"], crm, gmail, ai, limit=opts["limit"],
                                           dry_run=dry, do_followups=opts["followups"])
        STATE["snapshot"] = None
        _set_run(report={
            "dry_run": dry, "fetched": report.fetched, "duplicates": report.duplicates, "low_score": report.low_score,
            "suppressed": report.suppressed, "drafted": report.drafted, "apply_ready": report.apply_ready,
            "queued": report.queued, "synced": report.synced, "replies": report.replies,
            "followups_drafted": report.followups_drafted, "source_counts": report.source_counts,
            "errors": [redact(e) for e in report.errors], "leads": [lead_dict(l) for l in report.leads],
        }, log="Tapos na.")
    except Exception as exc:  # noqa: BLE001
        log.exception("run failed")
        _set_run(error=redact(exc)[:300] or "May error.", log="May error.")
    finally:
        _set_run(running=False)


def _clean_run_options(body: dict) -> dict:
    source = str(body.get("source") or "all")
    if source not in GROUPS:
        raise HuntlyError("Unknown source.")
    try:
        limit = max(1, min(int(body.get("limit") or 25), 100))
    except (TypeError, ValueError):
        raise HuntlyError("Invalid limit.") from None
    return {"source": source, "limit": limit, "dry_run": bool(body.get("dry_run")),
            "followups": bool(body.get("followups", True))}


def api_run(kind: str, body: dict) -> dict:
    opts = _clean_run_options(body)
    with RUN_LOCK:
        if RUN["running"]:
            return {"started": False, "message": "May tumatakbo pa."}
        RUN.update(running=True, log="Tumatakbo... (1-3 minuto)", report=None, error="")
    threading.Thread(target=_run_worker, args=(kind, opts), daemon=True).start()
    return {"started": True}


# ------------------------------------------------------------------ http


class Throttle:
    """Per-client lock-out after repeated wrong passwords."""

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._locked: dict[str, float] = {}
        self._mutex = threading.Lock()

    def blocked(self, client: str) -> float:
        with self._mutex:
            until = self._locked.get(client, 0.0)
            return max(0.0, until - time.monotonic())

    def failed(self, client: str) -> None:
        now = time.monotonic()
        with self._mutex:
            recent = [t for t in self._fails.get(client, []) if now - t < FAIL_WINDOW] + [now]
            self._fails[client] = recent
            if len(recent) >= FAIL_LIMIT:
                self._locked[client] = now + FAIL_LOCK
                self._fails[client] = []

    def ok(self, client: str) -> None:
        with self._mutex:
            self._fails.pop(client, None)


THROTTLE = Throttle()


class Handler(BaseHTTPRequestHandler):
    password = ""
    server_version = "Huntly"
    sys_version = ""

    def log_message(self, *args) -> None:  # keep the terminal quiet
        pass

    # -- helpers ----------------------------------------------------
    def _client(self) -> str:
        return self.client_address[0]

    def _host_name(self) -> str:
        host = (self.headers.get("Host") or "").strip().lower()
        if host.startswith("["):  # [::1]:8501
            return host[1:].split("]")[0]
        return host.rsplit(":", 1)[0] if host.count(":") == 1 else host

    def _host_ok(self) -> bool:
        return STATE["lan"] or self._host_name() in LOCAL_HOSTS

    def _same_origin(self) -> bool:
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            return False
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        return urlsplit(origin).netloc.lower() == host and bool(host)

    def _authorized(self) -> bool:
        if not self.password:
            return True
        # Browser login uses an HttpOnly, SameSite cookie. Basic auth remains available
        # for backwards-compatible local/LAN use.
        cookie = self.headers.get("Cookie", "")
        token = next((part.split("=", 1)[1] for part in cookie.split("; ")
                      if part.startswith("huntly_session=")), "")
        expiry = STATE.get("sessions", {}).get(token, 0)
        if token and expiry > time.time():
            return True
        if token:
            STATE.get("sessions", {}).pop(token, None)
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            given = base64.b64decode(header[6:]).decode("utf-8").partition(":")[2]
        except Exception:  # noqa: BLE001
            return False
        return hmac.compare_digest(given.encode("utf-8"), self.password.encode("utf-8"))

    def _headers(self, code: int, ctype: str, length: int) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        if ctype.startswith(("text/", "application/json", "application/javascript")):
            ctype += "; charset=utf-8"
        self._headers(code, ctype, len(body))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _error(self, code: int, message: str) -> None:
        self._json({"error": message}, code)

    def _guard(self) -> bool:
        if not self._host_ok():
            self._error(421, "Invalid host.")
            return False
        wait = THROTTLE.blocked(self._client())
        if wait > 0:
            self.send_response(429)
            self.send_header("Retry-After", str(int(wait) + 1))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        if self._authorized():
            THROTTLE.ok(self._client())
            return True
        if self.headers.get("Authorization"):
            THROTTLE.failed(self._client())
        self._error(401, "Login required.")
        return False

    # -- verbs ------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        # The shell and static assets must load before the user can sign in.
        if path not in STATIC and not self._guard():
            return
        if path in STATIC and not self._host_ok():
            self._error(421, "Invalid host.")
            return
        try:
            if path in STATIC:
                name, ctype = STATIC[path]
                self._send(200, (WEB_DIR / name).read_bytes(), ctype)
            elif path == "/api/leads":
                self._json(api_leads())
            elif path == "/api/analytics":
                self._json(api_analytics())
            elif path == "/api/run/status":
                self._json(run_snapshot())
            else:
                self._error(404, "Not found.")
        except HuntlyError as exc:
            self._error(503, redact(exc))
        except Exception:  # noqa: BLE001
            log.exception("GET %s failed", path)
            self._error(500, "Internal error. Check the terminal window running the dashboard.")

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if not self._host_ok():
            self._error(421, "Invalid host.")
            return
        if path != "/api/login" and not self._guard():
            return
        try:
            if not self._same_origin():
                return self._error(403, "Cross-site request blocked.")
            if not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
                return self._error(415, "Content-Type must be application/json.")
            try:
                size = int(self.headers.get("Content-Length") or "")
            except ValueError:
                return self._error(411, "Content-Length required.")
            if size < 0 or size > MAX_BODY:
                return self._error(413, "Request too large.")
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                return self._error(400, "Invalid JSON.")
            if not isinstance(body, dict):
                return self._error(400, "JSON object expected.")
            if path == "/api/login":
                wait = THROTTLE.blocked(self._client())
                if wait > 0:
                    return self._json({"error": "Too many attempts. Please wait before trying again."}, 429)
                if not self.password:
                    return self._json({"ok": True})
                given = str(body.get("password") or "")
                if not hmac.compare_digest(given.encode("utf-8"), self.password.encode("utf-8")):
                    THROTTLE.failed(self._client())
                    return self._error(401, "Incorrect password. Please try again.")
                THROTTLE.ok(self._client())
                token = secrets.token_urlsafe(32)
                STATE.setdefault("sessions", {})[token] = time.time() + 12 * 60 * 60
                secure = "; Secure" if (self.headers.get("X-Forwarded-Proto", "").lower() == "https") else ""
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", f"huntly_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200{secure}")
                self.send_header("Content-Length", str(len(b'{"ok":true}')))
                for key, value in SECURITY_HEADERS.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                return
            elif path == "/api/logout":
                cookie = self.headers.get("Cookie", "")
                token = next((part.split("=", 1)[1] for part in cookie.split("; ")
                              if part.startswith("huntly_session=")), "")
                STATE.get("sessions", {}).pop(token, None)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", "huntly_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
                self.send_header("Content-Length", str(len(b'{"ok":true}')))
                for key, value in SECURITY_HEADERS.items():
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
                return
            elif path == "/api/mark":
                ids = body.get("ids")
                self._json(api_mark(ids if isinstance(ids, list) else [], str(body.get("status", ""))))
            elif path == "/api/run":
                self._json(api_run("auto", body))
            elif path == "/api/sync":
                self._json(api_run("sync", body))
            else:
                self._error(404, "Not found.")
        except HuntlyError as exc:
            self._error(400, redact(exc))
        except Exception:  # noqa: BLE001
            log.exception("POST %s failed", path)
            self._error(500, "Internal error. Check the terminal window running the dashboard.")


def _lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "IP-NG-COMPUTER-MO"


def build_server(host: str, port: int, password: str = "", lan: bool = False, demo: bool = False) -> ThreadingHTTPServer:
    """Create (but do not start) the server. Used by main() and by the tests."""
    if lan and len(password) < MIN_PASSWORD:
        raise SystemExit(f"Kailangan ng password na at least {MIN_PASSWORD} characters para sa --lan "
                         "(ilagay sa .env: HUNTLY_DASHBOARD_PASSWORD=...).")
    STATE.update(demo=demo, lan=lan, crm=None, snapshot=None, sessions={})
    Handler.password = password
    return ThreadingHTTPServer((host, port), Handler)


def _restore_hosted_google_auth() -> None:
    """Materialize Google OAuth JSON supplied as base64 environment secrets by the host."""
    import binascii
    import base64 as _base64

    settings = get_settings()
    for env_name, path in (
        ("HUNTLY_GOOGLE_CREDENTIALS_B64", settings.credentials_file),
        ("HUNTLY_GOOGLE_TOKEN_B64", settings.token_file),
    ):
        value = os.environ.get(env_name, "").strip()
        if not value:
            continue
        try:
            raw = _base64.b64decode(value, validate=True)
            json.loads(raw.decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError, ValueError):
            raise SystemExit(f"{env_name} must be base64-encoded valid JSON.") from None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Huntly AI dashboard")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8501")))
    parser.add_argument("--lan", action="store_true", help="Allow phones on the same WiFi (needs a password).")
    parser.add_argument("--password", default="",
                        help="Prefer HUNTLY_DASHBOARD_PASSWORD in .env: command-line arguments are visible to other programs.")
    parser.add_argument("--demo", action="store_true", help="Sample data only; nothing touches Google.")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    password = args.password or os.environ.get("HUNTLY_DASHBOARD_PASSWORD", "")
    _restore_hosted_google_auth()
    server = build_server("0.0.0.0" if args.lan else "127.0.0.1", args.port, password, args.lan, args.demo)
    print(f"\nHuntly AI dashboard: http://localhost:{args.port}")
    if args.lan:
        print(f"Sa phone (iisang WiFi): http://{_lan_ip()}:{args.port}  (username: kahit ano, password: ang itinakda mo)")
        print("Paalala: HTTP lang ito (walang encryption). Gamitin lang sa pinagkakatiwalaang WiFi sa bahay.")
    print("Ctrl+C para itigil.\n")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(f"http://localhost:{args.port}")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
