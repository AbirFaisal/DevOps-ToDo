"""Configuration loading and first-run bootstrapping."""

from __future__ import annotations

import os
import re
import secrets
import string
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.yaml"

GENERATE_PLACEHOLDER = "<generate>"
_PLACEHOLDER_LINE_RE = re.compile(
    r"^(\s*[A-Za-z0-9_.-]+\s*:\s*)(['\"]?)<generate>\2(\s*(?:#.*)?)$"
)
ALLOWED_JWT_ALGORITHMS = ("HS256", "HS384", "HS512")
MIN_JWT_SECRET_LENGTH = 32
RESERVED_MCP_PREFIXES = ("/api", "/static")


class ConfigError(Exception):
    """Raised when config.yaml is missing required or invalid values."""


def _random_password(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _has_placeholder(raw: str) -> bool:
    for line in raw.splitlines():
        if line.lstrip().startswith("#"):
            continue
        if _PLACEHOLDER_LINE_RE.match(line):
            return True
    return False


def _materialize(raw: str) -> str:
    """Replace <generate> placeholders on YAML key-value lines with random secrets."""
    lines = []
    for line in raw.splitlines():
        if not line.lstrip().startswith("#"):
            match = _PLACEHOLDER_LINE_RE.match(line)
            if match:
                prefix, _quote, suffix = match.groups()
                is_password = prefix.lstrip().lower().startswith("password:")
                value = _random_password() if is_password else secrets.token_urlsafe(32)
                line = f"{prefix}{value}{suffix}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def _write_private(path: Path, text: str) -> None:
    """Write a file containing secrets with 0600 permissions from creation."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    try:
        handle = os.fdopen(fd, "w", encoding="utf-8")
    except Exception:
        os.close(fd)
        raise
    with handle:
        handle.write(text)
    try:
        path.chmod(0o600)
    except OSError:
        pass


def ensure_config(path: Path = DEFAULT_CONFIG_PATH) -> Path:
    """Create config.yaml from the example if needed and fill in secrets."""
    path = Path(path).expanduser()
    if not path.exists():
        if not EXAMPLE_CONFIG_PATH.exists():
            raise ConfigError(
                "config.yaml is missing and no config.example.yaml was found to create it."
            )
        _write_private(path, EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"))

    raw = path.read_text(encoding="utf-8")
    if _has_placeholder(raw):
        _write_private(path, _materialize(raw))
    return path


def _require(data: Dict[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(f"config.yaml is missing required key: {dotted}")
        node = node[part]
    return node


def _mapping(data: Dict[str, Any], key: str) -> Dict[str, Any]:
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"config.yaml: {key} must be a mapping")
    return value


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"config.yaml: {name} must be a non-empty string")
    return value.strip()


def _int(value: Any, name: str, minimum: Optional[int] = None, maximum: Optional[int] = None) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"config.yaml: {name} must be an integer")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"config.yaml: {name} must be an integer") from exc
    if minimum is not None and number < minimum:
        raise ConfigError(f"config.yaml: {name} must be at least {minimum}")
    if maximum is not None and number > maximum:
        raise ConfigError(f"config.yaml: {name} must be at most {maximum}")
    return number


def _enum_list(value: Any, name: str) -> list:
    if not isinstance(value, list) or not value:
        raise ConfigError(f"config.yaml: {name} must be a non-empty list")
    cleaned = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(f"config.yaml: {name} entries must be non-empty strings")
        item = item.strip()
        if item not in cleaned:
            cleaned.append(item)
    return cleaned


class Settings:
    """Validated application settings backed by config.yaml."""

    def __init__(self, data: Dict[str, Any], base_dir: Path, path: Optional[Path] = None):
        if not isinstance(data, dict):
            raise ConfigError("config.yaml must contain a mapping at the top level")
        self.data = data
        self.base_dir = Path(base_dir)
        self.path = path

        app_cfg = _mapping(data, "app")
        self.app_name = _string(app_cfg.get("name", "DevOps ToDo"), "app.name")
        self.host = str(app_cfg.get("host", "0.0.0.0"))
        self.port = _int(app_cfg.get("port", 8000), "app.port", minimum=1, maximum=65535)

        db_path = _require(data, "database.path")
        self.db_path = self._resolve(_string(db_path, "database.path"))

        auth = _require(data, "auth")
        if not isinstance(auth, dict):
            raise ConfigError("config.yaml: auth must be a mapping")
        self.jwt_secret = _string(_require(auth, "jwt_secret"), "auth.jwt_secret")
        if len(self.jwt_secret) < MIN_JWT_SECRET_LENGTH:
            raise ConfigError(
                f"config.yaml: auth.jwt_secret must be at least {MIN_JWT_SECRET_LENGTH} characters"
            )
        self.jwt_algorithm = _string(
            auth.get("jwt_algorithm", "HS256"), "auth.jwt_algorithm"
        ).upper()
        if self.jwt_algorithm not in ALLOWED_JWT_ALGORITHMS:
            allowed = ", ".join(ALLOWED_JWT_ALGORITHMS)
            raise ConfigError(f"config.yaml: auth.jwt_algorithm must be one of: {allowed}")
        self.token_expire_minutes = _int(
            auth.get("token_expire_minutes", 720), "auth.token_expire_minutes", minimum=1
        )
        self.min_password_length = _int(
            auth.get("min_password_length", 8), "auth.min_password_length", minimum=4, maximum=256
        )
        self.trust_proxy_headers = bool(auth.get("trust_proxy_headers", False))

        admin = _require(auth, "admin")
        if not isinstance(admin, dict):
            raise ConfigError("config.yaml: auth.admin must be a mapping")
        self.admin_username = _string(_require(admin, "username"), "auth.admin.username")
        self.admin_password = _string(_require(admin, "password"), "auth.admin.password")
        self.admin_display_name = str(admin.get("display_name", "Administrator")).strip() or "Administrator"

        self.severities = _enum_list(_require(data, "issues.severities"), "issues.severities")
        self.statuses = _enum_list(_require(data, "issues.statuses"), "issues.statuses")
        self.default_severity = self.severities[0]
        self.default_status = self.statuses[0]

        mcp = _mapping(data, "mcp")
        self.mcp_enabled = bool(mcp.get("enabled", True))
        raw_mcp_path = str(mcp.get("path", "/mcp")).strip() or "/mcp"
        if not raw_mcp_path.startswith("/"):
            raw_mcp_path = "/" + raw_mcp_path
        normalized_mcp_path = raw_mcp_path.rstrip("/")
        if not normalized_mcp_path or any(
            normalized_mcp_path == prefix or normalized_mcp_path.startswith(prefix + "/")
            for prefix in RESERVED_MCP_PREFIXES
        ):
            raise ConfigError(
                f"config.yaml: mcp.path '{raw_mcp_path}' conflicts with reserved application routes"
            )
        self.mcp_path = normalized_mcp_path
        self.mcp_api_token = str(mcp.get("api_token", "")).strip()
        self.mcp_agent_username = str(mcp.get("agent_username", "agent")).strip() or "agent"
        if self.mcp_enabled:
            if not self.mcp_api_token:
                raise ConfigError("config.yaml: mcp.api_token is required when mcp.enabled is true")
            if self.mcp_agent_username.casefold() == self.admin_username.casefold():
                raise ConfigError(
                    "config.yaml: mcp.agent_username must not be the same as auth.admin.username"
                )

        ui = _mapping(data, "ui")
        page_size = _int(ui.get("page_size", 200), "ui.page_size")
        self.page_size = max(1, min(page_size, 2000))

    def _resolve(self, value: str) -> str:
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = self.base_dir / path
        return str(path)

    def public_config(self) -> Dict[str, Any]:
        """Configuration safe to expose to signed-in browser clients."""
        return {
            "app_name": self.app_name,
            "severities": self.severities,
            "statuses": self.statuses,
            "page_size": self.page_size,
            "min_password_length": self.min_password_length,
            "mcp_path": self.mcp_path if self.mcp_enabled else None,
        }


def load_settings(path: Path = DEFAULT_CONFIG_PATH) -> Settings:
    path = Path(path).expanduser()
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not parse {path}: {exc}") from exc
    if data is None:
        raise ConfigError(f"{path} is empty")
    return Settings(data, base_dir=path.parent, path=path)
