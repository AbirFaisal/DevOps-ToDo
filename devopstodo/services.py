"""Shared data-access and business logic used by the REST API and MCP server."""

from __future__ import annotations

import re
import secrets
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .db import connection, utcnow, write_connection
from .errors import ConflictError, ForbiddenError, InvalidError, NotFoundError, UnauthorizedError
from .security import (
    API_TOKEN_PREFIX,
    DUMMY_PASSWORD_HASH,
    constant_time_equals,
    generate_api_token,
    hash_api_token,
    hash_password,
    verify_password,
)

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")
PROJECT_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]{1,9}$")
ISSUE_REF_RE = re.compile(r"^([A-Za-z0-9_-]+)-(\d+)$")

MAX_TITLE = 300
MAX_REPRO = 1000
MAX_DETAILS = 20000
MAX_DESCRIPTION = 2000
MAX_DISPLAY_NAME = 120
MAX_USERNAME = 32
MAX_TOKEN_NAME = 80


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(number, high))


def _clean_text(value: Any, field: str, max_length: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise InvalidError(f"{field} must be text")
    value = value.strip()
    if required and not value:
        raise InvalidError(f"{field} is required")
    if len(value) > max_length:
        raise InvalidError(f"{field} must be at most {max_length} characters")
    return value


def normalize_choice(value: Any, choices: Iterable[str], label: str) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise InvalidError(f"{label} is required")
    text = str(value).strip()
    for choice in choices:
        if choice.casefold() == text.casefold():
            return choice
    allowed = ", ".join(choices)
    raise InvalidError(f"Invalid {label} '{text}'. Allowed values: {allowed}")


def public_user(settings, row: sqlite3.Row) -> Dict[str, Any]:
    username = row["username"]
    is_config_admin = username.casefold() == settings.admin_username.casefold()
    is_config_agent = bool(
        settings.mcp_enabled
        and not is_config_admin
        and username.casefold() == settings.mcp_agent_username.casefold()
    )
    return {
        "id": row["id"],
        "username": username,
        "display_name": row["display_name"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "is_config_admin": is_config_admin,
        "is_config_agent": is_config_agent,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _issue_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "ref": f"{row['project_key']}-{row['seq']}",
        "project_id": row["project_id"],
        "project_key": row["project_key"],
        "project_name": row["project_name"],
        "seq": row["seq"],
        "finding": row["finding"],
        "repro": row["repro"],
        "details": row["details"],
        "severity": row["severity"],
        "status": row["status"],
        "created_by": row["created_by"],
        "created_by_name": row["created_by_name"],
        "updated_by": row["updated_by"],
        "updated_by_name": row["updated_by_name"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


ISSUE_SELECT = """
SELECT i.id, i.project_id, i.seq, i.finding, i.repro, i.details, i.severity, i.status,
       i.created_by, i.updated_by, i.created_at, i.updated_at,
       p.key AS project_key, p.name AS project_name,
       cu.username AS created_by_name, uu.username AS updated_by_name
FROM issues i
JOIN projects p ON p.id = i.project_id
LEFT JOIN users cu ON cu.id = i.created_by
LEFT JOIN users uu ON uu.id = i.updated_by
"""


# --------------------------------------------------------------------------- #
# Users and authentication
# --------------------------------------------------------------------------- #

def get_user_by_id(settings, user_id: int) -> Optional[sqlite3.Row]:
    with connection(settings) as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def get_user_by_username(settings, username: str) -> Optional[sqlite3.Row]:
    with connection(settings) as conn:
        return conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def list_users(settings) -> List[Dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY username COLLATE NOCASE ASC"
        ).fetchall()
        return [public_user(settings, row) for row in rows]


def ensure_builtin_users(settings) -> None:
    """Create/sync the configured admin and the MCP agent account."""
    now = utcnow()
    with write_connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (settings.admin_username,)
        ).fetchone()
        if row is None:
            password_hash = hash_password(settings.admin_password)
            conn.execute(
                """INSERT INTO users (username, password_hash, display_name, role, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, 'admin', 1, ?, ?)""",
                (
                    settings.admin_username,
                    password_hash,
                    settings.admin_display_name,
                    now,
                    now,
                ),
            )
        else:
            password_changed = not verify_password(
                row["password_hash"], settings.admin_password
            )
            meta_changed = (
                row["display_name"] != settings.admin_display_name
                or row["role"] != "admin"
                or not row["is_active"]
            )
            if password_changed:
                conn.execute(
                    """UPDATE users
                       SET password_hash = ?, display_name = ?, role = 'admin',
                           is_active = 1, token_version = token_version + 1, updated_at = ?
                       WHERE id = ?""",
                    (
                        hash_password(settings.admin_password),
                        settings.admin_display_name,
                        now,
                        row["id"],
                    ),
                )
            elif meta_changed:
                conn.execute(
                    """UPDATE users
                       SET display_name = ?, role = 'admin', is_active = 1, updated_at = ?
                       WHERE id = ?""",
                    (settings.admin_display_name, now, row["id"]),
                )

        if settings.mcp_enabled and settings.mcp_agent_username.casefold() != settings.admin_username.casefold():
            agent = conn.execute(
                "SELECT * FROM users WHERE username = ?", (settings.mcp_agent_username,)
            ).fetchone()
            if agent is None:
                conn.execute(
                    """INSERT INTO users (username, password_hash, display_name, role, is_active, created_at, updated_at)
                       VALUES (?, ?, ?, 'user', 1, ?, ?)""",
                    (
                        settings.mcp_agent_username,
                        hash_password(secrets.token_urlsafe(32)),
                        "Agent",
                        now,
                        now,
                    ),
                )
            elif agent["role"] != "user" or not agent["is_active"]:
                # The account backing the shared MCP token is config-managed:
                # keep it usable and non-admin like the startup admin sync.
                conn.execute(
                    "UPDATE users SET role = 'user', is_active = 1, updated_at = ? WHERE id = ?",
                    (now, agent["id"]),
                )


def authenticate_login(
    settings, username: str, password: str
) -> Optional[Tuple[Dict[str, Any], int]]:
    with connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
    if row is None or not row["is_active"]:
        verify_password(DUMMY_PASSWORD_HASH, password)
        return None
    if not verify_password(row["password_hash"], password):
        return None
    return public_user(settings, row), int(row["token_version"])


def authenticate_user(settings, username: str, password: str) -> Optional[Dict[str, Any]]:
    authenticated = authenticate_login(settings, username, password)
    return None if authenticated is None else authenticated[0]


def validate_password(settings, password: str) -> str:
    if not isinstance(password, str) or len(password) < settings.min_password_length:
        raise InvalidError(
            f"Password must be at least {settings.min_password_length} characters"
        )
    if len(password) > 256:
        raise InvalidError("Password must be at most 256 characters")
    return password


def _validate_role(role: Any) -> str:
    value = str(role or "user").strip().lower()
    if value not in ("admin", "user"):
        raise InvalidError("Role must be 'admin' or 'user'")
    return value


def _ensure_not_last_admin(conn, user_id: int) -> None:
    remaining = conn.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1 AND id != ?",
        (user_id,),
    ).fetchone()[0]
    if remaining == 0:
        raise ConflictError("At least one active admin must remain")


def create_user(
    settings,
    username: str,
    password: str,
    display_name: str = "",
    role: str = "user",
) -> Dict[str, Any]:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise InvalidError(
            "Username must be 3-32 characters, start with a letter or digit, and use only letters, digits, '.', '_' or '-'"
        )
    password = validate_password(settings, password)
    display_name = _clean_text(display_name, "Display name", MAX_DISPLAY_NAME) or username
    role = _validate_role(role)
    now = utcnow()
    try:
        with write_connection(settings) as conn:
            cur = conn.execute(
                """INSERT INTO users (username, password_hash, display_name, role, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1, ?, ?)""",
                (username, hash_password(password), display_name, role, now, now),
            )
            row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return public_user(settings, row)
    except sqlite3.IntegrityError as exc:
        raise ConflictError(f"User '{username}' already exists") from exc


def update_user(
    settings,
    actor: Dict[str, Any],
    user_id: int,
    display_name: Optional[str] = None,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
    password: Optional[str] = None,
) -> Dict[str, Any]:
    with write_connection(settings) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise NotFoundError("User not found")

        is_config_admin = row["username"].casefold() == settings.admin_username.casefold()
        is_config_agent = bool(
            settings.mcp_enabled
            and not is_config_admin
            and row["username"].casefold() == settings.mcp_agent_username.casefold()
        )
        if is_config_admin:
            if role is not None and _validate_role(role) != "admin":
                raise ForbiddenError("The configured admin must remain an admin")
            if is_active is not None and not is_active:
                raise ForbiddenError("The configured admin cannot be deactivated")
        if is_config_agent:
            if role is not None and _validate_role(role) != row["role"]:
                raise ForbiddenError("The MCP agent account role is managed by config.yaml")
            if is_active is not None and not is_active:
                raise ForbiddenError("The MCP agent account cannot be deactivated")
        if user_id == actor["id"] and is_active is not None and not is_active:
            raise ForbiddenError("You cannot deactivate your own account")

        sets = []
        values: List[Any] = []
        if display_name is not None:
            sets.append("display_name = ?")
            values.append(
                _clean_text(display_name, "Display name", MAX_DISPLAY_NAME)
                or row["username"]
            )
        if role is not None:
            new_role = _validate_role(role)
            if row["role"] == "admin" and new_role != "admin" and row["is_active"]:
                _ensure_not_last_admin(conn, user_id)
            sets.append("role = ?")
            values.append(new_role)
        if is_active is not None:
            if row["role"] == "admin" and row["is_active"] and not is_active:
                _ensure_not_last_admin(conn, user_id)
            sets.append("is_active = ?")
            values.append(1 if is_active else 0)
        if password is not None:
            validate_password(settings, password)
            sets.append("password_hash = ?")
            values.append(hash_password(password))
            sets.append("token_version = token_version + 1")

        if sets:
            sets.append("updated_at = ?")
            values.append(utcnow())
            values.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", values)

        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return public_user(settings, row)


def delete_user(settings, actor: Dict[str, Any], user_id: int) -> None:
    with write_connection(settings) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            raise NotFoundError("User not found")
        if user_id == actor["id"]:
            raise ForbiddenError("You cannot delete your own account")
        if row["username"].casefold() == settings.admin_username.casefold():
            raise ForbiddenError("The configured admin cannot be deleted")
        if (
            settings.mcp_enabled
            and row["username"].casefold() == settings.mcp_agent_username.casefold()
        ):
            raise ForbiddenError("The MCP agent account cannot be deleted")
        if row["role"] == "admin" and row["is_active"]:
            _ensure_not_last_admin(conn, user_id)
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# --------------------------------------------------------------------------- #
# API tokens
# --------------------------------------------------------------------------- #

def create_api_token(
    settings, actor: Dict[str, Any], name: str, user_id: Optional[int] = None
) -> Dict[str, Any]:
    if user_id is None:
        target_id = actor["id"]
    else:
        try:
            target_id = int(user_id)
        except (TypeError, ValueError) as exc:
            raise InvalidError("Invalid user_id") from exc
    if target_id != actor["id"] and actor["role"] != "admin":
        raise ForbiddenError("Only admins can create tokens for other users")
    name = _clean_text(name, "Token name", MAX_TOKEN_NAME, required=True)

    with write_connection(settings) as conn:
        target = conn.execute("SELECT * FROM users WHERE id = ?", (target_id,)).fetchone()
        if target is None:
            raise NotFoundError("User not found")
        token = generate_api_token()
        now = utcnow()
        cur = conn.execute(
            """INSERT INTO api_tokens (user_id, name, token_hash, prefix, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (target_id, name, hash_api_token(token), token[:12], now),
        )
        return {
            "id": cur.lastrowid,
            "user_id": target_id,
            "username": target["username"],
            "name": name,
            "prefix": token[:12],
            "created_at": now,
            "last_used_at": None,
            "token": token,
        }


def list_api_tokens(
    settings, actor: Dict[str, Any], user_id: Optional[int] = None
) -> List[Dict[str, Any]]:
    target_id = actor["id"] if user_id is None else int(user_id)
    if target_id != actor["id"] and actor["role"] != "admin":
        raise ForbiddenError("Only admins can view tokens for other users")
    with connection(settings) as conn:
        rows = conn.execute(
            """SELECT t.id, t.user_id, t.name, t.prefix, t.created_at, t.last_used_at, u.username
               FROM api_tokens t JOIN users u ON u.id = t.user_id
               WHERE t.user_id = ? ORDER BY t.id DESC""",
            (target_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def revoke_api_token(settings, actor: Dict[str, Any], token_id: int) -> None:
    with write_connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM api_tokens WHERE id = ?", (token_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("Token not found")
        if row["user_id"] != actor["id"] and actor["role"] != "admin":
            raise ForbiddenError("You cannot revoke this token")
        conn.execute("DELETE FROM api_tokens WHERE id = ?", (token_id,))


def resolve_request_token(settings, token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Resolve a bearer token: shared MCP token or a per-user API token."""
    if not token:
        return None
    token = token.strip()

    if (
        settings.mcp_enabled
        and settings.mcp_api_token
        and constant_time_equals(token, settings.mcp_api_token)
    ):
        row = get_user_by_username(settings, settings.mcp_agent_username)
        if row is None or not row["is_active"]:
            return None
        return public_user(settings, row)

    if not token.startswith(API_TOKEN_PREFIX):
        return None

    token_hash = hash_api_token(token)
    with connection(settings) as conn:
        row = conn.execute(
            """SELECT u.* FROM api_tokens t JOIN users u ON u.id = t.user_id
               WHERE t.token_hash = ? AND u.is_active = 1""",
            (token_hash,),
        ).fetchone()
    if row is None:
        return None
    now = utcnow()
    with write_connection(settings) as conn:
        conn.execute(
            "UPDATE api_tokens SET last_used_at = ? WHERE token_hash = ?", (now, token_hash)
        )
    return public_user(settings, row)


# --------------------------------------------------------------------------- #
# Projects
# --------------------------------------------------------------------------- #

def _project_dict(row: sqlite3.Row, issue_count: Optional[int] = None) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "key": row["key"],
        "name": row["name"],
        "description": row["description"],
        "position": row["position"],
        "created_at": row["created_at"],
        "issue_count": row["issue_count"] if issue_count is None else issue_count,
    }


def _resolve_project(conn, project_ref: Any) -> sqlite3.Row:
    text = str(project_ref).strip()
    row = None
    if isinstance(project_ref, int) or text.isdigit():
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (int(text),)
        ).fetchone()
    if row is None:
        row = conn.execute(
            "SELECT * FROM projects WHERE key = ? COLLATE NOCASE", (text,)
        ).fetchone()
    if row is None:
        raise NotFoundError(f"Project '{project_ref}' not found")
    return row


def list_projects(settings) -> List[Dict[str, Any]]:
    with connection(settings) as conn:
        rows = conn.execute(
            """SELECT p.id, p.key, p.name, p.description, p.position, p.created_at,
                      (SELECT COUNT(*) FROM issues i WHERE i.project_id = p.id) AS issue_count
               FROM projects p ORDER BY p.position ASC, p.name COLLATE NOCASE ASC"""
        ).fetchall()
        return [_project_dict(row) for row in rows]


def get_project(settings, project_ref: Any) -> Dict[str, Any]:
    with connection(settings) as conn:
        row = _resolve_project(conn, project_ref)
        count = conn.execute(
            "SELECT COUNT(*) FROM issues WHERE project_id = ?", (row["id"],)
        ).fetchone()[0]
        return _project_dict(row, issue_count=count)


def _derive_key(conn, name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]", "", name).upper()[:8]
    if not base or not base[0].isalpha():
        base = "P" + base
    base = base[:8] or "PROJ"
    candidate = base
    suffix = 2
    while conn.execute(
        "SELECT 1 FROM projects WHERE key = ? COLLATE NOCASE", (candidate,)
    ).fetchone():
        suffix_text = str(suffix)
        candidate = (base[: 10 - len(suffix_text)] + suffix_text)
        suffix += 1
        if suffix > 99:
            candidate = "P" + secrets.token_hex(3).upper()
            break
    return candidate


def validate_project_key(key: Any) -> str:
    value = str(key).strip().upper()
    if not PROJECT_KEY_RE.match(value):
        raise InvalidError(
            "Project key must be 2-10 characters, start with a letter, and contain only letters and digits"
        )
    return value


def create_project(
    settings, name: str, key: Optional[str] = None, description: str = ""
) -> Dict[str, Any]:
    name = _clean_text(name, "Project name", 80, required=True)
    description = _clean_text(description, "Description", MAX_DESCRIPTION)
    with write_connection(settings) as conn:
        position = (
            conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM projects").fetchone()[0]
        )
        project_key = validate_project_key(key) if key else _derive_key(conn, name)
        try:
            cur = conn.execute(
                """INSERT INTO projects (key, name, description, position, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (project_key, name, description, position, utcnow()),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"Project key '{project_key}' already exists") from exc
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return _project_dict(row, issue_count=0)


def update_project(
    settings,
    project_id: int,
    name: Optional[str] = None,
    key: Optional[str] = None,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    with write_connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("Project not found")
        sets = []
        values: List[Any] = []
        if name is not None:
            sets.append("name = ?")
            values.append(_clean_text(name, "Project name", 80, required=True))
        if key is not None:
            sets.append("key = ?")
            values.append(validate_project_key(key))
        if description is not None:
            sets.append("description = ?")
            values.append(_clean_text(description, "Description", MAX_DESCRIPTION))
        if sets:
            values.append(project_id)
            try:
                conn.execute(
                    f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", values
                )
            except sqlite3.IntegrityError as exc:
                raise ConflictError("Project key already exists") from exc
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        count = conn.execute(
            "SELECT COUNT(*) FROM issues WHERE project_id = ?", (project_id,)
        ).fetchone()[0]
        return _project_dict(row, issue_count=count)


def delete_project(settings, project_id: int) -> None:
    with write_connection(settings) as conn:
        row = conn.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if row is None:
            raise NotFoundError("Project not found")
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))


# --------------------------------------------------------------------------- #
# Issues
# --------------------------------------------------------------------------- #

def list_issues(
    settings,
    project_ref: Any,
    status: Optional[str] = None,
    severity: Optional[str] = None,
    query: Optional[str] = None,
    limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    with connection(settings) as conn:
        project = _resolve_project(conn, project_ref)
        sql = ISSUE_SELECT + " WHERE i.project_id = ?"
        params: List[Any] = [project["id"]]
        if status:
            sql += " AND i.status = ? COLLATE NOCASE"
            params.append(normalize_choice(status, settings.statuses, "status"))
        if severity:
            sql += " AND i.severity = ? COLLATE NOCASE"
            params.append(normalize_choice(severity, settings.severities, "severity"))
        if query and query.strip():
            needle = "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            sql += (
                " AND ((p.key || '-' || i.seq) LIKE ? ESCAPE '\\'"
                " OR i.finding LIKE ? ESCAPE '\\'"
                " OR i.repro LIKE ? ESCAPE '\\'"
                " OR i.details LIKE ? ESCAPE '\\')"
            )
            params.extend([needle, needle, needle, needle])
        sql += " ORDER BY i.seq ASC LIMIT ?"
        params.append(_clamp_int(limit, settings.page_size, 1, 2000))
        rows = conn.execute(sql, params).fetchall()
        return [_issue_dict(row) for row in rows]


def resolve_issue(conn, ref: Any) -> sqlite3.Row:
    text = str(ref).strip()
    row = None
    if isinstance(ref, int) or text.isdigit():
        row = conn.execute(
            ISSUE_SELECT + " WHERE i.id = ?", (int(text),)
        ).fetchone()
    if row is None:
        match = ISSUE_REF_RE.match(text)
        if not match:
            raise NotFoundError(f"Issue '{ref}' not found")
        key, seq = match.group(1), int(match.group(2))
        row = conn.execute(
            ISSUE_SELECT + " WHERE p.key = ? COLLATE NOCASE AND i.seq = ?", (key, seq)
        ).fetchone()
    if row is None:
        raise NotFoundError(f"Issue '{ref}' not found")
    return row


def get_issue(settings, ref: Any) -> Dict[str, Any]:
    with connection(settings) as conn:
        return _issue_dict(resolve_issue(conn, ref))


def _prepare_issue_fields(
    settings,
    finding: Any,
    severity: Optional[str] = None,
    status: Optional[str] = None,
    repro: Any = "",
    details: Any = "",
) -> Tuple[str, str, str, str, str]:
    clean_finding = _clean_text(finding, "Finding", MAX_TITLE, required=True)
    clean_repro = _clean_text(repro, "Repro", MAX_REPRO)
    clean_details = _clean_text(details, "Details", MAX_DETAILS)
    severity_value = normalize_choice(
        severity if severity not in (None, "") else settings.default_severity,
        settings.severities,
        "severity",
    )
    status_value = normalize_choice(
        status if status not in (None, "") else settings.default_status,
        settings.statuses,
        "status",
    )
    return clean_finding, clean_repro, clean_details, severity_value, status_value


def _allocate_next_seq(conn, project_id: int) -> int:
    conn.execute(
        "UPDATE projects SET next_seq = next_seq + 1 WHERE id = ?", (project_id,)
    )
    return conn.execute(
        "SELECT next_seq FROM projects WHERE id = ?", (project_id,)
    ).fetchone()[0]


def create_issue(
    settings,
    actor_id: Optional[int],
    project_ref: Any,
    finding: str,
    severity: Optional[str] = None,
    status: Optional[str] = None,
    repro: str = "",
    details: str = "",
) -> Dict[str, Any]:
    clean_finding, clean_repro, clean_details, severity_value, status_value = (
        _prepare_issue_fields(settings, finding, severity, status, repro, details)
    )
    with write_connection(settings) as conn:
        project = _resolve_project(conn, project_ref)
        seq = _allocate_next_seq(conn, project["id"])
        now = utcnow()
        cur = conn.execute(
            """INSERT INTO issues
               (project_id, seq, finding, repro, details, severity, status,
                created_by, updated_by, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                project["id"],
                seq,
                clean_finding,
                clean_repro,
                clean_details,
                severity_value,
                status_value,
                actor_id,
                actor_id,
                now,
                now,
            ),
        )
        row = conn.execute(
            ISSUE_SELECT + " WHERE i.id = ?", (cur.lastrowid,)
        ).fetchone()
        return _issue_dict(row)


def bulk_create_issues(
    settings,
    actor_id: Optional[int],
    project_ref: Any,
    items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not isinstance(items, list) or not items:
        raise InvalidError("issues must be a non-empty list")
    if len(items) > 100:
        raise InvalidError("At most 100 issues can be created at once")

    prepared: List[Tuple[str, str, str, str, str]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise InvalidError(f"issues[{index}] must be an object")
        try:
            prepared.append(
                _prepare_issue_fields(
                    settings,
                    finding=item.get("finding", ""),
                    severity=item.get("severity"),
                    status=item.get("status"),
                    repro=item.get("repro", ""),
                    details=item.get("details", ""),
                )
            )
        except InvalidError as exc:
            raise InvalidError(f"issues[{index}]: {exc.message}") from exc

    with write_connection(settings) as conn:
        project = _resolve_project(conn, project_ref)
        now = utcnow()
        created: List[Dict[str, Any]] = []
        for clean_finding, clean_repro, clean_details, severity_value, status_value in prepared:
            seq = _allocate_next_seq(conn, project["id"])
            cur = conn.execute(
                """INSERT INTO issues
                   (project_id, seq, finding, repro, details, severity, status,
                    created_by, updated_by, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    project["id"],
                    seq,
                    clean_finding,
                    clean_repro,
                    clean_details,
                    severity_value,
                    status_value,
                    actor_id,
                    actor_id,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                ISSUE_SELECT + " WHERE i.id = ?", (cur.lastrowid,)
            ).fetchone()
            created.append(_issue_dict(row))
        return created


def update_issue(
    settings,
    actor_id: Optional[int],
    ref: Any,
    finding: Optional[str] = None,
    repro: Optional[str] = None,
    details: Optional[str] = None,
    severity: Optional[str] = None,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    sets = []
    values: List[Any] = []
    if finding is not None:
        sets.append("finding = ?")
        values.append(_clean_text(finding, "Finding", MAX_TITLE, required=True))
    if repro is not None:
        sets.append("repro = ?")
        values.append(_clean_text(repro, "Repro", MAX_REPRO))
    if details is not None:
        sets.append("details = ?")
        values.append(_clean_text(details, "Details", MAX_DETAILS))
    if severity is not None:
        sets.append("severity = ?")
        values.append(normalize_choice(severity, settings.severities, "severity"))
    if status is not None:
        sets.append("status = ?")
        values.append(normalize_choice(status, settings.statuses, "status"))

    with write_connection(settings) as conn:
        row = resolve_issue(conn, ref)
        if not sets:
            return _issue_dict(row)
        sets.extend(["updated_by = ?", "updated_at = ?"])
        values.extend([actor_id, utcnow(), row["id"]])
        conn.execute(f"UPDATE issues SET {', '.join(sets)} WHERE id = ?", values)
        row = conn.execute(ISSUE_SELECT + " WHERE i.id = ?", (row["id"],)).fetchone()
        return _issue_dict(row)


def delete_issue(settings, ref: Any) -> Dict[str, Any]:
    with write_connection(settings) as conn:
        row = resolve_issue(conn, ref)
        deleted = _issue_dict(row)
        conn.execute("DELETE FROM issues WHERE id = ?", (row["id"],))
        return deleted
