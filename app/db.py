from __future__ import annotations
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    pinned INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'not_working' CHECK(status IN ('working','not_working')),
    last_checked_at TEXT,
    first_working_at TEXT,
    http_status INTEGER,
    response_ms INTEGER,
    last_error TEXT,
    check_count INTEGER NOT NULL DEFAULT 0,
    email_notified_at TEXT,
    push_notified_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT NOT NULL UNIQUE,
    subscription_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id INTEGER REFERENCES links(id) ON DELETE SET NULL,
    kind TEXT NOT NULL CHECK(kind IN ('email','push')),
    dedupe_key TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','sent','failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT NOT NULL,
    last_error TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_links_status_due ON links(status, last_checked_at);
CREATE INDEX IF NOT EXISTS idx_outbox_pending ON outbox(status, next_attempt_at);
CREATE TABLE IF NOT EXISTS check_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
    checked_at TEXT NOT NULL,
    working INTEGER NOT NULL,
    http_status INTEGER,
    response_ms INTEGER,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_history_link ON check_history(link_id, id DESC);
CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id INTEGER,
    event TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activity_id ON activity_log(id DESC);
"""

# Columns added after the first release; applied as a migration so existing
# databases upgrade in place without losing links/settings.
LINK_COLUMNS = {
    "tags": "TEXT NOT NULL DEFAULT ''",
    "note": "TEXT NOT NULL DEFAULT ''",
    "paused": "INTEGER NOT NULL DEFAULT 0",
    "title_is_auto": "INTEGER NOT NULL DEFAULT 0",
    "force_due": "INTEGER NOT NULL DEFAULT 0",
}


class Database:
    """Small SQLite wrapper. One connection per operation; writes serialised by a lock.

    SQLite is the right size for this single-user monitor and makes the whole
    state one file that is easy to back up. WAL mode lets the dashboard read
    while the background checker writes.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            existing = {r[1] for r in conn.execute("PRAGMA table_info(links)")}
            for column, definition in LINK_COLUMNS.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE links ADD COLUMN {column} {definition}")
            conn.commit()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def query_all(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple = ()) -> dict | None:
        rows = self.query_all(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        """Run a write; returns lastrowid."""
        with self._write_lock:
            with self.connect() as conn:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.lastrowid

    def transaction(self):
        """Context manager for multi-statement writes (status change + outbox).

        Usage: with db.transaction() as conn: conn.execute(...)
        Commits on success, rolls back on exception.
        """
        return _Transaction(self)


class _Transaction:
    def __init__(self, db: Database):
        self.db = db
        self.conn: sqlite3.Connection | None = None

    def __enter__(self) -> sqlite3.Connection:
        self.db._write_lock.acquire()
        self.conn = self.db.connect()
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()
            self.db._write_lock.release()
        return False
