"""JSON backup and restore for the application database."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Dict, List, Optional

from . import services
from .db import connection, utcnow, write_connection
from .errors import InvalidError

BACKUP_FORMAT = "devopstodo.backup"
BACKUP_VERSION = 1
MAX_BACKUP_BYTES = 50 * 1024 * 1024

_TABLE_NAMES = ("users", "projects", "issues", "api_tokens")
_MAX_INT = 2**63 - 1
_PASSWORD_HASH_RE = re.compile(
    r"^pbkdf2_sha256\$\d{1,9}\$[A-Za-z0-9_-]+\$[A-Za-z0-9_-]+$"
)
_TOKEN_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def _invalid(message: str) -> None:
    raise InvalidError(f"Invalid backup: {message}")


def serialize_backup(payload: Dict[str, Any]) -> bytes:
    """Serialize a backup document the same way for downloads and S3 uploads."""
    return (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def export_backup(settings) -> Dict[str, Any]:
    """Return a consistent, complete snapshot of the database as JSON data."""
    with connection(settings) as conn:
        # A read transaction keeps all four tables on the same WAL snapshot.
        conn.execute("BEGIN")
        users = [
            {
                "id": row["id"],
                "username": row["username"],
                "password_hash": row["password_hash"],
                "display_name": row["display_name"],
                "role": row["role"],
                "is_active": bool(row["is_active"]),
                "token_version": row["token_version"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in conn.execute(
                """SELECT id, username, password_hash, display_name, role, is_active,
                          token_version, created_at, updated_at
                   FROM users ORDER BY id"""
            )
        ]
        projects = [
            {
                "id": row["id"],
                "key": row["key"],
                "name": row["name"],
                "description": row["description"],
                "position": row["position"],
                "next_seq": row["next_seq"],
                "created_at": row["created_at"],
            }
            for row in conn.execute(
                """SELECT id, key, name, description, position, next_seq, created_at
                   FROM projects ORDER BY id"""
            )
        ]
        issues = [
            {
                "id": row["id"],
                "project_id": row["project_id"],
                "seq": row["seq"],
                "finding": row["finding"],
                "repro": row["repro"],
                "details": row["details"],
                "severity": row["severity"],
                "status": row["status"],
                "created_by": row["created_by"],
                "updated_by": row["updated_by"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in conn.execute(
                """SELECT id, project_id, seq, finding, repro, details, severity, status,
                          created_by, updated_by, created_at, updated_at
                   FROM issues ORDER BY id"""
            )
        ]
        api_tokens = [
            {
                "id": row["id"],
                "user_id": row["user_id"],
                "name": row["name"],
                "token_hash": row["token_hash"],
                "prefix": row["prefix"],
                "created_at": row["created_at"],
                "last_used_at": row["last_used_at"],
            }
            for row in conn.execute(
                """SELECT id, user_id, name, token_hash, prefix, created_at, last_used_at
                   FROM api_tokens ORDER BY id"""
            )
        ]

    return {
        "format": BACKUP_FORMAT,
        "version": BACKUP_VERSION,
        "exported_at": utcnow(),
        "app": {"name": settings.app_name},
        "tables": {
            "users": users,
            "projects": projects,
            "issues": issues,
            "api_tokens": api_tokens,
        },
    }


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def _text(value: Any, field: str, limit: int, required: bool = True) -> str:
    if not isinstance(value, str):
        _invalid(f"{field} must be text")
    if required and not value.strip():
        _invalid(f"{field} is required")
    if len(value) > limit:
        _invalid(f"{field} must be at most {limit} characters")
    return value


def _integer(
    value: Any, field: str, minimum: int = 1, maximum: int = _MAX_INT
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        _invalid(f"{field} must be an integer")
    if value < minimum or value > maximum:
        _invalid(f"{field} must be between {minimum} and {maximum}")
    return value


def _optional_integer(value: Any, field: str) -> Optional[int]:
    if value is None:
        return None
    return _integer(value, field)


def _boolean(value: Any, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    _invalid(f"{field} must be true or false")


def _timestamp(value: Any, field: str) -> str:
    return _text(value, field, 64)


def _optional_timestamp(value: Any, field: str) -> Optional[str]:
    if value is None:
        return None
    return _timestamp(value, field)


def _row(raw: Any, field: str) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        _invalid(f"{field} must be an object")
    return raw


def _table(payload: Dict[str, Any], name: str) -> List[Any]:
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        _invalid("tables must be an object")
    rows = tables.get(name)
    if not isinstance(rows, list):
        _invalid(f"tables.{name} must be a list")
    return rows


def _validate_users(rows: List[Any]) -> List[Dict[str, Any]]:
    users: List[Dict[str, Any]] = []
    ids = set()
    usernames = set()
    for index, raw in enumerate(rows):
        row = _row(raw, f"users[{index}]")
        prefix = f"users[{index}]"
        user_id = _integer(row.get("id"), f"{prefix}.id")
        if user_id in ids:
            _invalid(f"duplicate user id {user_id}")
        ids.add(user_id)

        username = _text(row.get("username"), f"{prefix}.username", services.MAX_USERNAME)
        if not services.USERNAME_RE.match(username):
            _invalid(f"{prefix}.username is not a valid username")
        folded = username.casefold()
        if folded in usernames:
            _invalid(f"duplicate username '{username}'")
        usernames.add(folded)

        password_hash = _text(row.get("password_hash"), f"{prefix}.password_hash", 512)
        if not _PASSWORD_HASH_RE.match(password_hash):
            _invalid(f"{prefix}.password_hash is not a supported hash")
        role = _text(row.get("role"), f"{prefix}.role", 10)
        if role not in ("admin", "user"):
            _invalid(f"{prefix}.role must be 'admin' or 'user'")

        users.append(
            {
                "id": user_id,
                "username": username,
                "password_hash": password_hash,
                "display_name": _text(
                    row.get("display_name"),
                    f"{prefix}.display_name",
                    services.MAX_DISPLAY_NAME,
                    required=False,
                ),
                "role": role,
                "is_active": _boolean(row.get("is_active"), f"{prefix}.is_active"),
                "token_version": _integer(
                    row.get("token_version"),
                    f"{prefix}.token_version",
                    minimum=0,
                ),
                "created_at": _timestamp(row.get("created_at"), f"{prefix}.created_at"),
                "updated_at": _timestamp(row.get("updated_at"), f"{prefix}.updated_at"),
            }
        )
    return users


def _validate_projects(rows: List[Any]) -> List[Dict[str, Any]]:
    projects: List[Dict[str, Any]] = []
    ids = set()
    keys = set()
    for index, raw in enumerate(rows):
        row = _row(raw, f"projects[{index}]")
        prefix = f"projects[{index}]"
        project_id = _integer(row.get("id"), f"{prefix}.id")
        if project_id in ids:
            _invalid(f"duplicate project id {project_id}")
        ids.add(project_id)

        key = _text(row.get("key"), f"{prefix}.key", 10)
        if not services.PROJECT_KEY_RE.match(key):
            _invalid(f"{prefix}.key is not a valid project key")
        folded = key.casefold()
        if folded in keys:
            _invalid(f"duplicate project key '{key}'")
        keys.add(folded)

        projects.append(
            {
                "id": project_id,
                "key": key,
                "name": _text(row.get("name"), f"{prefix}.name", 80),
                "description": _text(
                    row.get("description"),
                    f"{prefix}.description",
                    services.MAX_DESCRIPTION,
                    required=False,
                ),
                "position": _integer(
                    row.get("position"), f"{prefix}.position", minimum=0
                ),
                "next_seq": _integer(
                    row.get("next_seq"), f"{prefix}.next_seq", minimum=0
                ),
                "created_at": _timestamp(row.get("created_at"), f"{prefix}.created_at"),
            }
        )
    return projects


def _validate_issues(
    rows: List[Any], project_ids: set, user_ids: set
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    ids = set()
    sequences = set()
    for index, raw in enumerate(rows):
        row = _row(raw, f"issues[{index}]")
        prefix = f"issues[{index}]"
        issue_id = _integer(row.get("id"), f"{prefix}.id")
        if issue_id in ids:
            _invalid(f"duplicate issue id {issue_id}")
        ids.add(issue_id)

        project_id = _integer(row.get("project_id"), f"{prefix}.project_id")
        if project_id not in project_ids:
            _invalid(f"{prefix}.project_id references a missing project")
        seq = _integer(row.get("seq"), f"{prefix}.seq")
        if (project_id, seq) in sequences:
            _invalid(f"duplicate issue sequence {seq} in project {project_id}")
        sequences.add((project_id, seq))

        created_by = _optional_integer(row.get("created_by"), f"{prefix}.created_by")
        updated_by = _optional_integer(row.get("updated_by"), f"{prefix}.updated_by")
        if created_by is not None and created_by not in user_ids:
            _invalid(f"{prefix}.created_by references a missing user")
        if updated_by is not None and updated_by not in user_ids:
            _invalid(f"{prefix}.updated_by references a missing user")

        issues.append(
            {
                "id": issue_id,
                "project_id": project_id,
                "seq": seq,
                "finding": _text(
                    row.get("finding"), f"{prefix}.finding", services.MAX_TITLE
                ),
                "repro": _text(
                    row.get("repro"),
                    f"{prefix}.repro",
                    services.MAX_REPRO,
                    required=False,
                ),
                "details": _text(
                    row.get("details"),
                    f"{prefix}.details",
                    services.MAX_DETAILS,
                    required=False,
                ),
                "severity": _text(row.get("severity"), f"{prefix}.severity", 40),
                "status": _text(row.get("status"), f"{prefix}.status", 40),
                "created_by": created_by,
                "updated_by": updated_by,
                "created_at": _timestamp(row.get("created_at"), f"{prefix}.created_at"),
                "updated_at": _timestamp(row.get("updated_at"), f"{prefix}.updated_at"),
            }
        )
    return issues


def _validate_api_tokens(rows: List[Any], user_ids: set) -> List[Dict[str, Any]]:
    tokens: List[Dict[str, Any]] = []
    ids = set()
    hashes = set()
    for index, raw in enumerate(rows):
        row = _row(raw, f"api_tokens[{index}]")
        prefix = f"api_tokens[{index}]"
        token_id = _integer(row.get("id"), f"{prefix}.id")
        if token_id in ids:
            _invalid(f"duplicate API token id {token_id}")
        ids.add(token_id)

        user_id = _integer(row.get("user_id"), f"{prefix}.user_id")
        if user_id not in user_ids:
            _invalid(f"{prefix}.user_id references a missing user")
        token_hash = _text(row.get("token_hash"), f"{prefix}.token_hash", 64)
        if not _TOKEN_HASH_RE.match(token_hash):
            _invalid(f"{prefix}.token_hash must be a SHA-256 hex digest")
        if token_hash in hashes:
            _invalid(f"duplicate API token hash in {prefix}")
        hashes.add(token_hash)

        tokens.append(
            {
                "id": token_id,
                "user_id": user_id,
                "name": _text(
                    row.get("name"), f"{prefix}.name", services.MAX_TOKEN_NAME
                ),
                "token_hash": token_hash,
                "prefix": _text(row.get("prefix"), f"{prefix}.prefix", 64),
                "created_at": _timestamp(row.get("created_at"), f"{prefix}.created_at"),
                "last_used_at": _optional_timestamp(
                    row.get("last_used_at"), f"{prefix}.last_used_at"
                ),
            }
        )
    return tokens


def validate_backup(payload: Any) -> Dict[str, List[Dict[str, Any]]]:
    """Validate a backup document and return normalized table rows."""
    if not isinstance(payload, dict):
        _invalid("the document must be a JSON object")
    if payload.get("format") != BACKUP_FORMAT:
        _invalid(f"format must be '{BACKUP_FORMAT}'")
    version = payload.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != BACKUP_VERSION:
        _invalid(f"only backup version {BACKUP_VERSION} is supported")
    if "exported_at" in payload:
        _timestamp(payload.get("exported_at"), "exported_at")
    if "app" in payload and not isinstance(payload.get("app"), dict):
        _invalid("app must be an object")

    users = _validate_users(_table(payload, "users"))
    projects = _validate_projects(_table(payload, "projects"))
    issues = _validate_issues(
        _table(payload, "issues"),
        {project["id"] for project in projects},
        {user["id"] for user in users},
    )
    tokens = _validate_api_tokens(
        _table(payload, "api_tokens"), {user["id"] for user in users}
    )

    # Never allow sequence allocation to fall behind the restored issues.
    highest = {}
    for issue in issues:
        highest[issue["project_id"]] = max(
            highest.get(issue["project_id"], 0), issue["seq"]
        )
    for project in projects:
        project["next_seq"] = max(
            project["next_seq"], highest.get(project["id"], 0)
        )

    return {
        "users": users,
        "projects": projects,
        "issues": issues,
        "api_tokens": tokens,
    }


# --------------------------------------------------------------------------- #
# Restore
# --------------------------------------------------------------------------- #

def _insert_users(conn: sqlite3.Connection, users: List[Dict[str, Any]]) -> None:
    conn.executemany(
        """INSERT INTO users
           (id, username, password_hash, display_name, role, is_active,
            token_version, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                row["id"],
                row["username"],
                row["password_hash"],
                row["display_name"],
                row["role"],
                1 if row["is_active"] else 0,
                row["token_version"],
                row["created_at"],
                row["updated_at"],
            )
            for row in users
        ],
    )


def _insert_projects(conn: sqlite3.Connection, projects: List[Dict[str, Any]]) -> None:
    conn.executemany(
        """INSERT INTO projects
           (id, key, name, description, position, next_seq, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                row["id"],
                row["key"],
                row["name"],
                row["description"],
                row["position"],
                row["next_seq"],
                row["created_at"],
            )
            for row in projects
        ],
    )


def _insert_issues(conn: sqlite3.Connection, issues: List[Dict[str, Any]]) -> None:
    conn.executemany(
        """INSERT INTO issues
           (id, project_id, seq, finding, repro, details, severity, status,
            created_by, updated_by, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                row["id"],
                row["project_id"],
                row["seq"],
                row["finding"],
                row["repro"],
                row["details"],
                row["severity"],
                row["status"],
                row["created_by"],
                row["updated_by"],
                row["created_at"],
                row["updated_at"],
            )
            for row in issues
        ],
    )


def _insert_api_tokens(
    conn: sqlite3.Connection, tokens: List[Dict[str, Any]]
) -> None:
    conn.executemany(
        """INSERT INTO api_tokens
           (id, user_id, name, token_hash, prefix, created_at, last_used_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                row["id"],
                row["user_id"],
                row["name"],
                row["token_hash"],
                row["prefix"],
                row["created_at"],
                row["last_used_at"],
            )
            for row in tokens
        ],
    )


def restore_backup(settings, payload: Any) -> Dict[str, Any]:
    """Validate and atomically replace all backed-up database tables."""
    tables = validate_backup(payload)
    now = utcnow()

    with write_connection(settings) as conn:
        try:
            conn.execute("DELETE FROM api_tokens")
            conn.execute("DELETE FROM issues")
            conn.execute("DELETE FROM projects")
            conn.execute("DELETE FROM users")
            conn.execute(
                "DELETE FROM sqlite_sequence WHERE name IN "
                "('users', 'projects', 'issues', 'api_tokens')"
            )

            _insert_users(conn, tables["users"])
            _insert_projects(conn, tables["projects"])
            _insert_issues(conn, tables["issues"])
            _insert_api_tokens(conn, tables["api_tokens"])

            # Config-managed accounts are invariants of every running instance,
            # even if the backup predates them or has older credentials.
            services.sync_builtin_users(conn, settings, now)

            violations = conn.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise InvalidError(
                    "Invalid backup: restored rows violate foreign-key constraints"
                )
        except sqlite3.DatabaseError as exc:
            raise InvalidError(f"Invalid backup: {exc}") from exc

        counts = {
            name: int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])
            for name in _TABLE_NAMES
        }

    return {
        "restored": True,
        "restored_at": utcnow(),
        "counts": counts,
    }
