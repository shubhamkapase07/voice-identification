"""SQLite schema and query helpers.

Embeddings are stored as raw float32 blobs; everything else is plain columns so
the database stays inspectable with any sqlite client.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np

from .config import DB_PATH, DEFAULT_ACCEPT_THRESHOLD, DEFAULT_MARGIN_THRESHOLD

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    external_id TEXT UNIQUE,               -- roll number / employee id
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voiceprints (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id   INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    embedding   BLOB NOT NULL,
    model       TEXT NOT NULL,
    audio_path  TEXT,
    duration    REAL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voiceprints_person ON voiceprints(person_id);

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    closed_at   TEXT
);

CREATE TABLE IF NOT EXISTS attendance (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    person_id   INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    marked_at   TEXT NOT NULL,
    score       REAL NOT NULL,
    margin      REAL NOT NULL,
    audio_path  TEXT,
    UNIQUE(session_id, person_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn() -> sqlite3.Connection:
    """One connection per thread; uvicorn runs sync handlers in a threadpool.

    isolation_level=None keeps sqlite3 in autocommit mode. Without it, a
    statement that raises (a duplicate attendance INSERT, say) leaves an
    implicit transaction open on that thread's connection, which holds the
    write lock and makes every later write fail with "database is locked".
    """
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 15000")
        _local.conn = conn
    return conn


def rollback(conn: sqlite3.Connection) -> None:
    """Clear any transaction left behind by a failed statement."""
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        pass


def init_db() -> None:
    conn = get_conn()
    conn.executescript(SCHEMA)
    conn.commit()
    for key, val in (
        ("accept_threshold", DEFAULT_ACCEPT_THRESHOLD),
        ("margin_threshold", DEFAULT_MARGIN_THRESHOLD),
    ):
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, str(val))
        )
    conn.commit()


# --- settings ---------------------------------------------------------------

def get_setting(key: str, default: float) -> float:
    row = get_conn().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return float(row["value"]) if row else default


def set_setting(key: str, value: Any) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
    conn.commit()


def thresholds() -> "tuple[float, float]":
    return (
        get_setting("accept_threshold", DEFAULT_ACCEPT_THRESHOLD),
        get_setting("margin_threshold", DEFAULT_MARGIN_THRESHOLD),
    )


# --- people -----------------------------------------------------------------

def create_person(name: str, external_id: Optional[str]) -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO people(name, external_id, created_at) VALUES (?, ?, ?)",
            (name.strip(), (external_id or "").strip() or None, now()),
        )
    except sqlite3.IntegrityError as exc:
        rollback(conn)
        raise ValueError(f"ID '{external_id}' is already assigned to someone else.") from exc
    conn.commit()
    return int(cur.lastrowid)


def get_person(person_id: int) -> Optional[sqlite3.Row]:
    return get_conn().execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()


def list_people() -> "list[dict]":
    rows = get_conn().execute(
        """
        SELECT p.*, COUNT(v.id) AS sample_count
        FROM people p LEFT JOIN voiceprints v ON v.person_id = p.id
        GROUP BY p.id ORDER BY p.name COLLATE NOCASE
        """
    ).fetchall()
    return [dict(r) for r in rows]


def delete_person(person_id: int) -> None:
    conn = get_conn()
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
    conn.commit()


# --- voiceprints ------------------------------------------------------------

def add_voiceprint(
    person_id: int, embedding: np.ndarray, model: str, audio_path: str, duration: float
) -> int:
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO voiceprints(person_id, embedding, model, audio_path, duration, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (person_id, embedding.astype(np.float32).tobytes(), model, audio_path,
         float(duration), now()),
    )
    conn.commit()
    return int(cur.lastrowid)


def person_voiceprints(person_id: int) -> "list[sqlite3.Row]":
    return get_conn().execute(
        "SELECT * FROM voiceprints WHERE person_id = ? ORDER BY id", (person_id,)
    ).fetchall()


def delete_voiceprint(vp_id: int) -> Optional[str]:
    conn = get_conn()
    row = conn.execute("SELECT audio_path FROM voiceprints WHERE id = ?", (vp_id,)).fetchone()
    conn.execute("DELETE FROM voiceprints WHERE id = ?", (vp_id,))
    conn.commit()
    return row["audio_path"] if row else None


def all_enrolled() -> "list[tuple[int, str, np.ndarray]]":
    """Every active person's stacked sample embeddings, shape (n_samples, dim)."""
    rows = get_conn().execute(
        """
        SELECT p.id AS pid, p.name AS name, v.embedding AS emb
        FROM people p JOIN voiceprints v ON v.person_id = p.id
        WHERE p.active = 1 ORDER BY p.id
        """
    ).fetchall()
    grouped: "dict[int, list[np.ndarray]]" = {}
    names: "dict[int, str]" = {}
    for r in rows:
        grouped.setdefault(r["pid"], []).append(np.frombuffer(r["emb"], dtype=np.float32))
        names[r["pid"]] = r["name"]
    return [(pid, names[pid], np.vstack(v)) for pid, v in grouped.items()]


# --- sessions & attendance --------------------------------------------------

def create_session(name: str) -> int:
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO sessions(name, created_at) VALUES (?, ?)", (name.strip(), now())
    )
    conn.commit()
    return int(cur.lastrowid)


def get_session(session_id: int) -> Optional[sqlite3.Row]:
    return get_conn().execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


def list_sessions() -> "list[dict]":
    rows = get_conn().execute(
        """
        SELECT s.*, COUNT(a.id) AS present_count
        FROM sessions s LEFT JOIN attendance a ON a.session_id = s.id
        GROUP BY s.id ORDER BY s.created_at DESC, s.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def close_session(session_id: int) -> None:
    conn = get_conn()
    conn.execute("UPDATE sessions SET closed_at = ? WHERE id = ?", (now(), session_id))
    conn.commit()


def open_session() -> Optional[sqlite3.Row]:
    return get_conn().execute(
        "SELECT * FROM sessions WHERE closed_at IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()


def mark_attendance(
    session_id: int, person_id: int, score: float, margin: float, audio_path: Optional[str]
) -> bool:
    """Returns False when this person was already marked in this session."""
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO attendance(session_id, person_id, marked_at, score, margin, audio_path)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, person_id, now(), float(score), float(margin), audio_path),
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        rollback(conn)   # the UNIQUE(session_id, person_id) guard fired
        return False


def unmark_attendance(session_id: int, person_id: int) -> None:
    conn = get_conn()
    conn.execute(
        "DELETE FROM attendance WHERE session_id = ? AND person_id = ?", (session_id, person_id)
    )
    conn.commit()


def session_roster(session_id: int) -> "list[dict]":
    """Every enrolled person plus their present/absent state for this session."""
    rows = get_conn().execute(
        """
        SELECT p.id, p.name, p.external_id,
               a.marked_at, a.score, a.margin,
               (SELECT COUNT(*) FROM voiceprints v WHERE v.person_id = p.id) AS sample_count
        FROM people p
        LEFT JOIN attendance a ON a.person_id = p.id AND a.session_id = ?
        WHERE p.active = 1
        ORDER BY p.name COLLATE NOCASE
        """,
        (session_id,),
    ).fetchall()
    return [dict(r) for r in rows]
