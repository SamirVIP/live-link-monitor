"""Advanced Live Link Checker & Monitoring Website.

Single-user, server-side monitoring:
- The scheduler runs inside this process and only ever checks NOT WORKING links.
- Once a link is WORKING it is never checked again until manually reset.
- State lives in SQLite, so monitoring resumes from the DB after a restart.
- Notifications (email + Web Push) go through a transactional outbox so each
  first successful detection notifies exactly once, with retries.
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import hmac
import inspect
import io
import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import email_templates, notifications
from .checker import CheckResult, UrlValidationError, assert_public_url, check_url, validate_url_syntax
from .db import Database
from .timeutil import DHAKA, format_dhaka, iso, parse_iso, utcnow

log = logging.getLogger("live-link-monitor")
STATIC_DIR = Path(__file__).parent / "static"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

DEFAULT_SETTINGS = {
    "interval_seconds": "180",
    "connect_timeout_seconds": "5",
    "read_timeout_seconds": "10",
    "monitoring_paused": "false",
    "notification_email": "",
    "email_verified": "false",
    "email_enabled": "true",
    "sound_enabled": "true",
}


def _env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def api_error(status: int, code: str, message: str) -> HTTPException:
    """Structured error the UI can act on (jump to the right setup step)
    instead of only showing a toast. Shape: {"detail": {"code", "message"}}."""
    return HTTPException(status, {"code": code, "message": message})


@dataclass
class AppState:
    db: Database
    allow_private: bool = False
    site_password: str = ""
    session_secret: str = ""
    cron_secret: str = ""
    public_base_url: str = ""
    vapid_subject: str = "mailto:admin@example.com"
    start_scheduler: bool = True
    serverless: bool = False
    in_flight: set[int] = field(default_factory=set)
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(5))
    sse_queues: set[asyncio.Queue] = field(default_factory=set)
    outbox_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    tasks: set[asyncio.Task] = field(default_factory=set)
    # Test hooks: tests replace these with fakes. Production uses the real senders.
    email_sender: object = None   # callable(to, subject, body)
    push_sender: object = None    # callable(subscription, payload, private_key, subject)
    _vapid_cache: tuple[str, str] | None = None


# --------------------------------------------------------------------- settings

def get_settings(state: AppState) -> dict:
    rows = {r["key"]: r["value"] for r in state.db.query_all("SELECT key, value FROM settings")}
    merged = {**DEFAULT_SETTINGS, **rows}
    def _num(key, cast, lo, hi):
        # A corrupted/hand-edited setting must never 500 every request:
        # fall back to the default, clamped to the allowed range.
        try:
            return max(lo, min(hi, cast(merged[key])))
        except (TypeError, ValueError):
            return cast(DEFAULT_SETTINGS[key])
    return {
        # Endpoint enforces 30-600; clamp here only against absurd values.
        "interval_seconds": _num("interval_seconds", int, 1, 86400),
        "connect_timeout_seconds": _num("connect_timeout_seconds", float, 1, 60),
        "read_timeout_seconds": _num("read_timeout_seconds", float, 1, 60),
        "monitoring_paused": merged["monitoring_paused"] == "true",
        "notification_email": merged["notification_email"],
        "email_verified": merged["email_verified"] == "true",
        "email_enabled": merged["email_enabled"] == "true",
        "sound_enabled": merged.get("sound_enabled", "true") == "true",
    }


def set_setting(state: AppState, key: str, value: str) -> None:
    state.db.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def get_raw_setting(state: AppState, key: str) -> str | None:
    row = state.db.query_one("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else None


def delete_setting(state: AppState, key: str) -> None:
    state.db.execute("DELETE FROM settings WHERE key=?", (key,))


# ------------------------------------------------- Resend key in website settings
#
# The user can paste his Resend API key in Settings instead of using the
# RESEND_API_KEY environment variable. Resolution order for sending:
#   env RESEND_API_KEY  >  key saved in Settings  >  SMTP env  >  none.
# The full key is stored only in the DB (encrypted at rest when a server
# secret is available) and is NEVER returned to the frontend — only its
# masked last 4 characters and where it came from.

RESEND_KEY_SETTING = "resend_api_key"
RESEND_FROM_SETTING = "resend_from"


def _encryption_secret() -> str:
    """Server secret used to encrypt the saved key at rest ('' if none)."""
    return os.environ.get("SESSION_SECRET", "") or os.environ.get("SITE_PASSWORD", "")


def _fernet():
    secret = _encryption_secret()
    if not secret:
        return None
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(("llm-resend-key:" + secret).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def store_resend_key(state: AppState, api_key: str) -> bool:
    """Save the key in settings; returns True if encrypted at rest."""
    fernet = _fernet()
    if fernet is not None:
        stored = "enc:v1:" + fernet.encrypt(api_key.encode()).decode()
        encrypted = True
    else:
        # No server secret to derive an encryption key from. Stored plainly;
        # the Settings UI warns to set SITE_PASSWORD in this state.
        stored = "plain:v1:" + api_key
        encrypted = False
    set_setting(state, RESEND_KEY_SETTING, stored)
    set_setting(state, "resend_key_last4", api_key[-4:])
    return encrypted


def read_saved_resend_key(state: AppState) -> tuple[str | None, str]:
    """Return (key, state): state is 'none', 'ok', or 'unreadable'.

    'unreadable' means a key is saved but cannot be decrypted (the server
    secret changed since it was saved). Callers treat it as not configured
    and ask the user to paste the key again — never crash.
    """
    stored = get_raw_setting(state, RESEND_KEY_SETTING)
    if not stored:
        return None, "none"
    if stored.startswith("plain:v1:"):
        return stored[len("plain:v1:"):], "ok"
    if stored.startswith("enc:v1:"):
        fernet = _fernet()
        if fernet is None:
            return None, "unreadable"
        try:
            return fernet.decrypt(stored[len("enc:v1:"):].encode()).decode(), "ok"
        except Exception:
            return None, "unreadable"
    return None, "unreadable"


def mask_resend_key(api_key: str) -> str:
    return "re_" + "•" * 8 + api_key[-4:]


def effective_resend_from(state: AppState) -> tuple[str, str]:
    """(sender, source): env RESEND_FROM > Settings sender > default."""
    env_from = notifications.resend_env_from()
    if env_from:
        return env_from, "env"
    saved = (get_raw_setting(state, RESEND_FROM_SETTING) or "").strip()
    if saved:
        return saved, "settings"
    return notifications.DEFAULT_RESEND_FROM, "default"


def effective_resend_config(state: AppState) -> dict | None:
    """The Resend config sending should use right now, or None.

    Read fresh on every send so a key added/removed in Settings takes
    effect immediately, without restarting the server.
    """
    from_address, _ = effective_resend_from(state)
    env_key = notifications.resend_env_key()
    if env_key:
        return notifications.make_resend_config(env_key, from_address, source="env")
    saved_key, key_state = read_saved_resend_key(state)
    if key_state == "ok" and saved_key:
        return notifications.make_resend_config(saved_key, from_address,
                                                source="settings")
    return None


def resolve_email_sender(state: AppState):
    """Email sender callable: test hook if set, else the real sender bound
    to the effective Resend config (resolved per call, so Settings changes
    apply at once — including to queued outbox retries)."""
    if state.email_sender is not None:
        return state.email_sender

    def sender(to_address, subject, body, html=None):
        notifications.send_email(
            to_address, subject, body, html=html,
            resend_cfg=effective_resend_config(state))

    return sender


def resend_settings_status(state: AppState) -> dict:
    """Frontend-safe Resend status: source + masked key only, never the key."""
    env_key = notifications.resend_env_key()
    saved_key, key_state = read_saved_resend_key(state)
    from_address, from_source = effective_resend_from(state)
    status = {
        "resend_key_saved": key_state != "none",
        "resend_key_encrypted": (get_raw_setting(state, RESEND_KEY_SETTING) or "")
                                .startswith("enc:v1:"),
        "resend_key_verified": get_raw_setting(state, "resend_key_verify_state") or "",
        "resend_from": from_address,
        "resend_from_source": from_source,
        "resend_from_settings": (get_raw_setting(state, RESEND_FROM_SETTING) or ""),
        # Anyone who can open the site can change email settings unless a
        # site password is set — the UI shows a warning banner then.
        "security_warning": not state.site_password,
    }
    if env_key:
        status.update({
            "resend_key_source": "env",
            "resend_key_status": "env",
            "resend_key_masked": mask_resend_key(env_key),
            "resend_key_error": "",
        })
    elif key_state == "ok" and saved_key:
        status.update({
            "resend_key_source": "settings",
            "resend_key_status": "settings",
            "resend_key_masked": mask_resend_key(saved_key),
            "resend_key_error": "",
        })
    elif key_state == "unreadable":
        last4 = get_raw_setting(state, "resend_key_last4") or ""
        status.update({
            "resend_key_source": "none",
            "resend_key_status": "unreadable",
            "resend_key_masked": ("re_" + "•" * 8 + last4) if last4 else "",
            "resend_key_error": ("The saved Resend key could not be read "
                                 "(the server secret changed). Paste the key "
                                 "again to reconnect email."),
        })
    else:
        status.update({
            "resend_key_source": "none",
            "resend_key_status": "none",
            "resend_key_masked": "",
            "resend_key_error": "",
        })
    return status


# --------------------------------------------------------------------- links

def normalize_tags(raw) -> list[str]:
    """Accept a comma string or list; return clean deduped tags (max 10)."""
    if raw is None:
        return []
    parts = raw.split(",") if isinstance(raw, str) else list(raw)
    tags, seen = [], set()
    for part in parts:
        tag = " ".join(str(part).split())[:30].strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            tags.append(tag)
        if len(tags) >= 10:
            break
    return tags


def tags_of(row: dict) -> list[str]:
    return normalize_tags(row.get("tags") or "")


def normalize_url_for_dedupe(url: str) -> str:
    """Canonical form for duplicate detection: case-insensitive scheme/host,
    default ports dropped, trailing slash on the path ignored."""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        port = None
    path = parsed.path.rstrip("/") or "/"
    netloc = host + (f":{port}" if port else "")
    return f"{scheme}://{netloc}{path}" + (f"?{parsed.query}" if parsed.query else "")


def find_duplicate(state: AppState, url: str, exclude_id: int | None = None) -> dict | None:
    target = normalize_url_for_dedupe(url)
    for row in state.db.query_all("SELECT * FROM links"):
        if exclude_id is not None and row["id"] == exclude_id:
            continue
        if normalize_url_for_dedupe(row["url"]) == target:
            return row
    return None


def log_activity(state: AppState, event: str, message: str,
                 link_id: int | None = None, conn=None) -> None:
    """Append to the activity log (kept to the latest ~500 events)."""
    sql = "INSERT INTO activity_log(link_id, event, message, created_at) VALUES(?, ?, ?, ?)"
    params = (link_id, event, message[:300], iso(utcnow()))
    if conn is not None:
        conn.execute(sql, params)
        conn.execute(
            "DELETE FROM activity_log WHERE id NOT IN "
            "(SELECT id FROM activity_log ORDER BY id DESC LIMIT 500)")
    else:
        state.db.execute(sql, params)
        state.db.execute(
            "DELETE FROM activity_log WHERE id NOT IN "
            "(SELECT id FROM activity_log ORDER BY id DESC LIMIT 500)")


def display_name(row: dict) -> str:
    return (row.get("title") or "").strip() or row["url"]


def serialize_link(state: AppState, row: dict) -> dict:
    title = (row.get("title") or "").strip()
    paused = bool(row.get("paused"))
    next_check_in = None
    if row["status"] != "working" and not paused:
        if row.get("force_due") or not row["last_checked_at"]:
            next_check_in = 0
        else:
            interval = get_settings(state)["interval_seconds"]
            due = parse_iso(row["last_checked_at"]) + timedelta(seconds=interval)
            next_check_in = max(0, int((due - utcnow()).total_seconds()))
    return {
        "id": row["id"],
        "title": title,
        "display_title": title or row["url"],
        "title_is_auto": bool(row.get("title_is_auto")),
        "url": row["url"],
        "pinned": bool(row["pinned"]),
        "paused": paused,
        "tags": tags_of(row),
        "note": row.get("note") or "",
        "status": row["status"],
        "currently_checking": row["id"] in state.in_flight,
        "last_checked_at": row["last_checked_at"],
        "last_checked_bdt": format_dhaka(row["last_checked_at"]),
        "first_working_at": row["first_working_at"],
        "first_working_bdt": format_dhaka(row["first_working_at"]),
        "http_status": row["http_status"],
        "response_ms": row["response_ms"],
        "last_error": row["last_error"],
        "check_count": row["check_count"],
        "next_check_in_seconds": next_check_in,
        "email_notified_at": row["email_notified_at"],
        "created_at": row["created_at"],
        "created_bdt": format_dhaka(row["created_at"]),
        "updated_at": row["updated_at"],
    }


def fetch_link(state: AppState, link_id: int) -> dict | None:
    return state.db.query_one("SELECT * FROM links WHERE id=?", (link_id,))


def sort_links(rows: list[dict], sort: str) -> list[dict]:
    def ts(value: str | None) -> float:
        dt = parse_iso(value)
        return dt.timestamp() if dt else 0.0

    if sort == "recently_checked":
        return sorted(rows, key=lambda r: ts(r["last_checked_at"]), reverse=True)
    if sort == "recently_working":
        return sorted(rows, key=lambda r: (r["status"] == "working", ts(r["first_working_at"])),
                      reverse=True)
    # Default priority: pinned working, working, pinned not-working, not-working.
    def group(r: dict) -> int:
        if r["status"] == "working":
            return 0 if r["pinned"] else 1
        return 2 if r["pinned"] else 3

    def within(r: dict) -> float:
        if r["status"] == "working":
            return ts(r["first_working_at"]) or ts(r["last_checked_at"])
        return ts(r["last_checked_at"]) or ts(r["created_at"])

    return sorted(rows, key=lambda r: (group(r), -within(r), -r["id"]))


def compute_stats(state: AppState) -> dict:
    rows = state.db.query_all(
        "SELECT status, pinned, paused, force_due, last_checked_at, "
        "first_working_at, response_ms FROM links")
    settings = get_settings(state)
    now = utcnow()
    next_due = None
    if not settings["monitoring_paused"]:
        for r in rows:
            if r["status"] != "not_working" or r["paused"]:
                continue
            last = parse_iso(r["last_checked_at"])
            due = now if (last is None or r["force_due"]) else \
                last + timedelta(seconds=settings["interval_seconds"])
            if next_due is None or due < next_due:
                next_due = due
    # "Working today" = first detected since midnight Bangladesh time.
    dhaka_now = now.astimezone(DHAKA)
    day_start_utc = datetime(dhaka_now.year, dhaka_now.month, dhaka_now.day,
                             tzinfo=DHAKA).astimezone(timezone.utc)
    working_rows = [r for r in rows if r["status"] == "working"]
    responses = [r["response_ms"] for r in working_rows if r["response_ms"] is not None]
    history = state.db.query_one(
        "SELECT COUNT(*) AS total, COALESCE(SUM(working), 0) AS ok FROM check_history")
    return {
        "total": len(rows),
        "working": len(working_rows),
        "not_working": sum(1 for r in rows if r["status"] != "working"),
        "pinned": sum(1 for r in rows if r["pinned"]),
        "paused": sum(1 for r in rows if r["paused"]),
        "currently_checking": len(state.in_flight),
        "monitoring_active": not settings["monitoring_paused"],
        "interval_seconds": settings["interval_seconds"],
        "next_check_at": iso(next_due),
        "next_check_bdt": format_dhaka(next_due),
        "next_check_in_seconds": max(0, int((next_due - now).total_seconds())) if next_due else None,
        "server_time_bdt": format_dhaka(now),
        "working_today": sum(
            1 for r in rows
            if (parse_iso(r["first_working_at"]) or datetime.min.replace(tzinfo=timezone.utc))
            >= day_start_utc),
        "avg_response_ms": round(sum(responses) / len(responses)) if responses else None,
        "success_rate": round(100 * history["ok"] / history["total"], 1)
                        if history and history["total"] else None,
        "total_checks": history["total"] if history else 0,
    }


def broadcast(state: AppState, event: dict) -> None:
    for queue in list(state.sse_queues):
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass


# --------------------------------------------------------------------- VAPID

def get_vapid_pair(state: AppState) -> tuple[str, str] | None:
    """Env keys win; otherwise generate once and persist in the DB.

    The private key stays server-side (DB/env) and is never sent to the frontend.
    A stored pair is validated (private key loads + matches public key)
    before use. The live PEM pair stored before the load_vapid fix IS
    valid and keeps working — no rotation. Only a genuinely unusable DB
    pair is regenerated; subscriptions made against the old public key
    can never receive pushes from the new pair, so they are removed and
    Settings tells the user to re-enable notifications.
    """
    if state._vapid_cache:
        return state._vapid_cache
    env_public = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
    env_private = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
    if env_public and env_private:
        if notifications.vapid_pair_usable(env_public, env_private):
            state._vapid_cache = (env_public, env_private)
            return state._vapid_cache
        log.error("VAPID_PUBLIC_KEY/VAPID_PRIVATE_KEY env pair is unusable "
                  "(private key does not load or does not match public key); "
                  "falling back to the database pair.")
    db_public = get_raw_setting(state, "vapid_public_key")
    db_private = get_raw_setting(state, "vapid_private_key")
    if db_public and db_private:
        if notifications.vapid_pair_usable(db_public, db_private):
            state._vapid_cache = (db_public, db_private)
            return state._vapid_cache
        log.error("Stored VAPID keypair is unusable; regenerating it. "
                  "Existing push subscriptions are stale and will be removed.")
        state.db.execute("DELETE FROM push_subscriptions")
        state.db.execute(
            "UPDATE outbox SET status='failed', claimed_until=NULL, "
            "last_error='Push key was regenerated; subscription is stale.' "
            "WHERE kind='push' AND status='pending'")
        set_setting(state, "push_needs_reenable", "true")
        set_setting(state, "vapid_rotated_at", iso(utcnow()))
        log_activity(state, "push_key_rotated",
                     "Push notification key was regenerated; "
                     "notifications need re-enabling on each device")
    try:
        public, private = notifications.generate_vapid_pair()
    except Exception:
        log.exception("Could not generate VAPID keys; Web Push unavailable")
        return None
    set_setting(state, "vapid_public_key", public)
    set_setting(state, "vapid_private_key", private)
    state._vapid_cache = (public, private)
    return state._vapid_cache


# --------------------------------------------------------------------- checking

async def perform_check(state: AppState, link_id: int) -> dict | None:
    """Check one not-working link. Returns the updated link, or None if the
    link is already being checked / already working (never rechecked)."""
    if link_id in state.in_flight:
        return None
    row = fetch_link(state, link_id)
    if row is None or row["status"] == "working" or row.get("paused"):
        return None
    # Cross-invocation claim: overlapping serverless invocations (external
    # cron + dashboard + daily safety cron) must not double-check one link.
    # The conditional UPDATE is atomic on both SQLite and Postgres; only
    # the invocation that flips checking_until into the future proceeds.
    # The claim expires on its own if that invocation dies mid-check.
    claim_until = iso(utcnow() + timedelta(seconds=180))
    claimed = state.db.execute_rowcount(
        """UPDATE links SET checking_until=? WHERE id=?
           AND status='not_working' AND paused=0
           AND (checking_until IS NULL OR checking_until <= ?)""",
        (claim_until, link_id, iso(utcnow())))
    if not claimed:
        return None
    state.in_flight.add(link_id)
    broadcast(state, {"type": "checking", "link_id": link_id,
                      "stats": compute_stats(state)})
    settings = get_settings(state)
    url_snapshot = row["url"]
    try:
        async with state.semaphore:
            try:
                result = await check_url(
                    url_snapshot,
                    connect_timeout=settings["connect_timeout_seconds"],
                    read_timeout=settings["read_timeout_seconds"],
                    allow_private=state.allow_private,
                )
            except UrlValidationError as exc:
                result = CheckResult(False, None, None, str(exc), url_snapshot)
            except Exception:
                # A checker bug must mark the link not-working with a
                # readable error, never 500 the dashboard/cron or leave
                # the claim stuck until it expires.
                log.exception("Unexpected checker failure for link %s", link_id)
                result = CheckResult(False, None, None,
                                     "Check failed unexpectedly; will retry.",
                                     url_snapshot)
    finally:
        state.in_flight.discard(link_id)

    now = utcnow()
    now_iso = iso(now)
    transitioned = False
    with state.db.transaction() as conn:
        current = conn.execute("SELECT * FROM links WHERE id=?", (link_id,)).fetchone()
        if current is None:
            return None
        current = dict(current)
        # If the URL was edited or the link was reset/working/paused while we
        # were checking, this result belongs to the old state — discard it.
        if current["url"] != url_snapshot or current["status"] == "working" or current.get("paused"):
            conn.execute("UPDATE links SET checking_until=NULL WHERE id=?", (link_id,))
            return serialize_link(state, current)
        # Auto-title: fill an empty title from the page <title>; never
        # overwrite a title the user typed.
        auto_title = None
        if result.page_title and not (current.get("title") or "").strip():
            auto_title = result.page_title
        title_sql = ", title=?, title_is_auto=1" if auto_title else ""
        title_params = (auto_title,) if auto_title else ()
        if result.working:
            transitioned = True
            conn.execute(
                f"""UPDATE links SET status='working', last_checked_at=?, first_working_at=?,
                   http_status=?, response_ms=?, last_error=NULL, force_due=0, checking_until=NULL,
                   check_count=check_count+1, updated_at=?{title_sql} WHERE id=?""",
                (now_iso, now_iso, result.http_status, result.response_ms, now_iso,
                 *title_params, link_id))
            _enqueue_notifications(state, conn, current, now,
                                   result.http_status, result.response_ms,
                                   title_override=auto_title)
            log_activity(state, "working",
                         f"{auto_title or display_name(current)} is now WORKING",
                         link_id, conn=conn)
        else:
            conn.execute(
                f"""UPDATE links SET status='not_working', last_checked_at=?,
                   http_status=?, response_ms=?, last_error=?, force_due=0, checking_until=NULL,
                   check_count=check_count+1, updated_at=?{title_sql} WHERE id=?""",
                (now_iso, result.http_status, result.response_ms, result.error, now_iso,
                 *title_params, link_id))
        conn.execute(
            """INSERT INTO check_history(link_id, checked_at, working, http_status,
               response_ms, error) VALUES(?, ?, ?, ?, ?, ?)""",
            (link_id, now_iso, 1 if result.working else 0, result.http_status,
             result.response_ms, result.error))
        conn.execute(
            """DELETE FROM check_history WHERE link_id=? AND id NOT IN
               (SELECT id FROM check_history WHERE link_id=? ORDER BY id DESC LIMIT 100)""",
            (link_id, link_id))
    updated = fetch_link(state, link_id)
    serialized = serialize_link(state, updated)
    broadcast(state, {"type": "link_working" if transitioned else "link_updated",
                      "link": serialized, "stats": compute_stats(state)})
    if transitioned:
        log.info("Link %s (%s) is now WORKING", link_id, url_snapshot)
        # Kick the outbox immediately instead of waiting for its loop tick.
        # Serverless: no background tasks (the invocation may be frozen as
        # soon as it responds) — the window loop / endpoint flushes instead.
        if state.serverless:
            return serialized
        task = asyncio.create_task(process_outbox(state))
        state.tasks.add(task)
        task.add_done_callback(state.tasks.discard)
    return serialized


def _enqueue_notifications(state: AppState, conn, link_row: dict, detected_at,
                           http_status=None, response_ms=None, title_override=None) -> None:
    """Create outbox rows in the SAME transaction as the status change.

    This is what makes notifications exactly-once per successful detection:
    the transition and its notifications commit together or not at all, and a
    working link is never checked again, so it can never transition twice
    without a manual reset (which clears the flags).
    """
    title = title_override or display_name(link_row)
    detected_iso = iso(detected_at)
    detected_bdt = format_dhaka(detected_at)
    settings = get_settings(state)
    if settings["email_enabled"] and settings["email_verified"] and settings["notification_email"]:
        subject, text_body, html_body = email_templates.working_email(
            title, link_row["url"], http_status, response_ms, detected_bdt,
            dashboard_url=state.public_base_url)
        payload = {
            "to": settings["notification_email"],
            "subject": subject,
            "body": text_body,
            "html": html_body,
        }
        conn.execute(
            """INSERT OR IGNORE INTO outbox(link_id, kind, dedupe_key, payload_json,
               next_attempt_at, created_at) VALUES(?, 'email', ?, ?, ?, ?)""",
            (link_row["id"], f"email:{link_row['id']}:{detected_iso}",
             json.dumps(payload), detected_iso, detected_iso))
    subs = conn.execute("SELECT id, subscription_json FROM push_subscriptions").fetchall()
    for sub in subs:
        payload = {
            "subscription_id": sub["id"],
            "subscription": json.loads(sub["subscription_json"]),
            "notification": {
                "title": "Your link is now WORKING!",
                "body": f"{title}\n{link_row['url']}\nDetected: {detected_bdt}",
                "url": "/",
                "link_id": link_row["id"],
                # Exact detection moment: SW uses it as notification
                # timestamp so the bar shows when it turned working,
                # not whenever the push service delivered it.
                "detected_at": detected_iso,
                "detected_bdt": detected_bdt,
            },
        }
        conn.execute(
            """INSERT OR IGNORE INTO outbox(link_id, kind, dedupe_key, payload_json,
               next_attempt_at, created_at) VALUES(?, 'push', ?, ?, ?, ?)""",
            (link_row["id"], f"push:{link_row['id']}:{detected_iso}:{sub['id']}",
             json.dumps(payload), detected_iso, detected_iso))


def due_link_ids(state: AppState) -> list[int]:
    settings = get_settings(state)
    if settings["monitoring_paused"]:
        return []
    cutoff = iso(utcnow() - timedelta(seconds=settings["interval_seconds"]))
    rows = state.db.query_all(
        """SELECT id FROM links WHERE status='not_working' AND paused=0
           AND (checking_until IS NULL OR checking_until <= ?)
           AND (force_due=1 OR last_checked_at IS NULL OR last_checked_at <= ?)
           ORDER BY id""",
        (iso(utcnow()), cutoff))
    return [r["id"] for r in rows if r["id"] not in state.in_flight]


def next_due_in_seconds(state: AppState) -> int | None:
    """Seconds until the next not-working link is due (None = nothing to
    check: no such links, all paused, or monitoring paused)."""
    settings = get_settings(state)
    if settings["monitoring_paused"]:
        return None
    now = utcnow()
    best: float | None = None
    rows = state.db.query_all(
        """SELECT last_checked_at, force_due, checking_until FROM links
           WHERE status='not_working' AND paused=0""")
    for r in rows:
        last = parse_iso(r["last_checked_at"])
        due = now if (last is None or r["force_due"]) else \
            last + timedelta(seconds=settings["interval_seconds"])
        claim = parse_iso(r.get("checking_until"))
        if claim is not None and claim > due:
            due = claim
        delta = (due - now).total_seconds()
        if best is None or delta < best:
            best = delta
    return None if best is None else max(0, int(best))


async def check_due(state: AppState) -> dict:
    ids = due_link_ids(state)
    if ids:
        await asyncio.gather(*(perform_check(state, i) for i in ids),
                             return_exceptions=True)
    return {"checked": len(ids), "link_ids": ids,
            "paused": get_settings(state)["monitoring_paused"]}


async def run_check_window(state: AppState, window_seconds: float,
                           allow_sleep: bool = True) -> dict:
    """Serverless checking pass with an exact-timing window loop.

    Repeatedly: check every due link (due = last_checked + user interval,
    exactly), flush the notification outbox in the same invocation, then —
    if the next due time falls inside the remaining window — sleep until
    then and repeat. With an external cron calling every minute and a ~50s
    window, intervals from 30s to 10min are honoured within a few seconds
    even though each invocation is short-lived.
    """
    deadline = time.monotonic() + max(0.0, window_seconds)
    checked = became_working = emails_sent = pushes_sent = 0
    link_ids: list[int] = []
    while True:
        ids = due_link_ids(state)
        if ids:
            # Flush as EACH check completes: a slow target must not delay
            # the email/push for a link that already turned WORKING.
            tasks = {asyncio.create_task(perform_check(state, i)): i for i in ids}
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    link_id = tasks[task]
                    try:
                        result = task.result()
                    except Exception:
                        continue
                    if isinstance(result, dict):
                        checked += 1
                        link_ids.append(link_id)
                        if result.get("status") == "working":
                            became_working += 1
                            outbox = await process_outbox(state)
                            emails_sent += outbox.get("emails_sent", 0)
                            pushes_sent += outbox.get("pushes_sent", 0)
        outbox = await process_outbox(state)
        emails_sent += outbox.get("emails_sent", 0)
        pushes_sent += outbox.get("pushes_sent", 0)
        if not allow_sleep:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        next_in = next_due_in_seconds(state)
        if next_in is None or next_in > remaining:
            break
        # Sleep until the next link is due (small epsilon so it is due).
        await asyncio.sleep(min(remaining, next_in + 0.05))
    return {
        "checked": checked,
        "link_ids": link_ids,
        "became_working": became_working,
        "emails_sent": emails_sent,
        "pushes_sent": pushes_sent,
        "next_due_in_seconds": next_due_in_seconds(state),
        "paused": get_settings(state)["monitoring_paused"],
    }


# --------------------------------------------------------------------- outbox

def _call_email_sender(sender, to_address: str, subject: str, body: str,
                       html: str | None) -> None:
    """Call an email sender, passing html only if it accepts it.

    Production sender (notifications.send_email) takes html; simple test
    fakes with (to, subject, body) keep working.
    """
    try:
        params = inspect.signature(sender).parameters
    except (TypeError, ValueError):
        params = {}
    if "html" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD
                               for p in params.values()):
        sender(to_address, subject, body, html=html)
    else:
        sender(to_address, subject, body)


async def process_outbox(state: AppState) -> dict:
    """Send pending notifications with backoff. Safe to call concurrently."""
    if state.outbox_lock.locked():
        return {"sent": 0, "emails_sent": 0, "pushes_sent": 0,
                "failed": 0, "skipped": True}
    sent = failed = emails_sent = pushes_sent = 0
    async with state.outbox_lock:
        now_iso = iso(utcnow())
        rows = state.db.query_all(
            """SELECT * FROM outbox WHERE status='pending' AND next_attempt_at <= ?
               AND (claimed_until IS NULL OR claimed_until <= ?)
               ORDER BY id LIMIT 50""", (now_iso, now_iso))
        for row in rows:
            # Cross-invocation claim: only the invocation that flips
            # claimed_until into the future may send this row, so overlapping
            # cron/dashboard invocations cannot double-send. The claim
            # expires if the sender dies mid-send; the row is then retried.
            claimed = state.db.execute_rowcount(
                """UPDATE outbox SET claimed_until=? WHERE id=?
                   AND status='pending'
                   AND (claimed_until IS NULL OR claimed_until <= ?)""",
                (iso(utcnow() + timedelta(seconds=120)), row["id"], iso(utcnow())))
            if not claimed:
                continue
            payload = json.loads(row["payload_json"])
            try:
                if row["kind"] == "email":
                    sender = resolve_email_sender(state)
                    await asyncio.to_thread(_call_email_sender, sender, payload["to"],
                                            payload["subject"], payload["body"],
                                            payload.get("html"))
                else:
                    pair = get_vapid_pair(state)
                    if pair is None:
                        raise notifications.PushNotAvailable("Web Push is not available on the server.")
                    sender = state.push_sender or notifications.send_push
                    await asyncio.to_thread(sender, payload["subscription"],
                                            payload["notification"], pair[1], state.vapid_subject)
            except Exception as exc:
                status_code = getattr(getattr(exc, "response", None), "status_code", None)
                # Permanent failures must fail fast, not retry for hours
                # spamming logs: unusable VAPID key / push unavailable, and
                # key-deserialize errors from any sender path.
                permanent = isinstance(exc, notifications.PushNotAvailable) or (
                    row["kind"] == "push" and (
                        "deserialize" in str(exc).lower()
                        or "asn.1" in str(exc).lower()
                        or status_code in (400, 401, 403)))
                if permanent:
                    state.db.execute(
                        "UPDATE outbox SET status='failed', attempts=attempts+1, claimed_until=NULL, last_error=? WHERE id=?",
                        (str(exc)[:500], row["id"]))
                    log.error("Outbox %s (%s) permanent failure, not retrying: %s",
                              row["id"], row["kind"], exc)
                    failed += 1
                    continue
                if row["kind"] == "push" and status_code in (404, 410):
                    # Subscription expired/unsubscribed: delete it, don't retry.
                    sub_id = payload.get("subscription_id")
                    if sub_id:
                        state.db.execute("DELETE FROM push_subscriptions WHERE id=?", (sub_id,))
                    state.db.execute(
                        "UPDATE outbox SET status='failed', attempts=attempts+1, claimed_until=NULL, last_error=? WHERE id=?",
                        (f"Push subscription expired (HTTP {status_code}); removed.", row["id"]))
                    failed += 1
                    continue
                attempts = row["attempts"] + 1
                if attempts >= 8:
                    state.db.execute(
                        "UPDATE outbox SET status='failed', attempts=?, claimed_until=NULL, last_error=? WHERE id=?",
                        (attempts, str(exc)[:500], row["id"]))
                    failed += 1
                else:
                    backoff = min(3600, 30 * (2 ** attempts))
                    next_at = iso(utcnow() + timedelta(seconds=backoff))
                    state.db.execute(
                        "UPDATE outbox SET attempts=?, next_attempt_at=?, claimed_until=NULL, last_error=? WHERE id=?",
                        (attempts, next_at, str(exc)[:500], row["id"]))
                log.warning("Outbox %s (%s) attempt %s failed: %s",
                            row["id"], row["kind"], attempts, exc)
                continue
            sent_at = iso(utcnow())
            state.db.execute(
                "UPDATE outbox SET status='sent', attempts=attempts+1, claimed_until=NULL, sent_at=? WHERE id=?",
                (sent_at, row["id"]))
            if row["link_id"]:
                column = "email_notified_at" if row["kind"] == "email" else "push_notified_at"
                state.db.execute(f"UPDATE links SET {column}=? WHERE id=?",
                                 (sent_at, row["link_id"]))
            sent += 1
            if row["kind"] == "email":
                emails_sent += 1
            else:
                pushes_sent += 1
    return {"sent": sent, "emails_sent": emails_sent,
            "pushes_sent": pushes_sent, "failed": failed, "skipped": False}


async def scheduler_loop(state: AppState) -> None:
    log.info("Monitoring scheduler started")
    while True:
        try:
            ids = due_link_ids(state)
            for link_id in ids:
                task = asyncio.create_task(perform_check(state, link_id))
                state.tasks.add(task)
                task.add_done_callback(state.tasks.discard)
        except Exception:
            log.exception("Scheduler tick failed")
        await asyncio.sleep(2)


async def outbox_loop(state: AppState) -> None:
    while True:
        try:
            await process_outbox(state)
        except Exception:
            log.exception("Outbox loop failed")
        await asyncio.sleep(5)


# --------------------------------------------------------------------- auth

def make_session_cookie(state: AppState) -> str:
    expiry = str(int(time.time()) + 7 * 24 * 3600)  # 7 days
    sig = hmac.new(state.session_secret.encode(), expiry.encode(), hashlib.sha256).hexdigest()
    return f"{expiry}.{sig}"


def valid_session(state: AppState, request: Request) -> bool:
    if not state.site_password:
        return True
    cookie = request.cookies.get("llm_session", "")
    if "." not in cookie:
        return False
    expiry, sig = cookie.split(".", 1)
    expected = hmac.new(state.session_secret.encode(), expiry.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected) and expiry.isdigit() and int(expiry) > time.time()


# --------------------------------------------------------------------- API models

class LinkIn(BaseModel):
    title: str = ""
    url: str
    tags: str = ""
    note: str = ""


class LinkPatch(BaseModel):
    title: str | None = None
    url: str | None = None
    pinned: bool | None = None
    tags: str | None = None
    note: str | None = None
    paused: bool | None = None


class BulkIn(BaseModel):
    text: str
    tags: str = ""


class PauseIn(BaseModel):
    paused: bool


class ImportIn(BaseModel):
    data: dict | list


class PinIn(BaseModel):
    pinned: bool


class SettingsIn(BaseModel):
    interval_seconds: int | None = None
    connect_timeout_seconds: float | None = None
    read_timeout_seconds: float | None = None
    monitoring_paused: bool | None = None
    email_enabled: bool | None = None
    sound_enabled: bool | None = None


class EmailIn(BaseModel):
    email: str


class VerifyCodeIn(BaseModel):
    code: str


class ResendKeyIn(BaseModel):
    api_key: str
    from_address: str = ""


class ResendFromIn(BaseModel):
    from_address: str = ""


class PushSubscribeIn(BaseModel):
    subscription: dict


class PushUnsubscribeIn(BaseModel):
    endpoint: str


class LoginIn(BaseModel):
    password: str


# --------------------------------------------------------------------- app factory

def _serverless_mode() -> bool:
    """Vercel sets VERCEL=1; SERVERLESS_MODE=true forces it (tests/other hosts)."""
    return _env_bool("SERVERLESS_MODE") or bool(os.environ.get("VERCEL"))


def create_app(db_path: str | None = None, start_scheduler: bool = True,
               database_url: str | None = None) -> FastAPI:
    db = Database(db_path, database_url=database_url)
    site_password = os.environ.get("SITE_PASSWORD", "")
    session_secret = os.environ.get("SESSION_SECRET", "") or (
        hashlib.sha256(("llm:" + site_password).encode()).hexdigest() if site_password else "dev")
    state = AppState(
        db=db,
        allow_private=_env_bool("ALLOW_PRIVATE_URLS"),
        site_password=site_password,
        session_secret=session_secret,
        cron_secret=os.environ.get("CRON_SECRET", ""),
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "").rstrip("/"),
        vapid_subject=os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com"),
        start_scheduler=start_scheduler,
        serverless=_serverless_mode(),
    )
    if state.allow_private:
        log.warning("ALLOW_PRIVATE_URLS=true — SSRF protection for private addresses is OFF (local testing only)")

    def database_info() -> dict:
        """Permanence of the storage behind this deployment.

        Postgres (Neon via DATABASE_URL) is permanent everywhere. SQLite on
        a real disk (local/Render) is permanent. SQLite in serverless mode
        is the ephemeral /tmp fallback used before Neon is connected on
        Vercel — settings/links can vanish between instances, so the UI
        must warn loudly instead of letting states look inconsistent."""
        kind = state.db.dialect
        persistent = kind == "postgres" or not state.serverless
        return {"database_kind": kind, "database_persistent": persistent}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = []
        # Serverless (Vercel): no background loops — invocations are driven
        # by the external cron + dashboard check-due-now calls instead.
        if state.start_scheduler and not state.serverless:
            tasks = [asyncio.create_task(scheduler_loop(state)),
                     asyncio.create_task(outbox_loop(state))]
        yield
        for task in tasks:
            task.cancel()

    app = FastAPI(title="Live Link Monitor", lifespan=lifespan)
    app.state.monitor = state

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception):
        # Never leak a bare "Internal Server Error" / stack trace to the
        # user: log the traceback server-side, return structured JSON the
        # frontend turns into a plain sentence.
        log.exception("Unhandled error on %s %s", request.method,
                      request.url.path)
        message = ("Something went wrong on the server. Try again; if it "
                   "keeps happening, tell Muse the time.")
        return JSONResponse(
            {"detail": {"code": "internal_error", "message": message},
             "code": "internal_error"},
            status_code=500)

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        public = (
            path in ("/login", "/api/login", "/api/logout", "/api/health",
                     "/verify-email", "/favicon.svg", "/manifest.json")
            or path.startswith("/api/internal/")
        )
        if state.site_password and not public and not valid_session(state, request):
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Login required."}, status_code=401)
            return RedirectResponse("/login", status_code=302)
        return await call_next(request)

    # ---- pages / static ----
    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/login", include_in_schema=False)
    async def login_page():
        if not state.site_password:
            return RedirectResponse("/", status_code=302)
        return FileResponse(STATIC_DIR / "login.html")

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker():
        return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript",
                            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})

    @app.get("/manifest.json", include_in_schema=False)
    async def manifest():
        return FileResponse(STATIC_DIR / "manifest.json", media_type="application/json")

    @app.get("/favicon.svg", include_in_schema=False)
    async def favicon():
        return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    # ---- auth ----
    @app.post("/api/login")
    async def login(body: LoginIn, request: Request):
        if not state.site_password:
            return {"ok": True, "auth_required": False}
        if not hmac.compare_digest(body.password, state.site_password):
            await asyncio.sleep(0.5)
            raise HTTPException(401, "Wrong password. Check it and try again.")
        response = JSONResponse({"ok": True})
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie("llm_session", make_session_cookie(state), max_age=7 * 24 * 3600,
                            httponly=True, samesite="lax", secure=secure, path="/")
        return response

    @app.post("/api/logout")
    async def logout():
        response = JSONResponse({"ok": True})
        response.delete_cookie("llm_session", path="/")
        return response

    @app.get("/api/health")
    async def health():
        info = database_info()
        return {"ok": True, "time_bdt": format_dhaka(utcnow()),
                "database": info["database_kind"],
                "database_persistent": info["database_persistent"]}

    # ---- links ----
    def all_tags_summary() -> list[dict]:
        counts: dict[str, dict] = {}
        for row in state.db.query_all("SELECT tags FROM links"):
            for tag in tags_of(row):
                entry = counts.setdefault(tag.lower(), {"tag": tag, "count": 0})
                entry["count"] += 1
        return sorted(counts.values(), key=lambda e: (-e["count"], e["tag"].lower()))

    @app.get("/api/links")
    async def list_links(search: str = "", filter: str = "all", sort: str = "priority",
                         tag: str = ""):
        rows = state.db.query_all("SELECT * FROM links")
        if filter == "working":
            rows = [r for r in rows if r["status"] == "working"]
        elif filter == "not_working":
            rows = [r for r in rows if r["status"] != "working"]
        elif filter == "pinned":
            rows = [r for r in rows if r["pinned"]]
        elif filter == "paused":
            rows = [r for r in rows if r["paused"]]
        elif filter != "all":
            raise HTTPException(422, "filter must be all, working, not_working, pinned, or paused.")
        if sort not in ("priority", "recently_checked", "recently_working"):
            raise HTTPException(422, "sort must be priority, recently_checked, or recently_working.")
        if tag.strip():
            wanted = tag.strip().lower()
            rows = [r for r in rows if wanted in [t.lower() for t in tags_of(r)]]
        if search.strip():
            needle = search.strip().lower()
            rows = [r for r in rows
                    if needle in (r["title"] or "").lower()
                    or needle in r["url"].lower()
                    or needle in (r.get("note") or "").lower()
                    or any(needle in t.lower() for t in tags_of(r))]
        rows = sort_links(rows, sort)
        return {"links": [serialize_link(state, r) for r in rows],
                "stats": compute_stats(state), "tags": all_tags_summary()}

    async def insert_link(title: str, url: str, tags: list[str], note: str,
                          pinned: bool = False, paused: bool = False) -> int:
        now = iso(utcnow())
        link_id = state.db.execute(
            """INSERT INTO links(title, url, tags, note, pinned, paused, status,
               created_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, 'not_working', ?, ?)""",
            (title.strip()[:200], url, ",".join(tags), note.strip()[:500],
             1 if pinned else 0, 1 if paused else 0, now, now))
        row = fetch_link(state, link_id)
        log_activity(state, "added", f"Added {display_name(row)}", link_id)
        return link_id

    @app.post("/api/links", status_code=201)
    async def add_link(body: LinkIn):
        try:
            url = validate_url_syntax(body.url)
            await assert_public_url(url, state.allow_private)
        except UrlValidationError as exc:
            raise HTTPException(422, str(exc))
        duplicate = find_duplicate(state, url)
        if duplicate is not None:
            raise HTTPException(
                409, f"This link is already being monitored as "
                     f"\"{display_name(duplicate)}\" — duplicates are not added.")
        link_id = await insert_link(body.title, url, normalize_tags(body.tags), body.note)
        link = serialize_link(state, fetch_link(state, link_id))
        broadcast(state, {"type": "link_updated", "link": link, "stats": compute_stats(state)})
        return link

    @app.post("/api/links/bulk")
    async def bulk_add(body: BulkIn):
        """Paste many lines: 'URL' or 'Title | URL'. Duplicates and invalid
        lines are skipped with reasons; the rest are added."""
        shared_tags = normalize_tags(body.tags)
        lines = [ln.strip() for ln in body.text.splitlines() if ln.strip()]
        if not lines:
            raise HTTPException(422, "Paste at least one URL, one per line.")
        if len(lines) > 200:
            raise HTTPException(422, "Bulk add is limited to 200 lines at a time.")
        added, skipped = [], []
        for line in lines:
            if "|" in line:
                title, _, raw_url = line.partition("|")
                title, raw_url = title.strip(), raw_url.strip()
            else:
                title, raw_url = "", line
            try:
                url = validate_url_syntax(raw_url)
                await assert_public_url(url, state.allow_private)
            except UrlValidationError as exc:
                skipped.append({"line": line, "reason": str(exc)})
                continue
            duplicate = find_duplicate(state, url)
            if duplicate is not None:
                skipped.append({"line": line,
                                "reason": f"Already monitored as \"{display_name(duplicate)}\""})
                continue
            link_id = await insert_link(title, url, shared_tags, "")
            added.append(serialize_link(state, fetch_link(state, link_id)))
        if added:
            broadcast(state, {"type": "links_changed", "stats": compute_stats(state)})
        return {"added": added, "added_count": len(added),
                "skipped": skipped, "skipped_count": len(skipped)}

    @app.post("/api/links/check-all")
    async def check_all_now():
        """Check every not-working, non-paused link right now.
        Working links are never touched; paused links stay paused."""
        rows = state.db.query_all(
            "SELECT id FROM links WHERE status='not_working' AND paused=0 ORDER BY id")
        ids = [r["id"] for r in rows if r["id"] not in state.in_flight]
        if ids:
            await asyncio.gather(*(perform_check(state, i) for i in ids),
                                 return_exceptions=True)
        if state.serverless:
            await process_outbox(state)
        broadcast(state, {"type": "links_changed", "stats": compute_stats(state)})
        return {"checked": len(ids), "link_ids": ids, "stats": compute_stats(state)}

    @app.patch("/api/links/{link_id}")
    async def edit_link(link_id: int, body: LinkPatch):
        row = fetch_link(state, link_id)
        if row is None:
            raise HTTPException(404, "Link not found.")
        now = iso(utcnow())
        if body.url is not None and body.url.strip() != row["url"]:
            try:
                url = validate_url_syntax(body.url)
                await assert_public_url(url, state.allow_private)
            except UrlValidationError as exc:
                raise HTTPException(422, str(exc))
            # A new URL is a different link: reset status + notification flags.
            # An auto-detected title belonged to the old page, so clear it
            # (unless the user is also setting a title in this same edit).
            clear_auto = bool(row.get("title_is_auto")) and body.title is None
            with state.db.transaction() as conn:
                conn.execute(
                    f"""UPDATE links SET url=?, status='not_working', last_checked_at=NULL, checking_until=NULL,
                       first_working_at=NULL, http_status=NULL, response_ms=NULL,
                       last_error=NULL, email_notified_at=NULL, push_notified_at=NULL,
                       force_due=1{", title='', title_is_auto=0" if clear_auto else ""},
                       updated_at=? WHERE id=?""", (url, now, link_id))
                conn.execute("DELETE FROM outbox WHERE link_id=? AND status='pending'", (link_id,))
        if body.title is not None:
            # A user-typed title is theirs: auto-title will never replace it.
            state.db.execute(
                "UPDATE links SET title=?, title_is_auto=0, updated_at=? WHERE id=?",
                (body.title.strip()[:200], now, link_id))
        if body.tags is not None:
            state.db.execute("UPDATE links SET tags=?, updated_at=? WHERE id=?",
                             (",".join(normalize_tags(body.tags)), now, link_id))
        if body.note is not None:
            state.db.execute("UPDATE links SET note=?, updated_at=? WHERE id=?",
                             (body.note.strip()[:500], now, link_id))
        if body.pinned is not None:
            state.db.execute("UPDATE links SET pinned=?, updated_at=? WHERE id=?",
                             (1 if body.pinned else 0, now, link_id))
        if body.paused is not None:
            await apply_pause(link_id, body.paused)
        log_activity(state, "edited", f"Edited {display_name(fetch_link(state, link_id))}",
                     link_id)
        link = serialize_link(state, fetch_link(state, link_id))
        broadcast(state, {"type": "link_updated", "link": link, "stats": compute_stats(state)})
        return link

    @app.delete("/api/links/{link_id}")
    async def delete_link(link_id: int):
        row = fetch_link(state, link_id)
        if row is None:
            raise HTTPException(404, "Link not found.")
        with state.db.transaction() as conn:
            conn.execute("DELETE FROM outbox WHERE link_id=?", (link_id,))
            conn.execute("DELETE FROM check_history WHERE link_id=?", (link_id,))
            conn.execute("DELETE FROM links WHERE id=?", (link_id,))
        log_activity(state, "deleted", f"Deleted {display_name(row)}")
        broadcast(state, {"type": "link_deleted", "link_id": link_id,
                          "stats": compute_stats(state)})
        return {"ok": True}

    @app.post("/api/links/{link_id}/pin")
    async def pin_link(link_id: int, body: PinIn):
        if fetch_link(state, link_id) is None:
            raise HTTPException(404, "Link not found.")
        state.db.execute("UPDATE links SET pinned=?, updated_at=? WHERE id=?",
                         (1 if body.pinned else 0, iso(utcnow()), link_id))
        link = serialize_link(state, fetch_link(state, link_id))
        broadcast(state, {"type": "link_updated", "link": link, "stats": compute_stats(state)})
        return link

    async def apply_pause(link_id: int, paused: bool) -> dict:
        row = fetch_link(state, link_id)
        # Resume makes a not-working link due immediately (force_due), but a
        # working link stays working and is still never rechecked.
        force = 1 if (not paused and row["status"] != "working") else 0
        state.db.execute(
            "UPDATE links SET paused=?, force_due=?, updated_at=? WHERE id=?",
            (1 if paused else 0, force, iso(utcnow()), link_id))
        log_activity(state, "paused" if paused else "resumed",
                     f"{'Paused' if paused else 'Resumed'} {display_name(row)}", link_id)
        return fetch_link(state, link_id)

    @app.post("/api/links/{link_id}/pause")
    async def pause_link(link_id: int, body: PauseIn):
        if fetch_link(state, link_id) is None:
            raise HTTPException(404, "Link not found.")
        link = serialize_link(state, await apply_pause(link_id, body.paused))
        broadcast(state, {"type": "link_updated", "link": link, "stats": compute_stats(state)})
        return link

    @app.post("/api/links/{link_id}/check-now")
    async def check_now(link_id: int):
        row = fetch_link(state, link_id)
        if row is None:
            raise HTTPException(404, "Link not found.")
        if row["status"] == "working":
            raise HTTPException(409, "This link is already WORKING and is never rechecked. "
                                     "Reset it first if you want monitoring to start again.")
        if row.get("paused"):
            raise HTTPException(409, "This link is paused. Resume it to start checking again.")
        if link_id in state.in_flight:
            raise HTTPException(409, "This link is already being checked.")
        result = await perform_check(state, link_id)
        if state.serverless:
            await process_outbox(state)
        return result or serialize_link(state, fetch_link(state, link_id))

    @app.post("/api/links/{link_id}/reset")
    async def reset_link(link_id: int):
        row = fetch_link(state, link_id)
        if row is None:
            raise HTTPException(404, "Link not found.")
        now = iso(utcnow())
        with state.db.transaction() as conn:
            conn.execute(
                """UPDATE links SET status='not_working', last_checked_at=NULL, checking_until=NULL,
                   first_working_at=NULL, http_status=NULL, response_ms=NULL,
                   last_error=NULL, email_notified_at=NULL, push_notified_at=NULL,
                   force_due=1, updated_at=? WHERE id=?""", (now, link_id))
            conn.execute("DELETE FROM outbox WHERE link_id=? AND status='pending'", (link_id,))
            # History is a log and survives the reset; the reset itself is
            # recorded in the activity log.
            log_activity(state, "reset", f"Reset {display_name(row)} — monitoring again",
                         link_id, conn=conn)
        link = serialize_link(state, fetch_link(state, link_id))
        broadcast(state, {"type": "link_updated", "link": link, "stats": compute_stats(state)})
        return link

    @app.get("/api/links/{link_id}/history")
    async def link_history(link_id: int):
        row = fetch_link(state, link_id)
        if row is None:
            raise HTTPException(404, "Link not found.")
        rows = state.db.query_all(
            "SELECT * FROM check_history WHERE link_id=? ORDER BY id DESC LIMIT 100",
            (link_id,))
        total = len(rows)
        ok = sum(1 for r in rows if r["working"])
        responses = [r["response_ms"] for r in rows if r["response_ms"] is not None]
        return {
            "link_id": link_id,
            "summary": {
                "total_checks": total,
                "successful_checks": ok,
                "success_rate": round(100 * ok / total, 1) if total else None,
                "avg_response_ms": round(sum(responses) / len(responses)) if responses else None,
            },
            "history": [{
                "checked_at": r["checked_at"],
                "checked_bdt": format_dhaka(r["checked_at"]),
                "working": bool(r["working"]),
                "http_status": r["http_status"],
                "response_ms": r["response_ms"],
                "error": r["error"],
            } for r in rows],
        }

    @app.get("/api/activity")
    async def activity(limit: int = 50):
        limit = max(1, min(limit, 200))
        rows = state.db.query_all(
            "SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,))
        return {"activity": [{
            "id": r["id"], "link_id": r["link_id"], "event": r["event"],
            "message": r["message"], "created_at": r["created_at"],
            "created_bdt": format_dhaka(r["created_at"]),
        } for r in rows]}

    # ---- export / import (links only — never secrets or subscriptions) ----
    def export_payload() -> dict:
        rows = state.db.query_all("SELECT * FROM links ORDER BY id")
        return {
            "app": "live-link-monitor",
            "version": 1,
            "exported_at": iso(utcnow()),
            "links": [{
                "title": r["title"], "url": r["url"], "tags": tags_of(r),
                "note": r.get("note") or "", "pinned": bool(r["pinned"]),
                "paused": bool(r.get("paused")), "status": r["status"],
                "first_working_at": r["first_working_at"],
                "last_checked_at": r["last_checked_at"],
                "http_status": r["http_status"], "response_ms": r["response_ms"],
                "check_count": r["check_count"],
            } for r in rows],
        }

    @app.get("/api/export.json")
    async def export_json():
        return Response(
            json.dumps(export_payload(), indent=2), media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="live-link-monitor-links.json"'})

    @app.get("/api/export.csv")
    async def export_csv():
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["title", "url", "tags", "note", "pinned", "paused", "status",
                         "first_working_bdt", "last_checked_bdt", "http_status",
                         "response_ms", "check_count"])
        for link in export_payload()["links"]:
            writer.writerow([link["title"], link["url"], ",".join(link["tags"]),
                             link["note"], link["pinned"], link["paused"], link["status"],
                             format_dhaka(link["first_working_at"]) or "",
                             format_dhaka(link["last_checked_at"]) or "",
                             link["http_status"] or "", link["response_ms"] or "",
                             link["check_count"]])
        return Response(
            buffer.getvalue(), media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="live-link-monitor-links.csv"'})

    @app.post("/api/import")
    async def import_links(body: ImportIn):
        data = body.data
        items = data.get("links") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise HTTPException(422, "Import file must be an exported JSON with a 'links' list.")
        if len(items) > 500:
            raise HTTPException(422, "Import is limited to 500 links at a time.")
        added, skipped = 0, []
        for item in items:
            if not isinstance(item, dict) or not item.get("url"):
                skipped.append({"line": str(item)[:120], "reason": "Missing URL"})
                continue
            try:
                url = validate_url_syntax(str(item["url"]))
                await assert_public_url(url, state.allow_private)
            except UrlValidationError as exc:
                skipped.append({"line": str(item["url"]), "reason": str(exc)})
                continue
            if find_duplicate(state, url) is not None:
                skipped.append({"line": url, "reason": "Already monitored"})
                continue
            link_id = await insert_link(
                str(item.get("title") or ""), url, normalize_tags(item.get("tags")),
                str(item.get("note") or ""), pinned=bool(item.get("pinned")),
                paused=bool(item.get("paused")))
            # Restore recorded state so a backup comes back as it was. A
            # restored WORKING link stays working (never rechecked), exactly
            # like before the export.
            if item.get("status") == "working":
                state.db.execute(
                    """UPDATE links SET status='working', first_working_at=?,
                       last_checked_at=?, http_status=?, response_ms=?,
                       check_count=? WHERE id=?""",
                    (item.get("first_working_at") or iso(utcnow()),
                     item.get("last_checked_at"), item.get("http_status"),
                     item.get("response_ms"), int(item.get("check_count") or 0), link_id))
            added += 1
        if added:
            log_activity(state, "imported", f"Imported {added} link(s)")
            broadcast(state, {"type": "links_changed", "stats": compute_stats(state)})
        return {"added_count": added, "skipped": skipped, "skipped_count": len(skipped)}

    @app.get("/api/stats")
    async def stats():
        return compute_stats(state)

    # ---- live updates (SSE) ----
    @app.get("/api/events")
    async def events(request: Request):
        if state.serverless:
            # No long-lived connections on serverless. 204 tells EventSource
            # to stop reconnecting; the frontend's 5s polling takes over.
            return Response(status_code=204)
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        state.sse_queues.add(queue)

        async def stream():
            try:
                yield f"data: {json.dumps({'type': 'stats', 'stats': compute_stats(state)})}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=15)
                        yield f"data: {json.dumps(event)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
            finally:
                state.sse_queues.discard(queue)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    # ---- settings ----
    def settings_payload() -> dict:
        s = get_settings(state)
        # Which provider is active — never the key/password itself.
        cfg = effective_resend_config(state)
        s["email_provider"] = notifications.email_provider(cfg)
        s["email_provider_label"] = notifications.email_provider_label(cfg)
        s["email_configured"] = notifications.email_provider(cfg) is not None
        s["smtp_configured"] = notifications.smtp_config() is not None
        s["resend_configured"] = cfg is not None
        s.update(resend_settings_status(state))
        # Drives the dashboard Gmail setup card.
        if not s["notification_email"]:
            s["email_setup_state"] = "no_email"
        elif not s["email_verified"]:
            s["email_setup_state"] = "pending_verification"
        else:
            s["email_setup_state"] = "verified"
        # Guided setup state machine — the single source of truth for the
        # step UI on the dashboard card and in Settings. Order matters:
        # a Gmail saved before the Resend key exists still reports
        # "resend_key" as the current step, so the user is guided to the
        # missing piece instead of hitting dead-end errors.
        if not s["email_configured"]:
            s["setup_step"] = "resend_key"
        elif not s["notification_email"]:
            s["setup_step"] = "gmail"
        elif not s["email_verified"]:
            s["setup_step"] = "verify"
        else:
            s["setup_step"] = "done"
        # The code input only appears after a code was actually sent and
        # has not expired yet (survives reload via server state).
        code_hash = get_raw_setting(state, "email_verify_code_hash") or ""
        code_expires = parse_iso(get_raw_setting(state, "email_verify_expires"))
        s["verification_code_sent"] = bool(
            code_hash and code_expires is not None and code_expires >= utcnow()
            and not s["email_verified"])
        s.update(database_info())
        s["push_subscriptions"] = state.db.query_one(
            "SELECT COUNT(*) AS c FROM push_subscriptions")["c"]
        # True after a VAPID key rotation removed stale subscriptions:
        # Settings tells the user to re-enable notifications per device.
        s["push_needs_reenable"] = \
            get_raw_setting(state, "push_needs_reenable") == "true"
        s["auth_required"] = bool(state.site_password)
        s["serverless"] = state.serverless
        return s

    @app.get("/api/settings")
    async def read_settings():
        return settings_payload()

    @app.put("/api/settings")
    async def update_settings(body: SettingsIn):
        if body.interval_seconds is not None:
            if not 30 <= body.interval_seconds <= 600:
                raise HTTPException(422, "Check interval must be between 30 seconds and 10 minutes (600 seconds).")
            set_setting(state, "interval_seconds", str(body.interval_seconds))
        for field_name, key in (("connect_timeout_seconds", "connect_timeout_seconds"),
                                ("read_timeout_seconds", "read_timeout_seconds")):
            value = getattr(body, field_name)
            if value is not None:
                if not 1 <= value <= 60:
                    raise HTTPException(422, "Timeouts must be between 1 and 60 seconds.")
                set_setting(state, key, str(value))
        if body.monitoring_paused is not None:
            set_setting(state, "monitoring_paused", "true" if body.monitoring_paused else "false")
        if body.email_enabled is not None:
            set_setting(state, "email_enabled", "true" if body.email_enabled else "false")
        if body.sound_enabled is not None:
            set_setting(state, "sound_enabled", "true" if body.sound_enabled else "false")
        broadcast(state, {"type": "stats", "stats": compute_stats(state)})
        return settings_payload()

    # ---- Resend API key (added by the user in Settings, never in chat) ----
    def validate_from_address(raw: str) -> str:
        value = " ".join(raw.split())
        if not value:
            return ""
        match = re.match(r"^(?:[^<>]+<)?([^<>\s]+@[^<>\s]+\.[^<>\s]+)>?$", value)
        if not match or (("<" in value) != (">" in value)):
            raise HTTPException(
                422, "Sender must be an email address, or Name <email@example.com>.")
        return value

    @app.post("/api/settings/resend-key")
    async def save_resend_key(body: ResendKeyIn):
        if notifications.resend_env_key():
            raise HTTPException(
                409, "Resend is already connected via the RESEND_API_KEY server "
                     "setting, which takes precedence. Change or remove that "
                     "setting in your hosting dashboard to manage the key here.")
        api_key = body.api_key.strip()
        if not api_key or any(c.isspace() for c in api_key) or len(api_key) < 10:
            raise HTTPException(
                422, "That does not look like a Resend API key. Copy the full "
                     "key from resend.com -> API Keys (it starts with re_).")
        from_address = validate_from_address(body.from_address)
        # Live-verify when possible. A 401 from Resend means the key is
        # wrong: reject and save nothing. A network failure must not block
        # setup: save and report that it could not be verified yet.
        verify_state, verify_message = await asyncio.to_thread(
            notifications.verify_resend_key, api_key)
        if verify_state == "invalid":
            raise HTTPException(422, verify_message)
        if not api_key.startswith("re_") and verify_state == "unreachable":
            raise HTTPException(
                422, "That does not look like a Resend API key (they start "
                     "with re_) and it could not be verified. Copy the full "
                     "key from resend.com -> API Keys.")
        encrypted = store_resend_key(state, api_key)
        set_setting(state, "resend_key_verify_state",
                    "verified" if verify_state in ("ok", "restricted") else "unverified")
        if from_address and not notifications.resend_env_from():
            set_setting(state, RESEND_FROM_SETTING, from_address)
        # Activity log records the event only — never any key material.
        log_activity(state, "resend_key_added",
                     "Resend API key added in website settings")
        payload = settings_payload()
        payload["ok"] = True
        payload["verified"] = verify_state in ("ok", "restricted")
        payload["encrypted"] = encrypted
        payload["message"] = (
            "Resend connected. Your key is saved on your server and will "
            "never be shown again."
            if payload["verified"] else
            "Key saved, but Resend could not be reached to verify it. "
            "Send a test email to confirm it works.")
        return payload

    @app.delete("/api/settings/resend-key")
    async def remove_resend_key():
        _, key_state = read_saved_resend_key(state)
        for key in (RESEND_KEY_SETTING, "resend_key_last4",
                    "resend_key_verify_state"):
            delete_setting(state, key)
        if key_state != "none":
            log_activity(state, "resend_key_removed",
                         "Resend API key removed from website settings")
        payload = settings_payload()
        payload["ok"] = True
        payload["message"] = "Resend API key removed."
        return payload

    @app.put("/api/settings/resend-from")
    async def save_resend_from(body: ResendFromIn):
        if notifications.resend_env_from():
            raise HTTPException(
                409, "The sender address is set via the RESEND_FROM server "
                     "setting, which takes precedence. Change it in your "
                     "hosting dashboard.")
        from_address = validate_from_address(body.from_address)
        if from_address:
            set_setting(state, RESEND_FROM_SETTING, from_address)
        else:
            delete_setting(state, RESEND_FROM_SETTING)
        payload = settings_payload()
        payload["ok"] = True
        payload["message"] = ("Sender address saved." if from_address
                              else "Sender reset to the default.")
        return payload

    # ---- email verification ----
    @app.post("/api/settings/email")
    async def set_email(body: EmailIn):
        email = body.email.strip()
        if email and not EMAIL_RE.match(email):
            raise api_error(422, "invalid_email", "Enter a valid Gmail address, like yourname@gmail.com.")
        current = get_settings(state)
        if email != current["notification_email"]:
            set_setting(state, "notification_email", email)
            set_setting(state, "email_verified", "false")
            set_setting(state, "email_verify_token_hash", "")
            set_setting(state, "email_verify_code_hash", "")
            set_setting(state, "email_verify_expires", "")
        return settings_payload()

    @app.delete("/api/settings/email")
    async def disconnect_email():
        """Disconnect the notification Gmail (Samir's request).

        Clears the address + verification state and drops pending email
        outbox rows addressed to it, so no queued alert goes to a Gmail
        the user just disconnected. The Resend API key, links and history
        are untouched — removing the key is its own separate option.
        Guided steps fall back to Step 2 (or Step 1 if no key/provider).
        """
        email = get_settings(state)["notification_email"]
        set_setting(state, "notification_email", "")
        set_setting(state, "email_verified", "false")
        set_setting(state, "email_verify_token_hash", "")
        set_setting(state, "email_verify_code_hash", "")
        set_setting(state, "email_verify_expires", "")
        removed = 0
        if email:
            for row in state.db.query_all(
                    "SELECT id, payload_json FROM outbox "
                    "WHERE kind='email' AND status='pending'"):
                try:
                    payload = json.loads(row["payload_json"])
                except (TypeError, ValueError):
                    continue
                if payload.get("to") == email:
                    state.db.execute("DELETE FROM outbox WHERE id=?",
                                     (row["id"],))
                    removed += 1
            log_activity(state, "email_disconnected",
                         f"Notification email disconnected ({email})")
        broadcast(state, {"type": "stats", "stats": compute_stats(state)})
        payload = settings_payload()
        payload["ok"] = True
        payload["message"] = (
            f"{email} disconnected. Working-link alerts will not be "
            "emailed until you connect a Gmail again."
            if email else "No notification email was connected.")
        payload["pending_emails_removed"] = removed
        return payload

    @app.post("/api/settings/email/send-verification")
    async def send_verification(request: Request):
        settings = get_settings(state)
        email = settings["notification_email"]
        if notifications.email_provider(effective_resend_config(state)) is None \
                and state.email_sender is None:
            raise api_error(503, "email_not_configured",
                            "Step 1 first: add your Resend API key, then we "
                            "can email your verification code.")
        if not email:
            raise api_error(422, "gmail_missing",
                            "Step 2 first: enter your Gmail address, then "
                            "we will send the verification code.")
        token = secrets.token_urlsafe(32)
        code = f"{secrets.randbelow(1000000):06d}"
        set_setting(state, "email_verify_token_hash", hashlib.sha256(token.encode()).hexdigest())
        set_setting(state, "email_verify_code_hash", hashlib.sha256(code.encode()).hexdigest())
        set_setting(state, "email_verify_expires", iso(utcnow() + timedelta(minutes=30)))
        base = state.public_base_url or str(request.base_url).rstrip("/")
        subject, body_text, body_html = email_templates.verification_email(
            code, f"{base}/verify-email?token={token}")
        sender = resolve_email_sender(state)
        try:
            await asyncio.to_thread(_call_email_sender, sender, email, subject,
                                    body_text, body_html)
        except Exception as exc:
            raise HTTPException(502, f"Could not send verification email: {exc}")
        return {"ok": True, "message": f"Verification email sent to {email}."}

    def _verify_email_token(token: str, kind: str) -> bool:
        stored = get_raw_setting(state, f"email_verify_{kind}_hash") or ""
        expires = parse_iso(get_raw_setting(state, "email_verify_expires"))
        if not stored or expires is None or expires < utcnow():
            return False
        candidate = hashlib.sha256(token.strip().encode()).hexdigest()
        if not hmac.compare_digest(candidate, stored):
            return False
        set_setting(state, "email_verified", "true")
        set_setting(state, "email_verify_token_hash", "")
        set_setting(state, "email_verify_code_hash", "")
        log_activity(state, "email_verified", "Notification email verified")
        return True

    @app.post("/api/settings/email/verify")
    async def verify_email_code(body: VerifyCodeIn):
        if not _verify_email_token(body.code, "code"):
            raise api_error(422, "bad_code",
                            "That code is wrong or expired. Check the "
                            "newest email, or tap Resend code.")
        return settings_payload()

    @app.post("/api/settings/email/test")
    async def send_test_email():
        settings = get_settings(state)
        email = settings["notification_email"]
        cfg = effective_resend_config(state)
        if notifications.email_provider(cfg) is None and state.email_sender is None:
            raise api_error(503, "email_not_configured",
                            "Step 1 first: add your Resend API key, then "
                            "send a test email.")
        if not email:
            raise api_error(422, "gmail_missing",
                            "Step 2 first: enter your Gmail address.")
        if not settings["email_verified"]:
            raise api_error(422, "gmail_not_verified",
                            "Step 3 first: verify your Gmail with the "
                            "6-digit code, then send a test email.")
        subject, body_text, body_html = email_templates.test_email(
            notifications.email_provider_label(cfg), format_dhaka(utcnow()),
            dashboard_url=state.public_base_url)
        sender = resolve_email_sender(state)
        try:
            await asyncio.to_thread(_call_email_sender, sender, email, subject,
                                    body_text, body_html)
        except Exception as exc:
            raise HTTPException(502, f"Could not send test email: {exc}")
        return {"ok": True, "provider": notifications.email_provider(cfg),
                "message": f"Test email sent to {email} via "
                           f"{notifications.email_provider_label(cfg)}."}

    @app.get("/verify-email", include_in_schema=False)
    async def verify_email_link(token: str = ""):
        ok = bool(token) and _verify_email_token(token, "token")
        title = "Email verified" if ok else "Verification failed"
        message = ("Your notification email is verified. You will now get an email "
                   "when a link becomes WORKING." if ok else
                   "This verification link is wrong or expired. Request a new one in Settings.")
        return HTMLResponse(
            f"""<!doctype html><html><head><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>{title} — Live Link Monitor</title>
            <style>body{{background:#07090f;color:#e8ecf4;font-family:system-ui,sans-serif;
            display:grid;place-items:center;min-height:100vh;margin:0;padding:20px}}
            .card{{max-width:440px;background:#10141f;border:1px solid #232a3d;border-radius:18px;
            padding:32px;text-align:center}}a{{color:#22ff88}}</style></head>
            <body><div class="card"><h1>{title}</h1><p>{message}</p>
            <p><a href="/">Open dashboard</a></p></div></body></html>""",
            status_code=200 if ok else 400)

    # ---- web push ----
    @app.get("/api/push/public-key")
    async def push_public_key():
        pair = get_vapid_pair(state)
        if pair is None:
            raise HTTPException(503, "Web Push is not available on this server.")
        return {"public_key": pair[0]}

    @app.post("/api/push/subscribe")
    async def push_subscribe(body: PushSubscribeIn):
        sub = body.subscription
        endpoint = sub.get("endpoint", "")
        keys = sub.get("keys") or {}
        # Validate the subscription keys now, at subscribe time, instead
        # of storing a malformed subscription that explodes on every
        # later push send: p256dh is a 65-byte uncompressed P-256 point,
        # auth is a 16-byte secret, both base64url.
        def _b64url_len(value) -> int:
            if not isinstance(value, str) or not value:
                return -1
            try:
                return len(base64.urlsafe_b64decode(
                    value + "=" * (-len(value) % 4)))
            except Exception:
                return -1
        if (not isinstance(endpoint, str)
                or not endpoint.startswith("https://")
                or _b64url_len(keys.get("p256dh")) != 65
                or _b64url_len(keys.get("auth")) != 16):
            raise HTTPException(
                422, "Invalid push subscription. Turn notifications off "
                     "and on again in your browser, then retry.")
        now = iso(utcnow())
        state.db.execute(
            """INSERT INTO push_subscriptions(endpoint, subscription_json, created_at, updated_at)
               VALUES(?, ?, ?, ?)
               ON CONFLICT(endpoint) DO UPDATE SET subscription_json=excluded.subscription_json,
               updated_at=excluded.updated_at""",
            (endpoint, json.dumps(sub), now, now))
        # A fresh subscription against the current key ends any
        # post-rotation "please re-enable" state.
        set_setting(state, "push_needs_reenable", "false")
        return {"ok": True, "subscriptions": settings_payload()["push_subscriptions"]}

    @app.delete("/api/push/subscribe")
    async def push_unsubscribe(body: PushUnsubscribeIn):
        state.db.execute("DELETE FROM push_subscriptions WHERE endpoint=?", (body.endpoint,))
        return {"ok": True}

    @app.post("/api/push/test")
    async def push_test():
        subs = state.db.query_all("SELECT id, subscription_json FROM push_subscriptions")
        if not subs:
            raise HTTPException(422, "No browser is subscribed to push notifications yet. "
                                     "Enable browser notifications first.")
        now = iso(utcnow())
        for sub in subs:
            payload = {"subscription_id": sub["id"],
                       "subscription": json.loads(sub["subscription_json"]),
                       "notification": {"title": "Live Link Monitor test",
                                        "body": "Push notifications are working.",
                                        "url": "/", "detected_at": now,
                                        "detected_bdt": format_dhaka(utcnow())}}
            state.db.execute(
                """INSERT INTO outbox(link_id, kind, dedupe_key, payload_json,
                   next_attempt_at, created_at) VALUES(NULL, 'push', ?, ?, ?, ?)""",
                (f"push-test:{secrets.token_hex(8)}", json.dumps(payload), now, now))
        result = await process_outbox(state)
        return {"ok": True, **result}

    # ---- internal cron trigger ----
    def require_cron(request: Request) -> None:
        if not state.cron_secret:
            raise HTTPException(503, "CRON_SECRET is not set on the server.")
        provided = request.headers.get("x-cron-secret") or ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            provided = auth[7:]
        if not hmac.compare_digest(provided, state.cron_secret):
            raise HTTPException(401, "Invalid cron secret.")

    @app.post("/api/check-due-now")
    async def check_due_now():
        """Dashboard-driven pass (serverless): the open tab schedules this
        at the exact next-due moment so timing stays exact while the user
        watches, even before the
        external cron is set up. One quick pass, no sleeping. Protected by
        the same site-password auth as every other API."""
        result = await run_check_window(state, window_seconds=2,
                                        allow_sleep=False)
        return {**result, "stats": compute_stats(state)}

    @app.api_route("/api/internal/check-due", methods=["GET", "POST"])
    async def internal_check_due(request: Request):
        # GET + Authorization: Bearer <CRON_SECRET> is how Vercel Cron calls;
        # POST + X-Cron-Secret is the external cron (cron-job.org) path.
        require_cron(request)
        try:
            window = float(os.environ.get("CRON_WINDOW_SECONDS", "50"))
        except ValueError:
            window = 50.0
        window = max(0.0, min(window, 55.0))  # stay inside maxDuration 60
        result = await run_check_window(state, window_seconds=window,
                                        allow_sleep=True)
        return {**result, "stats": compute_stats(state)}

    @app.post("/api/internal/process-outbox")
    async def internal_process_outbox(request: Request):
        require_cron(request)
        return await process_outbox(state)

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"),
                port=int(os.environ.get("PORT", "8000")))
