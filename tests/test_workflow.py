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
import json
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
        "CRON_WINDOW_SECONDS": "0",  # single-pass in the main suite; window loop tested separately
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
        "keys": {"p256dh": "BAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0-P0A",
                 "auth": "AAECAwQFBgcICQoLDA0ODw"}}})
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

    print("== Resend API key saved in website Settings ==")
    # Fresh Resend stub that also answers the key-verification call
    # (GET /domains): known-good and sending-only keys pass, others 401.
    settings_calls: list[dict] = []

    class SettingsResendHandler(BaseHTTPRequestHandler):
        def _reply(self, code, payload):
            body = json_lib.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            auth = self.headers.get("Authorization", "")
            settings_calls.append({"method": "GET", "path": self.path,
                                   "authorization": auth})
            if auth == "Bearer re_restricted_sending_key":
                self._reply(401, {"statusCode": 401, "name": "restricted_api_key",
                                  "message": "This API key is restricted to only send emails"})
            elif auth.startswith("Bearer re_") and "bad" not in auth \
                    and "xx_" not in auth:
                self._reply(200, {"object": "list", "data": []})
            else:
                self._reply(401, {"statusCode": 401, "name": "invalid_api_key",
                                  "message": "API key is invalid"})

        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length).decode()
            settings_calls.append({
                "method": "POST", "path": self.path,
                "authorization": self.headers.get("Authorization", ""),
                "body": json_lib.loads(body) if body else {},
            })
            self._reply(200, {"id": "stub-email-id"})

        def log_message(self, *args):
            pass

    stub2 = ThreadingHTTPServer(("127.0.0.1", 0), SettingsResendHandler)
    threading.Thread(target=stub2.serve_forever, daemon=True).start()
    stub2_url = f"http://127.0.0.1:{stub2.server_address[1]}"
    os.environ["RESEND_API_URL"] = stub2_url
    os.environ.pop("RESEND_API_KEY", None)
    os.environ.pop("RESEND_FROM", None)
    os.environ.pop("SESSION_SECRET", None)

    s = client.get("/api/settings").json()
    check("no Resend key anywhere: source none, SMTP provider, warning on",
          s["resend_key_source"] == "none" and s["resend_key_status"] == "none"
          and s["email_provider"] == "smtp" and s["security_warning"] is True)
    r = client.post("/api/settings/resend-key", json={"api_key": "short"})
    check("malformed key (too short) rejected", r.status_code == 422, r.text[:120])
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_has spaces in it"})
    check("malformed key (spaces) rejected", r.status_code == 422)
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_bad_key_1234"})
    check("key rejected by Resend (401) is not saved",
          r.status_code == 422
          and client.get("/api/settings").json()["resend_key_source"] == "none",
          r.text[:160])
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "xx_not_a_resend_key"})
    check("non-re_ key rejected by verification", r.status_code == 422)

    settings_key = "re_settings_key_ab12"
    r = client.post("/api/settings/resend-key", json={"api_key": settings_key})
    check("save Resend key in Settings: verified + masked only",
          r.status_code == 200 and r.json()["verified"] is True
          and r.json()["resend_key_source"] == "settings"
          and r.json()["resend_key_masked"] == "re_" + "•" * 8 + "ab12"
          and r.json()["email_provider"] == "resend", r.text[:200])
    check("full saved key absent from save response + settings response",
          settings_key not in r.text
          and settings_key not in client.get("/api/settings").text)
    raw = state.db.query_one(
        "SELECT value FROM settings WHERE key='resend_api_key'")["value"]
    check("no server secret: key stored plain-prefixed (warning shown)",
          raw == "plain:v1:" + settings_key)

    # Test email + verification + working alert all use the settings key.
    settings_calls.clear()
    r = client.post("/api/settings/email/test")
    check("test email uses settings-saved key immediately",
          r.status_code == 200 and settings_calls[-1]["method"] == "POST"
          and settings_calls[-1]["authorization"] == f"Bearer {settings_key}",
          r.text[:160])
    r = client.post("/api/settings/email/send-verification")
    m = re.search(r"Verification code: (\d{6})",
                  settings_calls[-1]["body"].get("text", ""))
    check("verification email uses settings-saved key",
          r.status_code == 200 and bool(m)
          and settings_calls[-1]["authorization"] == f"Bearer {settings_key}")
    r = client.post("/api/settings/email/verify", json={"code": m.group(1)})
    check("verify Gmail with settings-key email",
          r.status_code == 200 and r.json()["email_setup_state"] == "verified")
    r = client.post("/api/links", json={"title": "Settings Key Alert",
                                        "url": target.url("/dead-settings-key")})
    sk_link = r.json()["id"]
    client.post(f"/api/links/{sk_link}/check-now")  # 404 first
    posts_before = len([c for c in settings_calls if c["method"] == "POST"])
    client.patch(f"/api/links/{sk_link}",
                 json={"url": target.url("/ok") + "?settings-key=1"})
    client.post(f"/api/links/{sk_link}/check-now")
    wait_for(lambda: len([c for c in settings_calls
                          if c["method"] == "POST"]) == posts_before + 1,
             desc="working alert via settings key")
    alert = [c for c in settings_calls if c["method"] == "POST"][-1]
    check("working alert via settings key to configured Gmail, once",
          alert["authorization"] == f"Bearer {settings_key}"
          and alert["body"]["to"] == ["samir-test@gmail.com"]
          and alert["body"]["subject"] == "Your Link Is Now Working!")
    for _ in range(3):
        client.post("/api/internal/process-outbox", headers=cron)
    time.sleep(0.3)
    check("no duplicate alert via settings key",
          len([c for c in settings_calls if c["method"] == "POST"])
          == posts_before + 1)

    check("saved key absent from export + activity responses",
          settings_key not in client.get("/api/export.json").text
          and settings_key not in client.get("/api/activity").text)
    events = [a["event"] for a in client.get("/api/activity").json()["activity"]]
    check("activity records resend_key_added without key material",
          "resend_key_added" in events)

    # Sender address in Settings + env precedence.
    r = client.put("/api/settings/resend-from",
                   json={"from_address": "not an address"})
    check("invalid sender rejected", r.status_code == 422)
    r = client.put("/api/settings/resend-from",
                   json={"from_address": "Alerts <alerts@example.com>"})
    check("sender saved in Settings",
          r.status_code == 200
          and r.json()["resend_from"] == "Alerts <alerts@example.com>"
          and r.json()["resend_from_source"] == "settings")
    client.post("/api/settings/email/test")
    check("test email uses Settings sender",
          settings_calls[-1]["body"]["from"] == "Alerts <alerts@example.com>")
    os.environ["RESEND_FROM"] = "Env <env@example.com>"
    s = client.get("/api/settings").json()
    check("RESEND_FROM env takes precedence over Settings sender",
          s["resend_from"] == "Env <env@example.com>"
          and s["resend_from_source"] == "env")
    r = client.put("/api/settings/resend-from",
                   json={"from_address": "Other <other@example.com>"})
    check("saving sender blocked while env sender set", r.status_code == 409)
    os.environ.pop("RESEND_FROM", None)
    r = client.put("/api/settings/resend-from", json={"from_address": ""})
    check("sender cleared back to default",
          r.json()["resend_from_source"] == "default")

    # Env key takes precedence over the settings-saved key.
    os.environ["RESEND_API_KEY"] = "re_env_key_zz99"
    s = client.get("/api/settings").json()
    check("env key takes precedence (source env, masked env key)",
          s["resend_key_source"] == "env" and s["resend_key_status"] == "env"
          and s["resend_key_masked"] == "re_" + "•" * 8 + "zz99"
          and "re_env_key_zz99" not in json_lib.dumps(s))
    client.post("/api/settings/email/test")
    check("sending uses env key while set",
          settings_calls[-1]["authorization"] == "Bearer re_env_key_zz99")
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_another_key_5678"})
    check("saving key blocked while env key set", r.status_code == 409)
    os.environ.pop("RESEND_API_KEY", None)
    check("settings key active again after env key removed",
          client.get("/api/settings").json()["resend_key_source"] == "settings")

    # Encrypted at rest when a server secret exists.
    os.environ["SESSION_SECRET"] = "test-session-secret-a"
    enc_key = "re_encrypted_key_cd34"
    r = client.post("/api/settings/resend-key", json={"api_key": enc_key})
    raw = state.db.query_one(
        "SELECT value FROM settings WHERE key='resend_api_key'")["value"]
    check("key encrypted at rest with SESSION_SECRET (no plaintext in DB)",
          r.status_code == 200 and r.json()["encrypted"] is True
          and raw.startswith("enc:v1:") and enc_key not in raw
          and r.json()["resend_key_masked"] == "re_" + "•" * 8 + "cd34")
    client.post("/api/settings/email/test")
    check("encrypted key decrypts for sending",
          settings_calls[-1]["authorization"] == f"Bearer {enc_key}")

    # Secret changed -> unreadable, graceful fallback, re-entry fixes it.
    os.environ["SESSION_SECRET"] = "test-session-secret-b"
    s = client.get("/api/settings").json()
    check("decryption failure: unreadable status, SMTP fallback, no crash",
          s["resend_key_status"] == "unreadable"
          and s["resend_key_source"] == "none"
          and s["email_provider"] == "smtp"
          and "Paste the key again" in s["resend_key_error"])
    sink_before = len(sink.messages)
    r = client.post("/api/settings/email/test")
    check("test email falls back to SMTP while key unreadable",
          r.status_code == 200 and r.json()["provider"] == "smtp")
    wait_for(lambda: len(sink.messages) == sink_before + 1,
             desc="SMTP fallback while key unreadable")
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_reentered_key_ef56"})
    check("re-entering key after secret change reconnects Resend",
          r.status_code == 200
          and r.json()["resend_key_source"] == "settings"
          and r.json()["resend_key_masked"] == "re_" + "•" * 8 + "ef56")
    os.environ.pop("SESSION_SECRET", None)

    # Sending-only (restricted) key is accepted as valid.
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_restricted_sending_key"})
    check("sending-only Resend key accepted",
          r.status_code == 200 and r.json()["verified"] is True, r.text[:160])

    # Unreachable Resend during save: saved unverified, works after.
    os.environ["RESEND_API_URL"] = "http://127.0.0.1:9"  # closed port
    r = client.post("/api/settings/resend-key",
                    json={"api_key": "re_offline_key_gh78"})
    check("unreachable verification saves key as unverified",
          r.status_code == 200 and r.json()["verified"] is False
          and "could not be reached" in r.json()["message"]
          and r.json()["resend_key_verified"] == "unverified", r.text[:200])
    os.environ["RESEND_API_URL"] = stub2_url
    client.post("/api/settings/email/test")
    check("unverified-saved key sends once Resend reachable",
          settings_calls[-1]["authorization"] == "Bearer re_offline_key_gh78")

    # Remove key -> provider falls back to SMTP.
    r = client.delete("/api/settings/resend-key")
    check("remove key: source none, SMTP fallback",
          r.status_code == 200 and r.json()["resend_key_source"] == "none"
          and r.json()["email_provider"] == "smtp")
    events = [a["event"] for a in client.get("/api/activity").json()["activity"]]
    check("activity records resend_key_removed", "resend_key_removed" in events)
    sink_before = len(sink.messages)
    r = client.post("/api/settings/email/test")
    check("test email via SMTP after key removal",
          r.status_code == 200 and r.json()["provider"] == "smtp")
    wait_for(lambda: len(sink.messages) == sink_before + 1,
             desc="SMTP test email after key removal")
    os.environ.pop("RESEND_API_URL", None)
    stub2.shutdown()

    print("== Vercel serverless mode ==")
    from app import main as main_mod
    from app.db import translate
    check("dialect translation: placeholders",
          translate("SELECT * FROM links WHERE id=?", "postgres")
          == "SELECT * FROM links WHERE id=%s")
    check("dialect translation: INSERT OR IGNORE -> ON CONFLICT DO NOTHING",
          translate("INSERT OR IGNORE INTO outbox(a) VALUES(?)", "postgres")
          == "INSERT INTO outbox(a) VALUES(%s) ON CONFLICT DO NOTHING")
    check("dialect translation: excluded -> EXCLUDED",
          "EXCLUDED.value" in translate(
              "INSERT INTO settings(key,value) VALUES(?,?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", "postgres"))
    check("dialect translation: sqlite unchanged",
          translate("INSERT OR IGNORE INTO outbox(a) VALUES(?)", "sqlite")
          == "INSERT OR IGNORE INTO outbox(a) VALUES(?)")
    import json as _json
    vercel_cfg = _json.loads((ROOT / "vercel.json").read_text())
    # Vercel's FastAPI preset serves app/main.py's top-level app with
    # zero-config routing; a rewrite to api/index.py breaks request paths
    # (live-verified 2026-12-28), so vercel.json must NOT contain rewrites.
    check("vercel.json: maxDuration 60, static includeFiles, daily safety cron, no rewrites",
          vercel_cfg["functions"]["app/main.py"]["maxDuration"] == 60
          and vercel_cfg["functions"]["app/main.py"]["includeFiles"] == "app/static/**"
          and vercel_cfg["crons"][0]["path"] == "/api/internal/check-due"
          and vercel_cfg["crons"][0]["schedule"] == "0 0 * * *"
          and "rewrites" not in vercel_cfg)
    sys.path.insert(0, str(ROOT / "api"))
    import index as vercel_entry
    check("api/index.py exposes the FastAPI app", vercel_entry.app is not None)

    os.environ["SERVERLESS_MODE"] = "true"
    os.environ["CRON_WINDOW_SECONDS"] = "8"
    app2 = create_app(db_path=os.path.join(tmp, "serverless.db"),
                      start_scheduler=True)
    state2 = app2.state.monitor
    check("serverless mode detected", state2.serverless is True)
    sent2: list[dict] = []
    state2.email_sender = lambda to, subject, body, html=None: sent2.append(
        {"to": to, "subject": subject, "body": body})
    state2.push_sender = lambda sub, payload, key, subject: None
    with TestClient(app2) as client2:
        check("background loops NOT started in serverless mode",
              len(state2.tasks) == 0)
        check("settings reports serverless", client2.get("/api/settings").json()["serverless"] is True)
        check("SSE returns 204 in serverless (polling fallback, no hang)",
              client2.get("/api/events").status_code == 204)
        # Verified Gmail + short interval (direct setting; API floor is 30s).
        client2.post("/api/settings/email", json={"email": "samir-test@gmail.com"})
        main_mod.set_setting(state2, "email_verified", "true")
        main_mod.set_setting(state2, "interval_seconds", "3")
        target.flaky_status = 404
        r = client2.post("/api/links", json={"title": "Window Link",
                                             "url": target.url("/flaky") + "?window=1"})
        window_id = r.json()["id"]
        client2.post(f"/api/links/{window_id}/check-now")  # 404, last_checked=now
        hits_before = target.hits["/flaky"]
        # Link becomes working ~1.5s into the cron invocation; it is due
        # again 3s after the first check, inside the 8s window.
        threading.Timer(1.5, lambda: setattr(target, "flaky_status", 200)).start()
        started = time.time()
        r = client2.post("/api/internal/check-due", headers=cron)
        elapsed = time.time() - started
        body = r.json()
        check("window loop waited for due time, checked, alerted in one invocation",
              r.status_code == 200 and body["checked"] == 1
              and body["became_working"] == 1 and body["emails_sent"] == 1
              and elapsed >= 2.0, f"{body} elapsed={elapsed:.1f}")
        check("window alert email sent exactly once to Gmail",
              len(sent2) == 1 and sent2[0]["to"] == "samir-test@gmail.com"
              and sent2[0]["subject"] == "Your Link Is Now Working!")
        check("link working after window check, hit once in window",
              client2.get("/api/links").json()["links"][0]["status"] == "working"
              and target.hits["/flaky"] == hits_before + 1)
        check("next_due_in_seconds null when nothing left to check",
              body["next_due_in_seconds"] is None)
        # Vercel Cron style: GET + Bearer. Wrong secret rejected.
        check("GET cron with wrong Bearer secret -> 401",
              client2.get("/api/internal/check-due",
                          headers={"Authorization": "Bearer wrong"}).status_code == 401)
        r = client2.get("/api/internal/check-due",
                        headers={"Authorization": "Bearer test-cron-secret"})
        check("GET cron with Bearer secret works, working link skipped",
              r.status_code == 200 and r.json()["checked"] == 0, r.text[:160])
        r = client2.post("/api/check-due-now")
        check("check-due-now works (dashboard driver)",
              r.status_code == 200 and r.json()["checked"] == 0)

        # Overlap claims: a second app instance on the same DB simulates a
        # second serverless invocation.
        app2b = create_app(db_path=os.path.join(tmp, "serverless.db"),
                           start_scheduler=False)
        state2b = app2b.state.monitor
        state2b.email_sender = state2.email_sender
        r = client2.post("/api/links", json={"title": "Claim Link",
                                             "url": target.url("/dead-claim")})
        claim_id = r.json()["id"]
        hits_before = target.hits.get("/dead-claim", 0)

        async def two_invocations_check():
            return await asyncio.gather(
                main_mod.perform_check(state2, claim_id),
                main_mod.perform_check(state2b, claim_id))
        results = asyncio.run(two_invocations_check())
        check("overlapping invocations check a link only once (claim)",
              sum(1 for x in results if isinstance(x, dict)) == 1
              and target.hits.get("/dead-claim", 0) == hits_before + 1,
              str(results)[:160])
        # Future claim blocks; expired claim allows.
        from datetime import datetime, timedelta, timezone
        future = (datetime.now(timezone.utc) + timedelta(seconds=60)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        state2.db.execute("UPDATE links SET checking_until=? WHERE id=?",
                          (future, claim_id))
        hits_before = target.hits["/dead-claim"]
        check("future checking_until claim blocks perform_check",
              asyncio.run(main_mod.perform_check(state2, claim_id)) is None
              and target.hits["/dead-claim"] == hits_before)
        state2.db.execute("UPDATE links SET checking_until=NULL WHERE id=?",
                          (claim_id,))

        # Outbox claim: overlapping flushers send once.
        now_iso = (datetime.now(timezone.utc) - timedelta(seconds=120)).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
        state2.db.execute(
            """INSERT INTO outbox(link_id, kind, dedupe_key, payload_json,
               next_attempt_at, created_at) VALUES(NULL, 'email', 'claim-test',
               ?, ?, ?)""",
            (json_lib.dumps({"to": "samir-test@gmail.com",
                             "subject": "Claim test", "body": "hi"}),
             now_iso, now_iso))
        state2.db.execute(
            "UPDATE outbox SET claimed_until=? WHERE dedupe_key='claim-test'",
            (future,))
        sent_before = len(sent2)
        out = asyncio.run(main_mod.process_outbox(state2))
        check("future claimed_until blocks outbox send",
              out["sent"] == 0 and len(sent2) == sent_before)
        state2.db.execute(
            "UPDATE outbox SET claimed_until=NULL WHERE dedupe_key='claim-test'")

        async def two_invocations_flush():
            return await asyncio.gather(main_mod.process_outbox(state2),
                                        main_mod.process_outbox(state2b))
        outs = asyncio.run(two_invocations_flush())
        check("overlapping invocations send outbox row only once (claim)",
              sum(o["sent"] for o in outs) == 1
              and len(sent2) == sent_before + 1, str(outs))

    # check-due-now respects site-password auth.
    os.environ["SITE_PASSWORD"] = "test-site-password"
    app3 = create_app(db_path=os.path.join(tmp, "serverless-auth.db"),
                      start_scheduler=False)
    client3 = TestClient(app3)
    check("check-due-now requires login when password set",
          client3.post("/api/check-due-now").status_code == 401)
    client3.post("/api/login", json={"password": "test-site-password"})
    check("check-due-now works after login",
          client3.post("/api/check-due-now").status_code == 200)
    os.environ.pop("SITE_PASSWORD", None)
    os.environ.pop("SERVERLESS_MODE", None)
    os.environ["CRON_WINDOW_SECONDS"] = "0"

    print("== Postgres (Neon) dialect ==")
    try:
        import pgserver
    except ImportError:
        pgserver = None
    if pgserver is None:
        print("  SKIP  pgserver not installed; live Postgres untested here "
              "(dialect translation unit checks above still ran)")
    else:
        pg = pgserver.get_server(os.path.join(tmp, "pgdata"))
        try:
            pg_uri = pg.get_uri()
            os.environ["SERVERLESS_MODE"] = "true"
            app_pg = create_app(database_url=pg_uri, start_scheduler=False)
            state_pg = app_pg.state.monitor
            check("Postgres dialect selected via DATABASE_URL",
                  state_pg.db.dialect == "postgres")
            sent_pg: list[dict] = []
            state_pg.email_sender = lambda to, subject, body, html=None: \
                sent_pg.append({"to": to, "subject": subject})
            state_pg.push_sender = lambda sub, payload, key, subject: None
            client_pg = TestClient(app_pg)
            client_pg.post("/api/settings/email",
                           json={"email": "samir-test@gmail.com"})
            main_mod.set_setting(state_pg, "email_verified", "true")
            r = client_pg.post("/api/links", json={
                "title": "PG Link", "url": target.url("/ok") + "?pg=1",
                "tags": "pg, test", "note": "postgres"})
            check("Postgres insert returns id", r.status_code in (200, 201)
                  and isinstance(r.json()["id"], int), r.text[:160])
            pg_id = r.json()["id"]
            r = client_pg.post("/api/links", json={"url": target.url("/ok") + "?pg=1"})
            check("Postgres duplicate detection", r.status_code == 409)
            client_pg.post(f"/api/links/{pg_id}/check-now")
            link = client_pg.get("/api/links").json()["links"][0]
            check("Postgres working transition + history + stats",
                  link["status"] == "working" and bool(link["first_working_at"])
                  and client_pg.get(f"/api/links/{pg_id}/history").json()["summary"]["total_checks"] >= 1
                  and client_pg.get("/api/stats").json()["working"] == 1)
            check("Postgres working alert emailed once",
                  len(sent_pg) == 1
                  and sent_pg[0]["subject"] == "Your Link Is Now Working!")
            # Resend settings key stored in Postgres (unverified save path).
            os.environ["RESEND_API_URL"] = "http://127.0.0.1:9"
            r = client_pg.post("/api/settings/resend-key",
                               json={"api_key": "re_pg_settings_key_wxyz"})
            check("Resend key saved in Postgres, masked only",
                  r.status_code == 200
                  and r.json()["resend_key_masked"] == "re_" + "•" * 8 + "wxyz"
                  and "re_pg_settings_key_wxyz" not in r.text)
            os.environ.pop("RESEND_API_URL", None)
            r = client_pg.post("/api/links/bulk", json={
                "text": "Bulk PG | " + target.url("/dead-pg-bulk")})
            check("Postgres bulk add + export + activity",
                  r.json()["added_count"] == 1
                  and len(client_pg.get("/api/export.json").json()["links"]) == 2
                  and "re_pg_settings_key_wxyz"
                  not in client_pg.get("/api/export.json").text
                  and len(client_pg.get("/api/activity").json()["activity"]) >= 2)
            # Schema creation/migration is idempotent on a second boot.
            app_pg2 = create_app(database_url=pg_uri, start_scheduler=False)
            pg_settings = client_pg.get("/api/settings").json()
            check("postgres database_persistent true",
                  pg_settings["database_persistent"] is True
                  and pg_settings["database_kind"] == "postgres")
            check("Postgres second boot: schema idempotent, data intact",
                  len(TestClient(app_pg2).get("/api/links").json()["links"]) == 2)
            os.environ.pop("SERVERLESS_MODE", None)
        finally:
            pg.cleanup()


    print("== guided setup steps + database permanence ==")
    # Local SQLite on a real disk is permanent; health reports it.
    local_settings = client.get("/api/settings").json()
    check("local sqlite database_persistent true",
          local_settings["database_persistent"] is True
          and local_settings["database_kind"] == "sqlite")
    health = client.get("/api/health").json()
    check("health reports database kind + persistence",
          health["database"] == "sqlite"
          and health["database_persistent"] is True)
    check("setup_step done when verified + provider configured",
          local_settings["setup_step"] == "done")

    # Samir's exact trap: Gmail saved, no Resend key / provider yet.
    smtp_env = {k: os.environ.pop(k) for k in
                ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME",
                 "SMTP_PASSWORD", "SMTP_FROM") if k in os.environ}
    os.environ.pop("RESEND_API_KEY", None)
    try:
        guided = TestClient(create_app(
            db_path=os.path.join(tmp, "guided.db"), start_scheduler=False))
        gs = guided.get("/api/settings").json()
        check("fresh setup_step is resend_key",
              gs["setup_step"] == "resend_key" and not gs["email_configured"])
        r = guided.post("/api/settings/email",
                        json={"email": "guided@gmail.com"})
        check("gmail saved before key: step stays resend_key",
              r.status_code == 200 and r.json()["setup_step"] == "resend_key"
              and r.json()["email_setup_state"] == "pending_verification")
        r = guided.post("/api/settings/email/send-verification")
        check("verify without provider: structured email_not_configured",
              r.status_code == 503
              and r.json()["detail"]["code"] == "email_not_configured"
              and "Step 1" in r.json()["detail"]["message"], r.text)
        r = guided.post("/api/settings/email/test")
        check("test without provider: structured email_not_configured",
              r.status_code == 503
              and r.json()["detail"]["code"] == "email_not_configured", r.text)
        check("no code sent yet: verification_code_sent false",
              guided.get("/api/settings").json()["verification_code_sent"] is False)
    finally:
        os.environ.update(smtp_env)

    # Provider configured (SMTP): gmail -> verify -> done transitions.
    gs = guided.get("/api/settings").json()
    check("provider added: setup_step advances to verify",
          gs["setup_step"] == "verify" and gs["email_configured"])
    r = guided.post("/api/settings/email/test")
    check("test before verify: structured gmail_not_verified",
          r.status_code == 422
          and r.json()["detail"]["code"] == "gmail_not_verified", r.text)
    sink_before = len(sink.messages)
    r = guided.post("/api/settings/email/send-verification")
    check("send verification after provider added", r.status_code == 200, r.text)
    check("verification_code_sent true after sending",
          guided.get("/api/settings").json()["verification_code_sent"] is True)
    wait_for(lambda: len(sink.messages) == sink_before + 1,
             desc="guided verification email in sink")
    r = guided.post("/api/settings/email/verify", json={"code": "000000"})
    check("wrong code: structured bad_code",
          r.status_code == 422
          and r.json()["detail"]["code"] == "bad_code", r.text)
    m = re.search(r"Verification code: (\d{6})", sink.messages[-1])
    r = guided.post("/api/settings/email/verify", json={"code": m.group(1)})
    check("verify completes setup: setup_step done",
          r.status_code == 200 and r.json()["setup_step"] == "done"
          and r.json()["verification_code_sent"] is False)

    # Provider configured but no Gmail yet: gmail step + gmail_missing.
    guided2 = TestClient(create_app(
        db_path=os.path.join(tmp, "guided2.db"), start_scheduler=False))
    check("provider ready, no gmail: setup_step gmail",
          guided2.get("/api/settings").json()["setup_step"] == "gmail")
    r = guided2.post("/api/settings/email/send-verification")
    check("verify without gmail: structured gmail_missing",
          r.status_code == 422
          and r.json()["detail"]["code"] == "gmail_missing", r.text)
    r = guided2.post("/api/settings/email/test")
    check("test without gmail: structured gmail_missing",
          r.status_code == 422
          and r.json()["detail"]["code"] == "gmail_missing", r.text)
    r = guided2.post("/api/settings/email", json={"email": "nope"})
    check("invalid gmail: structured invalid_email",
          r.status_code == 422
          and r.json()["detail"]["code"] == "invalid_email", r.text)

    # Serverless + SQLite fallback (Vercel before Neon): not persistent.
    os.environ["SERVERLESS_MODE"] = "true"
    try:
        serverless_client = TestClient(create_app(
            db_path=os.path.join(tmp, "serverless.db"),
            start_scheduler=False))
        ss = serverless_client.get("/api/settings").json()
        check("serverless sqlite database_persistent false",
              ss["database_persistent"] is False
              and ss["database_kind"] == "sqlite")
        sh = serverless_client.get("/api/health").json()
        check("health reports temporary database",
              sh["database"] == "sqlite"
              and sh["database_persistent"] is False)
    finally:
        os.environ.pop("SERVERLESS_MODE", None)

    # =====================================================================
    # Regression round 2026-12-28: live add-link 500 (is_site_local on
    # IPv4), live push VAPID PEM format, disconnect email, plain 500s.
    # =====================================================================
    print("== regression: public-IP SSRF check (add-link 500) ==")
    import ipaddress as _ip
    from app.checker import _is_blocked_ip, assert_public_url
    for addr, blocked in [
            ("8.8.8.8", False), ("1.1.1.1", False),
            ("93.184.216.34", False), ("2606:4700:4700::1111", False),
            ("2001:4860:4860::8888", False),
            ("192.168.1.1", True), ("10.0.0.5", True), ("172.16.0.1", True),
            ("127.0.0.1", True), ("169.254.1.1", True), ("100.64.0.1", True),
            ("224.0.0.1", True), ("0.0.0.0", True),
            ("::1", True), ("fe80::1", True), ("fd00::1", True),
            ("fec0::1", True), ("ff02::1", True), ("::", True)]:
        check(f"_is_blocked_ip {addr} -> {blocked}",
              _is_blocked_ip(_ip.ip_address(addr)) is blocked)

    # assert_public_url with a stubbed resolver (no real DNS/network).
    real_getaddrinfo = socket.getaddrinfo
    def fake_resolver(mapping):
        def _resolve(host, port, proto=0, *a, **kw):
            ip = mapping[host]
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sockaddr = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
            return [(family, socket.SOCK_STREAM, proto, "", sockaddr)]
        return _resolve
    try:
        socket.getaddrinfo = fake_resolver({
            "example.com": "93.184.216.34",
            "example.org": "2606:4700:4700::1111",
            "internal.example.com": "192.168.1.50",
        })
        asyncio.run(assert_public_url("https://example.com/page", False))
        check("assert_public_url allows public IPv4 host", True)
        asyncio.run(assert_public_url("https://example.org/page", False))
        check("assert_public_url allows public IPv6 host", True)
        asyncio.run(assert_public_url("https://8.8.8.8/page", False))
        check("assert_public_url allows literal public IPv4", True)
        for bad_url in ("https://internal.example.com/admin",
                        "https://192.168.1.1/admin",
                        "https://[fec0::1]/admin"):
            try:
                asyncio.run(assert_public_url(bad_url, False))
                was_blocked = False
            except UrlValidationError:
                was_blocked = True
            check(f"assert_public_url blocks {bad_url}", was_blocked)

        # End-to-end: add + bulk-add + check-now a PUBLIC link, SSRF on.
        os.environ["ALLOW_PRIVATE_URLS"] = "false"
        pub_app = create_app(db_path=os.path.join(tmp, "public.db"),
                             start_scheduler=False)
        pub_client = TestClient(pub_app)
        r = pub_client.post("/api/links", json={
            "title": "Example", "url": "https://example.com/"})
        check("add public link succeeds (was live 500)",
              r.status_code == 201, r.text[:200])
        pub_id = r.json()["id"]
        r = pub_client.post("/api/links/bulk", json={
            "text": "V6 | https://example.org/\n"
                    "Bad | https://internal.example.com/"})
        check("bulk add public link, private line skipped",
              r.json()["added_count"] == 1 and r.json()["skipped_count"] == 1,
              r.text[:200])
        import app.main as main_mod2
        from app.checker import CheckResult as _CR
        async def fake_check_url(url, **kw):
            return _CR(True, 200, 42, None, url, "Example Domain")
        real_check_url = main_mod2.check_url
        main_mod2.check_url = fake_check_url
        try:
            r = pub_client.post(f"/api/links/{pub_id}/check-now")
        finally:
            main_mod2.check_url = real_check_url
        check("check-now on public link works",
              r.status_code == 200 and r.json()["status"] == "working",
              r.text[:200])
        check("export contains public links",
              len(pub_client.get("/api/export.json").json()["links"]) == 2)
    finally:
        socket.getaddrinfo = real_getaddrinfo
        os.environ["ALLOW_PRIVATE_URLS"] = "true"

    print("== regression: real VAPID key format (live push failure) ==")
    from app import notifications as notif
    pub_key, priv_pem = notif.generate_vapid_pair()
    check("generated VAPID private key is PEM", "BEGIN PRIVATE KEY" in priv_pem)
    vapid_obj = notif.load_vapid(priv_pem)
    headers = vapid_obj.sign({"sub": "mailto:test@example.com",
                              "aud": "https://push.example.com"})
    check("stored PEM key loads + signs VAPID header",
          headers["Authorization"].startswith("vapid t=")
          and f"k={pub_key}" in headers["Authorization"])
    check("vapid_pair_usable accepts generated pair",
          notif.vapid_pair_usable(pub_key, priv_pem))
    check("vapid_pair_usable rejects garbage private key",
          not notif.vapid_pair_usable(pub_key, "not-a-key"))
    check("vapid_pair_usable rejects mismatched public key",
          not notif.vapid_pair_usable(
              notif.generate_vapid_pair()[0], priv_pem))
    # DER + raw base64url forms (env-supplied keys) load too.
    from cryptography.hazmat.primitives import serialization as _ser
    der_b64 = base64.urlsafe_b64encode(vapid_obj.private_key.private_bytes(
        _ser.Encoding.DER, _ser.PrivateFormat.PKCS8,
        _ser.NoEncryption())).decode().rstrip("=")
    check("DER base64url private key loads",
          notif.vapid_pair_usable(pub_key, der_b64))
    raw_b64 = base64.urlsafe_b64encode(
        vapid_obj.private_key.private_numbers().private_value
        .to_bytes(32, "big")).decode().rstrip("=")
    check("raw base64url private key loads",
          notif.vapid_pair_usable(pub_key, raw_b64))
    # send_push passes a loaded Vapid instance to pywebpush (stubbed HTTP
    # layer): signing happens for real, no network.
    import pywebpush as _pw
    captured = {}
    real_webpush = _pw.webpush
    def fake_webpush(**kw):
        captured.update(kw)
        captured["push_headers"] = kw.get("headers")
        captured["push_ttl"] = kw.get("ttl")
        captured["headers"] = kw["vapid_private_key"].sign(
            {"sub": kw["vapid_claims"]["sub"],
             "aud": "https://push.example.com"})
    _pw.webpush = fake_webpush
    try:
        notif.send_push(
            {"endpoint": "https://push.example.com/sub/abc",
             "keys": {"p256dh": "BAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0-P0A",
                      "auth": "AAECAwQFBgcICQoLDA0ODw"}},
            {"title": "t", "body": "b", "link_id": 7,
             "detected_at": "2026-12-28T03:45:00Z"},
            priv_pem, "mailto:test@example.com")
    finally:
        _pw.webpush = real_webpush
    check("send_push signs with stored PEM key (no deserialize error)",
          captured["headers"]["Authorization"].startswith("vapid t="))
    check("push sent with Urgency high + TTL + per-link Topic",
          captured["push_headers"] == {"Urgency": "high", "Topic": "link-7"}
          and captured["push_ttl"] == 3600, str(captured.get("push_headers")))
    check("push payload carries detected_at",
          '"detected_at": "2026-12-28T03:45:00Z"' in captured["data"])
    try:
        notif.send_push({"endpoint": "https://push.example.com/x"},
                        {"title": "t"}, "garbage-key", "mailto:test@example.com")
        raised = False
    except notif.InvalidVapidKey:
        raised = True
    check("send_push raises InvalidVapidKey on garbage key", raised)

    # Stored-then-reloaded through the DB (the live Neon TEXT path).
    vapid_app = create_app(db_path=os.path.join(tmp, "vapid.db"),
                           start_scheduler=False)
    vstate = vapid_app.state.monitor
    main_mod2.set_setting(vstate, "vapid_public_key", pub_key)
    main_mod2.set_setting(vstate, "vapid_private_key", priv_pem)
    pair = main_mod2.get_vapid_pair(vstate)
    check("DB-stored PEM pair reused without rotation",
          pair == (pub_key, priv_pem)
          and TestClient(vapid_app).get("/api/settings")
          .json()["push_needs_reenable"] is False)

    # Genuinely unusable stored pair: rotate, drop stale subs/outbox.
    rot_app = create_app(db_path=os.path.join(tmp, "vapid-rot.db"),
                         start_scheduler=False)
    rstate = rot_app.state.monitor
    main_mod2.set_setting(rstate, "vapid_public_key", pub_key)
    main_mod2.set_setting(rstate, "vapid_private_key", "corrupted-key-data")
    rstate.db.execute(
        "INSERT INTO push_subscriptions(endpoint, subscription_json, "
        "created_at, updated_at) VALUES(?, ?, ?, ?)",
        ("https://push.example.com/stale", "{}", "2026-01-01T00:00:00Z",
         "2026-01-01T00:00:00Z"))
    rstate.db.execute(
        "INSERT INTO outbox(link_id, kind, dedupe_key, payload_json, "
        "next_attempt_at, created_at) VALUES(NULL, 'push', 'stale-1', "
        "'{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')")
    new_pair = main_mod2.get_vapid_pair(rstate)
    rot_settings = TestClient(rot_app).get("/api/settings").json()
    check("unusable stored pair regenerated + usable",
          new_pair is not None and new_pair[0] != pub_key
          and notif.vapid_pair_usable(*new_pair))
    check("rotation removes stale subscriptions + pending push outbox",
          rot_settings["push_subscriptions"] == 0
          and rstate.db.query_one(
              "SELECT status FROM outbox WHERE dedupe_key='stale-1'")
          ["status"] == "failed")
    check("rotation surfaces push_needs_reenable in settings",
          rot_settings["push_needs_reenable"] is True)
    r = TestClient(rot_app).post("/api/push/subscribe", json={"subscription": {
        "endpoint": "https://push.example.com/sub/new",
        "keys": {"p256dh": "BAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8gISIjJCUmJygpKissLS4vMDEyMzQ1Njc4OTo7PD0-P0A",
                 "auth": "AAECAwQFBgcICQoLDA0ODw"}}})
    check("re-subscribe clears push_needs_reenable",
          r.status_code == 200
          and TestClient(rot_app).get("/api/settings")
          .json()["push_needs_reenable"] is False)
    r = TestClient(rot_app).post("/api/push/subscribe", json={"subscription": {
        "endpoint": "https://push.example.com/sub/bad",
        "keys": {"p256dh": "fake", "auth": "fake"}}})
    check("malformed push subscription rejected 422", r.status_code == 422)

    # Outbox: permanent push failure fails fast (one attempt, no retries).
    rstate.db.execute(
        "INSERT INTO outbox(link_id, kind, dedupe_key, payload_json, "
        "next_attempt_at, created_at) VALUES(NULL, 'push', 'perm-1', ?, "
        "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (json.dumps({"subscription_id": 999,
                     "subscription": {"endpoint": "https://push.example.com/x"},
                     "notification": {"title": "t"}}),))
    def bad_sender(sub, payload, key, subject):
        raise notif.InvalidVapidKey("Stored VAPID private key cannot be loaded")
    rstate.push_sender = bad_sender
    asyncio.run(main_mod2.process_outbox(rstate))
    perm_row = rstate.db.query_one(
        "SELECT status, attempts FROM outbox WHERE dedupe_key='perm-1'")
    check("permanent push failure fails fast in outbox",
          perm_row["status"] == "failed" and perm_row["attempts"] == 1)

    print("== disconnect email ==")
    # `guided` is verified + provider configured from the section above.
    gstate = guided.app.state.monitor
    for dedupe, to_addr in (("disc-1", "guided@gmail.com"),
                            ("disc-2", "someone-else@gmail.com")):
        gstate.db.execute(
            "INSERT INTO outbox(link_id, kind, dedupe_key, payload_json, "
            "next_attempt_at, created_at) VALUES(NULL, 'email', ?, ?, "
            "'2999-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
            (dedupe, json.dumps({"to": to_addr, "subject": "s",
                                 "body": "b"})))
    r = guided.delete("/api/settings/email")
    body = r.json()
    check("disconnect email clears address + verification",
          r.status_code == 200 and body["notification_email"] == ""
          and body["email_verified"] is False
          and body["email_setup_state"] == "no_email", r.text[:200])
    check("disconnect returns guided steps to gmail (provider kept)",
          body["setup_step"] == "gmail" and body["email_configured"] is True)
    check("disconnect drops only that address's pending email outbox",
          body["pending_emails_removed"] == 1
          and gstate.db.query_one(
              "SELECT COUNT(*) AS c FROM outbox WHERE dedupe_key='disc-1'")
          ["c"] == 0
          and gstate.db.query_one(
              "SELECT COUNT(*) AS c FROM outbox WHERE dedupe_key='disc-2'")
          ["c"] == 1)
    check("disconnect recorded in activity log",
          any(a["event"] == "email_disconnected"
              for a in guided.get("/api/activity").json()["activity"]))
    r = guided.delete("/api/settings/email")
    check("disconnect with nothing connected is a calm no-op",
          r.status_code == 200 and r.json()["pending_emails_removed"] == 0)
    # Reconnect flow works again end to end.
    guided.post("/api/settings/email", json={"email": "guided@gmail.com"})
    sink_before = len(sink.messages)
    r = guided.post("/api/settings/email/send-verification")
    check("reconnect: verification code sent again", r.status_code == 200)
    wait_for(lambda: len(sink.messages) == sink_before + 1,
             desc="reconnect verification email")
    m = re.search(r"Verification code: (\d{6})", sink.messages[-1])
    r = guided.post("/api/settings/email/verify", json={"code": m.group(1)})
    check("reconnect: verify completes setup again",
          r.status_code == 200 and r.json()["setup_step"] == "done")

    print("== plain 500 handling ==")
    boom_app = create_app(db_path=os.path.join(tmp, "boom.db"),
                          start_scheduler=False)
    @boom_app.get("/api/boom")
    async def _boom():
        raise RuntimeError("secret internal detail")
    boom_client = TestClient(boom_app, raise_server_exceptions=False)
    r = boom_client.get("/api/boom")
    check("unhandled API error returns structured internal_error JSON",
          r.status_code == 500
          and r.json()["detail"]["code"] == "internal_error"
          and r.json()["code"] == "internal_error"
          and "Something went wrong on the server" in
          r.json()["detail"]["message"]
          and "secret internal detail" not in r.text, r.text[:200])
    app_js = (ROOT / "app/static/app.js").read_text()
    index_html = (ROOT / "app/static/index.html").read_text()
    check("frontend never shows Request failed (500)",
          "Request failed (" not in app_js
          and "Something went wrong on the server" in app_js)
    check("disconnect email buttons present (dashboard + Settings)",
          "setupDisconnectBtn" in index_html
          and "disconnectEmailBtn" in index_html
          and "Disconnect email" in index_html)

    # ------------------------------------------------------------------
    # QA audit regressions: realistic-input edge cases
    # ------------------------------------------------------------------
    print("\n== QA audit edge cases ==")
    qa_app = create_app(db_path=os.path.join(tmp, "qa.db"),
                        start_scheduler=False)
    qa = TestClient(qa_app, raise_server_exceptions=False)
    r = qa.post("/api/links", json={"url": "https://exa mple.com/"})
    check("URL with spaces rejected with plain message",
          r.status_code == 422 and "spaces" in r.text, r.text[:160])
    r = qa.post("/api/links", json={
        "title": "বাংলা লিংক টেস্ট",
        "url": f"http://127.0.0.1:{target.port}/ok?x=1&y=2#frag"})
    check("Bangla title + port/query/fragment URL accepted",
          r.status_code == 201
          and r.json()["display_title"] == "বাংলা লিংক টেস্ট", r.text[:160])
    r = qa.post("/api/links", json={"url": "https://example.com/" + "a" * 2050})
    check("over-long URL rejected", r.status_code == 422, r.text[:160])
    for name, resp in [
            ("delete missing link 404", qa.delete("/api/links/99999")),
            ("pin missing link 404",
             qa.post("/api/links/99999/pin", json={"pinned": True})),
            ("history missing link 404", qa.get("/api/links/99999/history")),
            ("import garbage 422",
             qa.post("/api/import", json={"data": {"links": "nope"}})),
            ("bulk empty 422", qa.post("/api/links/bulk", json={"text": ""})),
            ("bad filter 422", qa.get("/api/links?filter=nope"))]:
        check(name, resp.status_code in (404, 422), resp.text[:160])
    r = qa.post("/api/import",
                json={"data": {"links": [1, "x", None, {"url": 123}]}})
    check("import garbage rows skipped, not crashed",
          r.status_code == 200 and r.json()["added_count"] == 0, r.text[:200])
    # Corrupted settings values must not 500 every request.
    qa_state = qa_app.state.monitor
    from app.main import set_setting
    set_setting(qa_state, "interval_seconds", "not-a-number")
    set_setting(qa_state, "connect_timeout_seconds", "99999")
    r = qa.get("/api/settings")
    check("corrupted settings fall back to safe values",
          r.status_code == 200 and r.json()["interval_seconds"] == 180
          and r.json()["connect_timeout_seconds"] == 60, r.text[:200])
    set_setting(qa_state, "interval_seconds", "180")
    set_setting(qa_state, "connect_timeout_seconds", "5")
    # Redirect hop to a private address is re-validated and blocked,
    # even when the first hop was public (SSRF via redirect).
    import httpx as _httpx
    from app import checker as _checker
    real_assert = _checker.assert_public_url
    calls = {"n": 0}
    async def fake_assert(url, allow_private=False):
        calls["n"] += 1
        if "127.0.0.1" in url:
            raise UrlValidationError(
                "Blocked: URL points to a private/local network address.")
    def handler(request):
        if "start" in str(request.url):
            return _httpx.Response(
                302, headers={"Location": "http://127.0.0.1:9/admin"})
        return _httpx.Response(200, text="should never reach here")
    real_client = _httpx.AsyncClient
    class MockClient(real_client):
        def __init__(self, *a, **kw):
            kw["transport"] = _httpx.MockTransport(handler)
            super().__init__(*a, **kw)
    _checker.assert_public_url = fake_assert
    _httpx.AsyncClient = MockClient
    result = None
    try:
        try:
            result = asyncio.run(_checker.check_url(
                "https://public.example/start", retries=0))
        except UrlValidationError as exc:
            result = _checker.CheckResult(False, None, None, str(exc), "")
    finally:
        _checker.assert_public_url = real_assert
        _httpx.AsyncClient = real_client
    check("redirect to private IP blocked at hop validation",
          not result.working and "private" in (result.error or "")
          and calls["n"] == 2, str(result))
    # Checker unexpected failure marks link, never raises to caller.
    from app import main as _main
    real_check = _main.check_url
    async def exploding_check(*a, **kw):
        raise RuntimeError("boom inside checker")
    _main.check_url = exploding_check
    try:
        link_id = qa.get("/api/links").json()["links"][0]["id"]
        r = qa.post(f"/api/links/{link_id}/check-now")
    finally:
        _main.check_url = real_check
    check("unexpected checker failure -> not-working, no 500",
          r.status_code == 200 and r.json()["status"] == "not_working"
          and "retry" in (r.json()["last_error"] or ""), r.text[:200])
    # Theme: BLACK AND GRAY; green ONLY for working links.
    style_css = (ROOT / "app/static/style.css").read_text()
    login_html = (ROOT / "app/static/login.html").read_text()
    app_js = (ROOT / "app/static/app.js").read_text()
    sw_js = (ROOT / "app/static/sw.js").read_text()
    check("theme has no colored orbs",
          all(s not in style_css + login_html + index_html for s in
              ("orb-blue", "orb-violet", "orb-red", "orb-green", "orb-deep",
               "rgba(40, 110, 255", "rgba(150, 80, 255")))
    check("theme base is black/gray",
          "--bg: #050606" in style_css and "#050606" in login_html)
    # CSS scan: every green token must sit in a working-status selector.
    green_tokens = ("--green", "34,255,136", "34, 255, 136", "#22ff88",
                    "#63ffb2", "#17e87c", "#5cffab", "#12e876")
    allowed = ("--green:", "--green-soft:", ".card.working",
               ".working .status-dot", ".badge.working", ".spark-ok",
               ".hist-dot.ok")
    offenders = []
    for block in re.findall(r"([^{}]+)\{([^{}]*)\}", style_css):
        selector, body = block[0].strip().split("\n")[-1].strip(), block[1]
        if any(t in body for t in green_tokens) and \
                not any(a in selector or a in body for a in allowed):
            offenders.append(selector)
    check("green only in working-link selectors", not offenders,
          str(offenders))
    check("no green in login/favicon/index chrome",
          all(t not in login_html + index_html
              + (ROOT / "app/static/favicon.svg").read_text()
              for t in ("#22ff88", "34,255,136", "5cffab", "12e876")))
    check("confetti + avatars are gray family",
          "#22ff88" not in app_js and "hsl(0 0%" in app_js
          and '"#ffffff", "#e8e8e8"' in app_js)
    from app import email_templates as _et
    _subj, _text, _html = _et.working_email(
        "T", "https://example.com", 200, 42, "28 December 2026, 9:45 AM BDT")
    check("working email carries BDT first-detected time",
          "28 December 2026, 9:45 AM BDT" in _text and "9:45 AM BDT" in _html)
    _v = _et.verification_email("123456", "https://example.com/verify")[2]
    _t = _et.test_email("Resend", "28 December 2026, 9:45 AM BDT")[2]
    check("email green only on WORKING badge/status",
          all(t not in _v + _t for t in ("#22ff88", "34,255,136", "17e87c"))
          and _html.count("WORKING") >= 2 and "#22ff88" in _html)
    # Notification timeliness: SW + scheduling + diffing render.
    check("SW skipWaiting/claim/timestamp/renotify/versioned",
          all(t in sw_js for t in ("skipWaiting", "clients.claim",
              "renotify: true", "timestamp", "detected_at", "SW_VERSION")))
    check("dashboard schedules check at exact next-due (clamped)",
          "scheduleCheckDue" in app_js and "Math.max(2000, Math.min(30000"
          in app_js and "setInterval(driveCheckDue, 30000)" not in app_js
          and "visibilitychange" in app_js)
    check("render diffing preserves unchanged card DOM",
          "cardSignatures" in app_js and "replaceWith" in app_js
          and '$("cards").innerHTML = state.links.map(cardHtml)' not in app_js)
    check("perf: reduced blur on coarse pointers + containment",
          "(pointer: coarse)" in style_css and "blur(8px)" in style_css
          and "content-visibility: auto" in style_css
          and "glow-green" not in style_css and "drift" not in style_css
          and "prefers-reduced-motion" in style_css)
    # Window loop flushes outbox as each check completes: a slow second
    # link must not delay the push for the link already WORKING.
    flush_app = create_app(db_path=os.path.join(tmp, "flush.db"),
                           start_scheduler=False)
    fstate = flush_app.state.monitor
    fstate.serverless = True
    now_iso = _main.iso(_main.utcnow())
    for url in ("https://fast.example/", "https://slow.example/"):
        fstate.db.execute(
            "INSERT INTO links(title,url,created_at,updated_at) "
            "VALUES('',?,?,?)", (url, now_iso, now_iso))
    order = []
    fstate.push_sender = lambda sub, payload, key, subject: order.append(
        ("push", payload.get("link_id")))
    real_perform = _main.perform_check
    async def fake_perform(state_, link_id):
        if link_id == 1:
            with state_.db.transaction() as conn:
                _main._enqueue_notifications(
                    state_, conn,
                    {"id": 1, "title": "Fast", "url": "https://fast.example/"},
                    _main.utcnow(), 200, 10)
            # need a subscription for push enqueue: inserted below instead
            return {"status": "working"}
        await asyncio.sleep(0.6)
        order.append(("slow-done", link_id))
        return {"status": "not_working"}
    fstate.db.execute(
        "INSERT INTO push_subscriptions(endpoint,subscription_json,"
        "created_at,updated_at) VALUES('https://push.example.com/x',?,?,?)",
        (json.dumps({"endpoint": "https://push.example.com/x",
                     "keys": {"p256dh": "x", "auth": "y"}}),
         now_iso, now_iso))
    _main.perform_check = fake_perform
    try:
        asyncio.run(_main.run_check_window(fstate, window_seconds=0,
                                           allow_sleep=False))
    finally:
        _main.perform_check = real_perform
    check("outbox flushed immediately, before slow check finishes",
          order and order[0][0] == "push" and ("slow-done", 2) in order,
          str(order))
    prow = fstate.db.query_one(
        "SELECT payload_json FROM outbox WHERE kind='push'")
    ppayload = json.loads(prow["payload_json"])["notification"]
    check("enqueued push payload has detected_at + BDT body",
          bool(ppayload.get("detected_at"))
          and "Detected:" in ppayload["body"] and "BDT" in ppayload["body"],
          str(ppayload))

    print(f"\nALL {len(PASSED)} CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
