"""End-to-end workflow test for Live Link Monitor.

Run from the project root:  .venv/bin/python tests/test_workflow.py
(or ./run-tests.sh, which sets up the venv first)

Uses a temp database, a local target HTTP server whose response flips
404 -> 200, and a local fake SMTP sink. No real email/push is sent:
push delivery is mocked, email goes to the sink on 127.0.0.1.
"""
from __future__ import annotations

import asyncio
import base64
import os
import re
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------- target server
class Target:
    def __init__(self):
        self.flaky_status = 404
        self.hits: dict[str, int] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.path = self.path.split("?")[0]
                outer.hits[self.path] = outer.hits.get(self.path, 0) + 1
                if self.path == "/flaky":
                    code = outer.flaky_status
                elif self.path == "/ok":
                    code = 200
                elif self.path in ("/page", "/page2"):
                    title = "Token Tower Event" if self.path == "/page" else "Other Page Title"
                    body = f"<html><head><title>{title}</title></head><body>hi</body></html>".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                elif self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/ok")
                    self.end_headers()
                    return
                else:
                    code = 404
                body = b"hello" if code == 200 else b"not here"
                self.send_response(code)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"


# ---------------------------------------------------------------- fake SMTP sink
class SmtpSink:
    """Minimal SMTP server: EHLO, AUTH LOGIN, MAIL/RCPT/DATA, QUIT."""

    def __init__(self):
        self.messages: list[str] = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(5)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket):
        f = conn.makefile("rb")

        def send(line: str):
            conn.sendall((line + "\r\n").encode())

        send("220 sink ESMTP ready")
        data_lines: list[str] = []
        in_data = False
        auth_stage = 0
        while True:
            raw = f.readline()
            if not raw:
                break
            line = raw.decode(errors="replace").rstrip("\r\n")
            if in_data:
                if line == ".":
                    self.messages.append("\n".join(data_lines))
                    data_lines, in_data = [], False
                    send("250 OK queued")
                else:
                    data_lines.append(line[1:] if line.startswith("..") else line)
                continue
            upper = line.upper()
            if auth_stage == 1:
                auth_stage = 2
                send("334 " + base64.b64encode(b"Password:").decode())
            elif auth_stage == 2:
                auth_stage = 0
                send("235 Authentication successful")
            elif upper.startswith(("EHLO", "HELO")):
                send("250-sink")
                send("250 AUTH LOGIN")
            elif upper.startswith("AUTH LOGIN"):
                parts = line.split()
                if len(parts) > 2:  # username already supplied
                    auth_stage = 2
                    send("334 " + base64.b64encode(b"Password:").decode())
                else:
                    auth_stage = 1
                    send("334 " + base64.b64encode(b"Username:").decode())
            elif upper.startswith("MAIL FROM"):
                send("250 OK")
            elif upper.startswith("RCPT TO"):
                send("250 OK")
            elif upper == "DATA":
                in_data = True
                send("354 End data with <CR><LF>.<CR><LF>")
            elif upper == "QUIT":
                send("221 Bye")
                break
            elif upper in ("RSET", "NOOP"):
                send("250 OK")
            else:
                send("502 Command not implemented")
        conn.close()


def wait_for(predicate, timeout=5.0, desc="condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(f"Timed out waiting for {desc}")


PASSED = []
def check(name: str, condition: bool, detail: str = ""):
    assert condition, f"FAILED: {name} {detail}"
    PASSED.append(name)
    print(f"  PASS  {name}" + (f"  ({detail})" if detail else ""))


def main() -> int:
    target = Target()
    sink = SmtpSink()
    tmp = tempfile.mkdtemp(prefix="llm-test-")
    os.environ.update({
        "DATABASE_PATH": os.path.join(tmp, "import.db"),
        "ALLOW_PRIVATE_URLS": "true",          # local target server only
        "CRON_SECRET": "test-cron-secret",
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": str(sink.port),
        "SMTP_USERNAME": "tester@example.com",
        "SMTP_PASSWORD": "test-only-password",
        "SMTP_FROM": "tester@example.com",
    })
    os.environ.pop("SITE_PASSWORD", None)

    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.timeutil import format_dhaka

    # BDT formatting: 18:10 UTC = 00:10 next day in Dhaka (UTC+6)
    check("BDT 12-hour formatting",
          format_dhaka("2026-12-27T18:10:00Z") == "28 December 2026, 12:10 AM BDT",
          format_dhaka("2026-12-27T18:10:00Z"))

    app = create_app(db_path=os.path.join(tmp, "monitor.db"), start_scheduler=False)
    state = app.state.monitor
    push_sent: list[dict] = []
    state.push_sender = lambda sub, payload, key, subject: push_sent.append(payload)
    client = TestClient(app)
    client.__enter__()  # keep one event loop alive, like a real server process
    cron = {"X-Cron-Secret": "test-cron-secret"}

    print("== email verification ==")
    r = client.post("/api/settings/email", json={"email": "samir-test@gmail.com"})
    check("save notification email", r.status_code == 200 and not r.json()["email_verified"])
    r = client.post("/api/settings/email/send-verification")
    check("send verification email", r.status_code == 200, r.text)
    wait_for(lambda: len(sink.messages) == 1, desc="verification email in sink")
    m = re.search(r"Verification code: (\d{6})", sink.messages[0])
    check("verification email contains 6-digit code", bool(m))
    r = client.post("/api/settings/email/verify", json={"code": m.group(1)})
    check("verify email with code", r.status_code == 200 and r.json()["email_verified"])
    sink.messages.clear()

    print("== push subscription ==")
    r = client.post("/api/push/subscribe", json={"subscription": {
        "endpoint": "https://push.example.com/sub/abc",
        "keys": {"p256dh": "fake", "auth": "fake"}}})
    check("store push subscription", r.status_code == 200)
    r = client.get("/api/push/public-key")
    check("VAPID public key generated + served", r.status_code == 200 and len(r.json()["public_key"]) > 40)

    print("== add link without title, initial check ==")
    flaky_url = target.url("/flaky")
    r = client.post("/api/links", json={"url": flaky_url})
    check("add link without title", r.status_code == 201, r.text)
    link = r.json()
    check("display title falls back to URL", link["display_title"] == flaky_url)
    check("new link starts not_working", link["status"] == "not_working")
    lid = link["id"]

    r = client.post(f"/api/links/{lid}/check-now")
    link = r.json()
    check("404 target -> not working, HTTP 404 recorded",
          link["status"] == "not_working" and link["http_status"] == 404, str(link))
    check("last_checked_bdt present", bool(link["last_checked_bdt"]) and link["last_checked_bdt"].endswith("BDT"))
    check("response time recorded", link["response_ms"] is not None)
    hits_after_first = target.hits["/flaky"]

    print("== flip target to 200, due check detects WORKING ==")
    target.flaky_status = 200
    # Simulate the interval having elapsed.
    state.db.execute("UPDATE links SET last_checked_at='2020-01-01T00:00:00Z' WHERE id=?", (lid,))
    r = client.post("/api/internal/check-due", headers=cron)
    check("check-due ran 1 check", r.status_code == 200 and r.json()["checked"] == 1, r.text)
    link = client.get("/api/links").json()["links"][0]
    check("status is WORKING after flip", link["status"] == "working")
    check("first_working_at + BDT set", bool(link["first_working_at"]) and link["first_working_bdt"].endswith("BDT"),
          link["first_working_bdt"])
    check("target hit exactly once for the successful check",
          target.hits["/flaky"] == hits_after_first + 1)

    print("== exactly-once notifications ==")
    wait_for(lambda: len(sink.messages) >= 1, desc="working email")
    wait_for(lambda: len(push_sent) >= 1, desc="push notification")
    # Hammer the outbox: must not resend.
    for _ in range(3):
        client.post("/api/internal/process-outbox", headers=cron)
    time.sleep(0.4)
    check("exactly one working email sent", len(sink.messages) == 1, f"got {len(sink.messages)}")
    email = sink.messages[0]
    check("email subject", "Subject: Your Link Is Now Working!" in email)
    check("email body has URL + status + BDT time",
          flaky_url in email and "Status: WORKING" in email and "BDT" in email)
    check("exactly one push sent (mocked sender)", len(push_sent) == 1, f"got {len(push_sent)}")
    check("push payload says WORKING", "WORKING" in push_sent[0]["title"])
    outbox = state.db.query_all("SELECT kind, status FROM outbox ORDER BY id")
    check("outbox rows sent (email+push)", [o["status"] for o in outbox] == ["sent", "sent"], str(outbox))

    print("== working link is NEVER rechecked ==")
    hits_now = target.hits["/flaky"]
    check_count_now = client.get("/api/links").json()["links"][0]["check_count"]
    state.db.execute("UPDATE links SET last_checked_at='2020-01-01T00:00:00Z' WHERE id=?", (lid,))
    r = client.post("/api/internal/check-due", headers=cron)
    check("check-due skips working link", r.json()["checked"] == 0, r.text)
    r = client.post(f"/api/links/{lid}/check-now")
    check("manual check-now on working link rejected (409)", r.status_code == 409)
    time.sleep(0.3)
    check("target hit-count did NOT increase", target.hits["/flaky"] == hits_now,
          f"{hits_now} -> {target.hits['/flaky']}")
    check("check_count unchanged",
          client.get("/api/links").json()["links"][0]["check_count"] == check_count_now)

    print("== sorting: pinned working > working > pinned not-working > not-working ==")
    def add_and_check(path, title=""):
        r = client.post("/api/links", json={"title": title, "url": target.url(path)})
        new_id = r.json()["id"]
        client.post(f"/api/links/{new_id}/check-now")
        return new_id
    pinned_working = add_and_check("/ok", "Pinned OK")
    client.post(f"/api/links/{pinned_working}/pin", json={"pinned": True})
    pinned_dead = add_and_check("/missing", "Pinned dead")
    client.post(f"/api/links/{pinned_dead}/pin", json={"pinned": True})
    plain_dead = add_and_check("/also-missing")
    order = [l["id"] for l in client.get("/api/links").json()["links"]]
    check("priority order correct", order == [pinned_working, lid, pinned_dead, plain_dead], str(order))
    stats = client.get("/api/stats").json()
    check("stats totals", (stats["total"], stats["working"], stats["not_working"], stats["pinned"]) == (4, 2, 2, 2),
          str(stats))
    found = client.get("/api/links", params={"search": "pinned ok"}).json()["links"]
    check("search by title", len(found) == 1 and found[0]["id"] == pinned_working)
    only_working = client.get("/api/links", params={"filter": "working"}).json()["links"]
    check("filter working", len(only_working) == 2)

    print("== redirects + connection errors ==")
    redir = add_and_check("/redirect", "Redirect")
    row = [l for l in client.get("/api/links").json()["links"] if l["id"] == redir][0]
    check("redirect followed to 200 -> working", row["status"] == "working" and row["http_status"] == 200)
    r = client.post("/api/links", json={"url": "http://127.0.0.1:9/closed"})
    closed_id = r.json()["id"]
    row = client.post(f"/api/links/{closed_id}/check-now").json()
    check("connection refused -> not working with readable error",
          row["status"] == "not_working" and bool(row["last_error"]), row["last_error"])

    print("== edit rules ==")
    r = client.patch(f"/api/links/{pinned_working}", json={"title": "Renamed OK"})
    check("title-only edit keeps WORKING", r.json()["status"] == "working" and r.json()["first_working_at"])
    r = client.patch(f"/api/links/{pinned_working}", json={"url": target.url("/missing")})
    check("URL edit resets to not_working + clears first_working",
          r.json()["status"] == "not_working" and r.json()["first_working_at"] is None)

    print("== reset reactivates + notifies again ==")
    emails_before = len(sink.messages)  # other links becoming working also emailed
    hits_now = target.hits["/flaky"]
    r = client.post(f"/api/links/{lid}/reset")
    check("reset -> not_working, first_working cleared",
          r.json()["status"] == "not_working" and r.json()["first_working_at"] is None)
    r = client.post(f"/api/links/{lid}/check-now")
    check("reset link is checked again and working", r.json()["status"] == "working")
    check("target hit again after reset", target.hits["/flaky"] == hits_now + 1)
    wait_for(lambda: len(sink.messages) == emails_before + 1, desc="second working email after reset")
    check("second detection sent a second email (flags were cleared)", len(sink.messages) == emails_before + 1)

    print("== interval validation ==")
    check("interval 29 rejected", client.put("/api/settings", json={"interval_seconds": 29}).status_code == 422)
    check("interval 601 rejected", client.put("/api/settings", json={"interval_seconds": 601}).status_code == 422)
    check("interval 30 accepted", client.put("/api/settings", json={"interval_seconds": 30}).status_code == 200)
    check("interval 600 accepted", client.put("/api/settings", json={"interval_seconds": 600}).status_code == 200)
    client.put("/api/settings", json={"interval_seconds": 180})

    print("== SSRF protection (ALLOW_PRIVATE_URLS off) ==")
    os.environ["ALLOW_PRIVATE_URLS"] = "false"
    app2 = create_app(db_path=os.path.join(tmp, "ssrf.db"), start_scheduler=False)
    client2 = TestClient(app2)
    for bad in ["http://127.0.0.1:8000/admin", "http://localhost/admin",
                "http://10.0.0.5/", "http://192.168.1.1/", "http://[::1]/",
                "ftp://example.com/file", "file:///etc/passwd"]:
        r = client2.post("/api/links", json={"url": bad})
        check(f"blocked: {bad}", r.status_code == 422, f"got {r.status_code}")
    from app.checker import UrlValidationError, check_url
    try:
        asyncio.run(check_url(target.url("/ok"), allow_private=False))
        blocked = False
    except UrlValidationError:
        blocked = True
    check("checker itself refuses private URL", blocked)
    os.environ["ALLOW_PRIVATE_URLS"] = "true"

    print("== background scheduler (real loop) ==")
    app3 = create_app(db_path=os.path.join(tmp, "sched.db"), start_scheduler=True)
    with TestClient(app3) as client3:
        r = client3.post("/api/links", json={"title": "Auto", "url": target.url("/ok")})
        auto_id = r.json()["id"]
        def auto_working():
            rows = client3.get("/api/links").json()["links"]
            return rows and rows[0]["status"] == "working"
        wait_for(auto_working, timeout=8, desc="scheduler auto-check")
        check("scheduler checked new link automatically (no manual trigger)", True)

    print("== SITE_PASSWORD gate ==")
    os.environ["SITE_PASSWORD"] = "test-site-password"
    app4 = create_app(db_path=os.path.join(tmp, "auth.db"), start_scheduler=False)
    client4 = TestClient(app4, follow_redirects=False)
    check("unauthenticated / redirects to /login",
          client4.get("/").status_code in (302, 307))
    check("unauthenticated API -> 401", client4.get("/api/links").status_code == 401)
    check("wrong password -> 401",
          client4.post("/api/login", json={"password": "nope"}).status_code == 401)
    r = client4.post("/api/login", json={"password": "test-site-password"})
    check("correct password logs in", r.status_code == 200)
    check("authenticated API works", client4.get("/api/links").status_code == 200)
    check("cron endpoint still requires secret",
          client4.post("/api/internal/check-due").status_code == 401)
    os.environ.pop("SITE_PASSWORD", None)

    # =====================================================================
    # Upgrade checks: SVG icons/no emoji, bulk, tags, pause, history,
    # activity, export/import, check-all, auto-title, Resend, Gmail setup.
    # =====================================================================
    print("== no emoji anywhere in app code / email templates ==")
    import json as json_lib
    EMOJI_RE = re.compile(
        "[\U0001F000-\U0001FAFF\u2600-\u26FF\u2702\u2708\u2709\u270C\u270D\u270F\u2712"
        "\u2714\u2716\u271D\u2721\u2728\u2733\u2734\u2744\u2747\u274C\u274E\u2753-\u2755"
        "\u2757\u2763-\u2767\u2795-\u2797\u27A1\u27B0\u27BF\u2B00-\u2BFF\uFE0F\u203C"
        "\u2049\u2122\u2139\u2194-\u2199\u21A9\u21AA\u231A\u231B\u2328\u23CF"
        "\u23E9-\u23F3\u23F8-\u23FA\u24C2\u25AA\u25AB\u25B6\u25C0\u25FB-\u25FE"
        "\u2934\u2935\u3030\u303D\u3297\u3299]")
    emoji_hits = []
    for path in sorted((ROOT / "app").rglob("*")):
        if path.is_file() and "__pycache__" not in str(path):
            for m in EMOJI_RE.finditer(path.read_text(errors="ignore")):
                emoji_hits.append(f"{path.name}:{hex(ord(m.group()))}")
    check("zero emoji in app/static, backend and email templates", not emoji_hits,
          ", ".join(emoji_hits[:5]))
    app_js = (ROOT / "app/static/app.js").read_text()
    check("coded SVG icon system present (icon helper + many icons)",
          "function icon(" in app_js and app_js.count('viewBox="0 0 24 24"') >= 1
          and all(name in app_js for name in
                  ["pin:", "settings:", "bell:", "trash:", "copy:", "mail:", "shield:"]))

    print("== Gmail setup states + invalid email ==")
    settings_now = client.get("/api/settings").json()
    check("setup state verified after earlier flow",
          settings_now["email_setup_state"] == "verified"
          and settings_now["notification_email"] == "samir-test@gmail.com")
    check("provider is SMTP before Resend is configured",
          settings_now["email_provider"] == "smtp" and settings_now["email_configured"])
    check("invalid email rejected",
          client.post("/api/settings/email", json={"email": "not-an-email"}).status_code == 422)
    fresh = TestClient(create_app(db_path=os.path.join(tmp, "fresh.db"),
                                  start_scheduler=False))
    fresh_settings = fresh.get("/api/settings").json()
    check("fresh install setup state is no_email",
          fresh_settings["email_setup_state"] == "no_email")
    fresh.post("/api/settings/email", json={"email": "newuser@gmail.com"})
    check("saved-but-unverified setup state is pending_verification",
          fresh.get("/api/settings").json()["email_setup_state"] == "pending_verification")

    print("== test email via SMTP sink ==")
    sink_before = len(sink.messages)
    r = client.post("/api/settings/email/test")
    check("test email endpoint ok (SMTP)", r.status_code == 200
          and r.json()["provider"] == "smtp", r.text)
    wait_for(lambda: len(sink.messages) == sink_before + 1, desc="test email in sink")
    check("test email subject + HTML alternative present",
          "Live Link Monitor test email" in sink.messages[-1]
          and "text/html" in sink.messages[-1]
          and "samir-test@gmail.com" in sink.messages[-1])

    print("== duplicate detection (single add) ==")
    r = client.post("/api/links", json={"url": flaky_url})
    check("duplicate single add rejected 409", r.status_code == 409, r.text)
    r = client.post("/api/links", json={"url": flaky_url + "/"})
    check("trailing-slash duplicate also rejected", r.status_code == 409, r.text)

    print("== bulk add with duplicates/invalid/title-pipe ==")
    bulk_text = "\n".join([
        f"Bulk One | {target.url('/bulk1')}",
        target.url("/bulk2"),
        flaky_url,                       # duplicate of existing
        target.url("/bulk2"),            # duplicate within batch
        "notaurl",                       # invalid
        "ftp://example.com/file",        # invalid scheme
    ])
    r = client.post("/api/links/bulk", json={"text": bulk_text, "tags": "event, ff"})
    bulk = r.json()
    check("bulk added 2, skipped 4 with reasons",
          r.status_code == 200 and bulk["added_count"] == 2
          and bulk["skipped_count"] == 4
          and all(s["reason"] for s in bulk["skipped"]), r.text)
    check("bulk title-pipe parsed + shared tags applied",
          bulk["added"][0]["title"] == "Bulk One"
          and bulk["added"][0]["tags"] == ["event", "ff"])

    print("== tags filter + search by tag + note ==")
    tagged = client.get("/api/links", params={"tag": "event"}).json()
    check("tag filter returns bulk links", len(tagged["links"]) == 2
          and any(t["tag"] == "event" and t["count"] == 2 for t in tagged["tags"]))
    searched = client.get("/api/links", params={"search": "ff"}).json()["links"]
    check("search matches tags", len(searched) >= 2)
    bulk_one_id = bulk["added"][0]["id"]
    r = client.patch(f"/api/links/{bulk_one_id}",
                     json={"note": "watch this one", "tags": "event, priority"})
    check("edit note + tags", r.json()["note"] == "watch this one"
          and r.json()["tags"] == ["event", "priority"])
    noted = client.get("/api/links", params={"search": "watch this"}).json()["links"]
    check("search matches note", len(noted) == 1 and noted[0]["id"] == bulk_one_id)

    print("== per-link pause blocks scheduler/check-all/check-now; resume rechecks ==")
    r = client.post("/api/links", json={"title": "Paused dead",
                                        "url": target.url("/paused-dead")})
    paused_id = r.json()["id"]
    client.post(f"/api/links/{paused_id}/check-now")  # 404, hit 1
    hits_paused = target.hits["/paused-dead"]
    r = client.post(f"/api/links/{paused_id}/pause", json={"paused": True})
    check("pause sets paused flag", r.json()["paused"] is True)
    state.db.execute("UPDATE links SET last_checked_at='2020-01-01T00:00:00Z' WHERE id=?",
                     (paused_id,))
    client.post("/api/internal/check-due", headers=cron)
    check("scheduler/cron never checks paused link",
          target.hits["/paused-dead"] == hits_paused)
    check("check-now on paused link rejected 409",
          client.post(f"/api/links/{paused_id}/check-now").status_code == 409)
    r = client.post(f"/api/links/{paused_id}/pause", json={"paused": False})
    check("resume clears paused + due immediately",
          r.json()["paused"] is False and r.json()["next_check_in_seconds"] == 0)
    client.post("/api/internal/check-due", headers=cron)
    check("resumed link is checked again", target.hits["/paused-dead"] == hits_paused + 1)

    print("== check-all never touches working or paused ==")
    r = client.post("/api/links", json={"url": target.url("/ok2")})
    # /ok2 is 404 on target; use a fresh working path instead:
    check_all_working_id = r.json()["id"]
    client.patch(f"/api/links/{check_all_working_id}", json={"url": target.url("/page")})
    client.post(f"/api/links/{check_all_working_id}/check-now")
    row = [l for l in client.get("/api/links").json()["links"]
           if l["id"] == check_all_working_id][0]
    check("check-all fixture is working", row["status"] == "working")
    r = client.post("/api/links", json={"url": target.url("/dead-checkall")})
    dead_all_id = r.json()["id"]
    client.post(f"/api/links/{paused_id}/pause", json={"paused": True})
    hits_page = target.hits["/page"]
    hits_paused = target.hits["/paused-dead"]
    r = client.post("/api/links/check-all")
    check("check-all ran", r.status_code == 200 and r.json()["checked"] >= 1, r.text)
    check("check-all did NOT recheck working link", target.hits["/page"] == hits_page)
    check("check-all did NOT check paused link", target.hits["/paused-dead"] == hits_paused)
    check("check-all checked the dead link", target.hits.get("/dead-checkall", 0) == 1)
    client.post(f"/api/links/{paused_id}/pause", json={"paused": False})

    print("== check history + success rate math ==")
    # flaky link: 404, then 200, then reset + 200 = 3 history rows, 2 ok.
    hist = client.get(f"/api/links/{lid}/history").json()
    check("history rows recorded", hist["summary"]["total_checks"] == 3, str(hist["summary"]))
    check("history success rate math (2/3)",
          hist["summary"]["successful_checks"] == 2
          and abs(hist["summary"]["success_rate"] - 66.7) < 0.1)
    check("history entries carry BDT times",
          all(h["checked_bdt"] and h["checked_bdt"].endswith("BDT")
              for h in hist["history"]))
    check("history survives reset (log, not state)",
          hist["summary"]["total_checks"] == 3)

    print("== activity log ==")
    events = [a["event"] for a in client.get("/api/activity").json()["activity"]]
    check("activity recorded added/working/paused/resumed/edited/email_verified",
          all(e in events for e in
              ["added", "working", "paused", "resumed", "edited", "email_verified"]),
          str(events[:12]))
    activity_rows = client.get("/api/activity").json()["activity"]
    check("activity timestamps in BDT",
          all(a["created_bdt"].endswith("BDT") for a in activity_rows))

    print("== auto title from HTML <title> ==")
    # /page already used above (duplicate) — check its auto title instead.
    page_row = [l for l in client.get("/api/links").json()["links"]
                if l["id"] == check_all_working_id][0]
    check("auto title filled from page <title>",
          page_row["title"] == "Token Tower Event" and page_row["title_is_auto"],
          str(page_row["title"]))
    r = client.post("/api/links", json={"title": "My Own Name", "url": target.url("/page2")})
    user_titled_id = r.json()["id"]
    client.post(f"/api/links/{user_titled_id}/check-now")
    row = [l for l in client.get("/api/links").json()["links"]
           if l["id"] == user_titled_id][0]
    check("user title never overwritten by auto-title",
          row["title"] == "My Own Name" and not row["title_is_auto"])

    print("== export / import roundtrip ==")
    r = client.get("/api/export.json")
    exported = r.json()
    check("export JSON shape", exported["app"] == "live-link-monitor"
          and len(exported["links"]) >= 5
          and all("url" in l and "tags" in l for l in exported["links"]))
    raw_export = r.text.lower()
    check("export contains no secrets/subscriptions/keys",
          all(word not in raw_export for word in
              ["vapid", "subscription", "resend", "smtp", "password", "api_key"]))
    r = client.get("/api/export.csv")
    check("export CSV header + rows", r.status_code == 200
          and r.text.splitlines()[0].startswith("title,url,tags")
          and flaky_url in r.text)
    r = client.post("/api/import", json={"data": exported})
    check("re-import skips every duplicate",
          r.json()["added_count"] == 0 and r.json()["skipped_count"] == len(exported["links"]),
          r.text)
    new_import = {"links": [
        {"title": "Imported One", "url": target.url("/imported1"),
         "tags": ["imported"], "note": "from backup", "pinned": True},
        {"title": "Dup", "url": flaky_url},
        {"title": "Bad", "url": "notaurl"},
    ]}
    r = client.post("/api/import", json={"data": new_import})
    check("import adds new, skips duplicate + invalid",
          r.json()["added_count"] == 1 and r.json()["skipped_count"] == 2, r.text)
    imported = client.get("/api/links", params={"tag": "imported"}).json()["links"]
    check("imported link keeps tags/note/pin",
          len(imported) == 1 and imported[0]["note"] == "from backup"
          and imported[0]["pinned"])

    print("== extra stats math ==")
    stats = client.get("/api/stats").json()
    check("working_today counts today's detections", stats["working_today"] >= 2,
          str(stats["working_today"]))
    check("avg response of working links present",
          stats["avg_response_ms"] is not None and stats["avg_response_ms"] >= 0)
    check("overall success rate present",
          stats["success_rate"] is not None and 0 <= stats["success_rate"] <= 100
          and stats["total_checks"] > 0)

    print("== Resend provider (local stub) ==")
    resend_calls: list[dict] = []

    class ResendHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode()
            resend_calls.append({
                "path": self.path,
                "authorization": self.headers.get("Authorization", ""),
                "body": json_lib.loads(body) if body else {},
            })
            payload = b'{"id":"stub-email-id"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    resend_server = ThreadingHTTPServer(("127.0.0.1", 0), ResendHandler)
    threading.Thread(target=resend_server.serve_forever, daemon=True).start()
    os.environ["RESEND_API_KEY"] = "re_test_stub_key"
    os.environ["RESEND_API_URL"] = f"http://127.0.0.1:{resend_server.server_address[1]}"
    os.environ.pop("RESEND_FROM", None)

    settings_now = client.get("/api/settings").json()
    check("Resend preferred over SMTP when key set",
          settings_now["email_provider"] == "resend"
          and settings_now["email_provider_label"] == "Resend")
    check("settings never exposes the Resend key",
          "re_test_stub_key" not in json_lib.dumps(settings_now))

    # Drain any queued SMTP alerts from earlier transitions first.
    for _ in range(3):
        client.post("/api/internal/process-outbox", headers=cron)
    time.sleep(0.5)
    sink_before = len(sink.messages)
    r = client.post("/api/settings/email/test")
    check("test email via Resend ok", r.status_code == 200
          and r.json()["provider"] == "resend", r.text)
    check("Resend stub got correct auth/from/to/subject",
          len(resend_calls) == 1
          and resend_calls[0]["path"] == "/emails"
          and resend_calls[0]["authorization"] == "Bearer re_test_stub_key"
          and resend_calls[0]["body"]["from"] == "Live Link Monitor <onboarding@resend.dev>"
          and resend_calls[0]["body"]["to"] == ["samir-test@gmail.com"]
          and resend_calls[0]["body"]["subject"] == "Live Link Monitor test email")
    check("Resend test email has HTML + text, no emoji",
          "Email is working" in resend_calls[0]["body"].get("html", "")
          and "test email" in resend_calls[0]["body"].get("text", "")
          and not EMOJI_RE.search(resend_calls[0]["body"].get("html", "")))
    check("SMTP sink untouched while Resend active", len(sink.messages) == sink_before)

    # Verification also goes through Resend.
    r = client.post("/api/settings/email/send-verification")
    check("verification via Resend ok", r.status_code == 200, r.text)
    verify_call = resend_calls[-1]["body"]
    m = re.search(r"Verification code: (\d{6})", verify_call.get("text", ""))
    check("Resend verification email carries code + styled HTML",
          bool(m) and m.group(1) in verify_call.get("html", ""))
    r = client.post("/api/settings/email/verify", json={"code": m.group(1)})
    check("verify with Resend-delivered code", r.status_code == 200
          and r.json()["email_setup_state"] == "verified")

    # Working transition emails exactly the configured Gmail, once, via Resend.
    r = client.post("/api/links", json={"title": "Resend Alert",
                                        "url": target.url("/dead-resend")})
    resend_link_id = r.json()["id"]
    client.post(f"/api/links/{resend_link_id}/check-now")  # 404 first
    calls_before = len(resend_calls)
    # Flip: point the link at a working page via reset-style URL edit.
    client.patch(f"/api/links/{resend_link_id}",
                 json={"url": target.url("/ok") + "?resend=1"})
    client.post(f"/api/links/{resend_link_id}/check-now")
    wait_for(lambda: len(resend_calls) == calls_before + 1,
             desc="working alert via Resend")
    alert = resend_calls[-1]["body"]
    check("working alert sent to configured Gmail exactly once",
          alert["to"] == ["samir-test@gmail.com"]
          and alert["subject"] == "Your Link Is Now Working!")
    check("working alert HTML is the amazing design (WORKING badge, BDT, buttons)",
          "WORKING" in alert.get("html", "")
          and "BDT" in alert.get("html", "")
          and "Open link" in alert.get("html", "")
          and "Resend Alert" in alert.get("html", "")
          and not EMOJI_RE.search(alert.get("html", "")))
    check("working alert plain-text fallback complete",
          "Status: WORKING" in alert.get("text", "")
          and "First Detected:" in alert.get("text", "")
          and "BDT" in alert.get("text", ""))
    for _ in range(3):
        client.post("/api/internal/process-outbox", headers=cron)
    time.sleep(0.3)
    check("no duplicate Resend alert after outbox hammering",
          len(resend_calls) == calls_before + 1)

    # Resend error surfacing: onboarding sender restriction hint.
    from app import notifications as notif_mod
    os.environ["RESEND_API_URL"] = f"http://127.0.0.1:{resend_server.server_address[1]}"
    class RejectHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            self.rfile.read(length)
            payload = json_lib.dumps({
                "statusCode": 403, "name": "validation_error",
                "message": "You can only send testing emails to your own email "
                           "address (owner@example.com). To send emails to other "
                           "recipients, please verify a domain at resend.com/domains, "
                           "and change the `from` address to an email using this domain."
            }).encode()
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass
    reject_server = ThreadingHTTPServer(("127.0.0.1", 0), RejectHandler)
    threading.Thread(target=reject_server.serve_forever, daemon=True).start()
    os.environ["RESEND_API_URL"] = f"http://127.0.0.1:{reject_server.server_address[1]}"
    try:
        notif_mod.send_email("someone@gmail.com", "Hi", "body")
        resend_error = ""
    except RuntimeError as exc:
        resend_error = str(exc)
    check("Resend onboarding restriction surfaces clear hint",
          "onboarding@resend.dev" in resend_error
          and "same Gmail" in resend_error, resend_error[:160])
    reject_server.shutdown()

    # SMTP fallback when Resend key removed.
    os.environ.pop("RESEND_API_KEY", None)
    os.environ.pop("RESEND_API_URL", None)
    resend_server.shutdown()
    check("SMTP fallback after Resend key removed",
          client.get("/api/settings").json()["email_provider"] == "smtp")
    sink_before = len(sink.messages)
    r = client.post("/api/settings/email/test")
    check("test email falls back to SMTP", r.status_code == 200
          and r.json()["provider"] == "smtp")
    wait_for(lambda: len(sink.messages) == sink_before + 1,
             desc="SMTP fallback test email")


    print(f"\nALL {len(PASSED)} CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
