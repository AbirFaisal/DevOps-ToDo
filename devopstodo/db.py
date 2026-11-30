"""SQLite connection helpers and schema."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT NOT NULL,
    display_name    TEXT NOT NULL DEFAULT '',
    role            TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
    is_active       INTEGER NOT NULL DEFAULT 1,
    token_version   INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    key             TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name            TEXT NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    position        INTEGER NOT NULL DEFAULT 0,
    next_seq        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS issues (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    seq             INTEGER NOT NULL,
    finding         TEXT NOT NULL,
    repro           TEXT NOT NULL DEFAULT '',
    severity        TEXT NOT NULL,
    status          TEXT NOT NULL,
    created_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    UNIQUE (project_id, seq)
);

CREATE INDEX IF NOT EXISTS idx_issues_project ON issues(project_id, seq);
CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status);
CREATE INDEX IF NOT EXISTS idx_issues_severity ON issues(severity);
CREATE INDEX IF NOT EXISTS idx_issues_project_status ON issues(project_id, status COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_issues_project_severity ON issues(project_id, severity COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS api_tokens (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name            TEXT NOT NULL,
    token_hash      TEXT NOT NULL UNIQUE,
    prefix          TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    last_used_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row[1] for row in rows}


def _migrate(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        if "token_version" not in _table_columns(conn, "users"):
            conn.execute(
                "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
            )
        if "next_seq" not in _table_columns(conn, "projects"):
            conn.execute(
                "ALTER TABLE projects ADD COLUMN next_seq INTEGER NOT NULL DEFAULT 0"
            )
        conn.execute(
            """UPDATE projects
               SET next_seq = MAX(
                   next_seq,
                   COALESCE((SELECT MAX(seq) FROM issues WHERE issues.project_id = projects.id), 0)
               )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_issues_project_status ON issues(project_id, status COLLATE NOCASE)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_issues_project_severity ON issues(project_id, severity COLLATE NOCASE)"
        )
        conn.execute("PRAGMA user_version = 1")

    if version < 2:
        if "details" in _table_columns(conn, "issues"):
            try:
                conn.execute("ALTER TABLE issues DROP COLUMN details")
            except sqlite3.OperationalError:
                _rebuild_issues_without_details(conn)
        conn.execute("PRAGMA user_version = 2")


def _rebuild_issues_without_details(conn: sqlite3.Connection) -> None:
    """Drop the details column on SQLite versions without ALTER TABLE DROP COLUMN."""
    conn.execute(
        """CREATE TABLE issues_v2 (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id      INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            seq             INTEGER NOT NULL,
            finding         TEXT NOT NULL,
            repro           TEXT NOT NULL DEFAULT '',
            severity        TEXT NOT NULL,
            status          TEXT NOT NULL,
            created_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
            updated_by      INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at      TEXT NOT NULL,
            updated_at      TEXT NOT NULL,
            UNIQUE (project_id, seq)
        )"""
    )
    conn.execute(
        """INSERT INTO issues_v2
           (id, project_id, seq, finding, repro, severity, status,
            created_by, updated_by, created_at, updated_at)
           SELECT id, project_id, seq, finding, repro, severity, status,
                  created_by, updated_by, created_at, updated_at
           FROM issues"""
    )
    conn.execute("DROP TABLE issues")
    conn.execute("ALTER TABLE issues_v2 RENAME TO issues")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_project ON issues(project_id, seq)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_status ON issues(status)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_severity ON issues(severity)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_project_status ON issues(project_id, status COLLATE NOCASE)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_issues_project_severity ON issues(project_id, severity COLLATE NOCASE)"
    )


def init_db(db_path: str) -> None:
    path = Path(db_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def connection(settings, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    if immediate:
        conn = sqlite3.connect(settings.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return

    conn = sqlite3.connect(settings.db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def write_connection(settings):
    """Context manager acquiring an IMMEDIATE SQLite write transaction."""
    return connection(settings, immediate=True)
