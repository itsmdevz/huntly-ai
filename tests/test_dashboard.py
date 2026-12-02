"""Security and API behaviour of the dashboard server (real HTTP on a random local port, demo data only)."""

import base64
import http.client
import json
import threading

import pytest

from huntly import dashboard
from huntly.utils import redact


@pytest.fixture
def server(monkeypatch):
    dashboard.THROTTLE = dashboard.Throttle()
    started = []

    def start(password="", lan=False):
        srv = dashboard.build_server("127.0.0.1", 0, password=password, lan=lan, demo=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return srv.server_address[1]

    yield start
    for srv in started:
        srv.shutdown()
        srv.server_close()
    dashboard.Handler.password = ""
    dashboard.STATE.update(demo=False, lan=False, crm=None, snapshot=None)


def call(port, method="GET", path="/", body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    raw = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if raw is not None:
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=raw, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, dict(resp.getheaders()), data


def test_pages_and_security_headers(server):
    port = server()
    for path, kind in (("/", "text/html"), ("/app.js", "application/javascript"), ("/app.css", "text/css")):
        status, headers, _ = call(port, path=path)
        assert status == 200 and headers["Content-Type"].startswith(kind)
        assert "script-src 'self'" in headers["Content-Security-Policy"]
        assert headers["X-Content-Type-Options"] == "nosniff" and headers["X-Frame-Options"] == "DENY"
        assert headers["Cache-Control"] == "no-store"
    assert call(port, path="/../config.py")[0] == 404
    assert call(port, path="/huntly/dashboard.py")[0] == 404


def test_page_has_no_inline_script_or_style():
    html = (dashboard.WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert "<script>" not in html and "style=" not in html and "<style" not in html
    assert "innerHTML" not in (dashboard.WEB_DIR / "app.js").read_text(encoding="utf-8").replace("// ", "").split("'use strict'")[1]


def test_leads_and_analytics_api(server):
    port = server()
    status, _, data = call(port, path="/api/leads")
    payload = json.loads(data)
    assert status == 200 and payload["demo"] is True and payload["leads"]
    assert payload["analytics"]["totals"]["leads"] > 0
    assert json.loads(call(port, path="/api/analytics")[2])["funnel"]


def test_rejects_foreign_host_in_local_mode(server):
    port = server()
    status, _, _ = call(port, path="/api/leads", headers={"Host": "evil.example"})
    assert status == 421


def test_post_blocks_cross_site_and_wrong_content_type(server):
    port = server()
    body = {"ids": ["x"], "status": "lost"}
    assert call(port, "POST", "/api/mark", body, {"Origin": "http://evil.example"})[0] == 403
    assert call(port, "POST", "/api/mark", body, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert call(port, "POST", "/api/mark", body, {"Content-Type": "text/plain"})[0] == 415
    assert call(port, "POST", "/api/mark", body, {"Origin": f"http://127.0.0.1:{port}"})[0] == 200


def test_post_body_limits_and_bad_json(server):
    port = server()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/api/mark", body=b"x" * (dashboard.MAX_BODY + 1), headers={"Content-Type": "application/json"})
    assert conn.getresponse().status == 413
    conn.close()
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("POST", "/api/mark", body=b"{nope", headers={"Content-Type": "application/json"})
    assert conn.getresponse().status == 400
    conn.close()


def test_mark_validates_input_and_updates(server):
    port = server()
    leads = json.loads(call(port, path="/api/leads")[2])["leads"]
    target = leads[0]["id"]
    assert call(port, "POST", "/api/mark", {"ids": [target], "status": "hacked"})[0] == 400
    assert call(port, "POST", "/api/mark", {"ids": [], "status": "won"})[0] == 400
    assert call(port, "POST", "/api/mark", {"ids": [1], "status": "won"})[0] == 400
    assert call(port, "POST", "/api/mark", {"ids": ["a"] * 501, "status": "won"})[0] == 400
    status, _, data = call(port, "POST", "/api/mark", {"ids": [target], "status": "won"})
    assert status == 200 and json.loads(data)["updated"] == 1
    after = {l["id"]: l for l in json.loads(call(port, path="/api/leads")[2])["leads"]}
    assert after[target]["status"] == "won"


def test_run_rejects_unknown_source_and_bad_limit(server):
    port = server()
    assert call(port, "POST", "/api/run", {"source": "../../etc/passwd"})[0] == 400
    assert call(port, "POST", "/api/run", {"source": "all", "limit": "abc"})[0] == 400


def test_password_required_and_throttled(server):
    port = server(password="correct-horse")
    assert call(port, path="/api/leads")[0] == 401
    good = {"Authorization": "Basic " + base64.b64encode(b"me:correct-horse").decode()}
    assert call(port, path="/api/leads", headers=good)[0] == 200
    bad = {"Authorization": "Basic " + base64.b64encode(b"me:wrong").decode()}
    codes = [call(port, path="/api/leads", headers=bad)[0] for _ in range(dashboard.FAIL_LIMIT)]
    assert codes == [401] * dashboard.FAIL_LIMIT
    assert call(port, path="/api/leads", headers=good)[0] == 429  # locked out, even with the right password


def test_lan_mode_needs_a_real_password():
    with pytest.raises(SystemExit):
        dashboard.build_server("127.0.0.1", 0, password="short", lan=True, demo=True)
    with pytest.raises(SystemExit):
        dashboard.build_server("127.0.0.1", 0, password="", lan=True, demo=True)


def test_safe_url_blocks_script_schemes():
    assert dashboard.safe_url("https://example.com/a") == "https://example.com/a"
    for bad in ("javascript:alert(1)", " JaVaScRiPt:alert(1)", "data:text/html,<script>", "vbscript:x", "//evil.com", ""):
        assert dashboard.safe_url(bad) == ""


def test_lead_dict_sanitises_url():
    from huntly.models import Lead
    lead = Lead(source="x", kind="job", name="n", url="javascript:alert(1)")
    assert dashboard.lead_dict(lead)["url"] == ""


def test_redact_removes_secrets():
    text = ("HTTPSConnectionPool: /youtube/v3/search?part=snippet&key=AIzaSyA1234567890abcdefghijklmnop&q=x "
            "Bearer abcdefghijklmnop gsk_abcdefghijklmnopqrstuvwx")
    out = redact(text)
    assert "AIza" not in out and "abcdefghijklmnop" not in out and "gsk_" not in out
    assert "part=snippet" in out and "key=***" in out


def test_hosted_login_cookie_and_logout(server):
    port = server(password="correct-horse-battery")
    assert call(port, path="/")[0] == 200
    assert call(port, path="/api/leads")[0] == 401
    status, headers, data = call(port, "POST", "/api/login", {"password": "wrong"})
    assert status == 401
    status, headers, data = call(port, "POST", "/api/login", {"password": "correct-horse-battery"})
    assert status == 200 and json.loads(data)["ok"] is True
    cookie = headers["Set-Cookie"].split(";", 1)[0]
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    assert call(port, path="/api/leads", headers={"Cookie": cookie})[0] == 200
    assert call(port, "POST", "/api/logout", {}, {"Cookie": cookie})[0] == 200
    assert call(port, path="/api/leads", headers={"Cookie": cookie})[0] == 401
