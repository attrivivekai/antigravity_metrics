from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Optional

from .models import SessionMetrics, UsageEvent


class Storage:
    """SQLite-backed persistent storage for metrics."""

    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            db_path = str(Path.home() / ".antigravity-metrics" / "metrics.db")
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self):
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id  TEXT PRIMARY KEY,
                started_at  REAL NOT NULL,
                ended_at    REAL,
                metrics     TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id  TEXT NOT NULL,
                timestamp   REAL NOT NULL,
                data        TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );
            CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, timestamp);
        """)
        conn.close()

    def save_session(self, session: SessionMetrics):
        conn = self._get_conn()
        conn.execute(
            "INSERT OR REPLACE INTO sessions (session_id, started_at, ended_at, metrics) VALUES (?, ?, ?, ?)",
            (session.session_id, session.started_at, session.ended_at, json.dumps(session.to_dict())),
        )
        conn.close()

    def save_event(self, event: UsageEvent):
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO events (session_id, timestamp, data) VALUES (?, ?, ?)",
            (event.session_id, event.timestamp, json.dumps(event.to_dict())),
        )
        conn.close()

    def get_recent_sessions(self, limit: int = 20) -> list[dict]:
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT metrics FROM sessions ORDER BY started_at DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
        return [json.loads(r["metrics"]) for r in rows]

    def get_session_events(self, session_id: str, limit: int = 500) -> list[dict]:
        conn = self._get_conn()
        rows = conn.execute(
            "SELECT data FROM events WHERE session_id = ? ORDER BY timestamp DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
        conn.close()
        return [json.loads(r["data"]) for r in rows]
