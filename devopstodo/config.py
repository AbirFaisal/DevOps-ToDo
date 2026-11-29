"""Configuration loading and first-run bootstrapping."""

from __future__ import annotations

import secrets
import string
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.yaml"

GENERATE_PLACEHOLDER = "<generate>"


class ConfigError(Exception):
    """Raised when config.yaml is missing required or invalid values."""


def _random_password(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def _materialize(raw: str) -> str:
    """Replace <generate> placeholders in raw YAML text with random secrets."""
    lines = []
    for line in raw.splitlines():
        if GENERATE_PLACEHOLDER in line:
            is_password = line.lstrip().lower().startswith("password:")
            value = _random_password() if is_password else secrets.token_urlsafe(32)
            line = line.replace(GENERATE_PLACEHOLDER, value)
        lines.append(line)
    return "\n".join(lines) + "\n"


def _write_private(path: Path, text: str) -> None:
    """Write a file containing secrets without making it world-readable."""
    path.write_text(text, encoding="utf-8")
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
    if GENERATE_PLACEHOLDER in raw:
        _write_private(path, _materialize(raw))
    return path


def _require(data: Dict[str, Any], dotted: str) -> Any:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(f"config.yaml is missing required key: {dotted}")
        node = node[part]
    return node


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"config.yaml: {name} must be a non-empty string")
    return value.strip()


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

        self.app_name = _string(data.get("app", {}).get("name", "DevOps ToDo"), "app.name")
        self.host = str(data.get("app", {}).get("host", "0.0.0.0"))
        try:
            self.port = int(data.get("app", {}).get("port", 8000))
        except (TypeError, ValueError) as exc:
            raise ConfigError("config.yaml: app.port must be an integer") from exc

        db_path = _require(data, "database.path")
        self.db_path = self._resolve(db_path)

        auth = _require(data, "auth")
        self.jwt_secret = _string(_require(auth, "jwt_secret"), "auth.jwt_secret")
        self.jwt_algorithm = str(auth.get("jwt_algorithm", "HS256"))
        try:
            self.token_expire_minutes = int(auth.get("token_expire_minutes", 720))
        except (TypeError, ValueError) as exc:
            raise ConfigError("config.yaml: auth.token_expire_minutes must be an integer") from exc
        if self.token_expire_minutes <= 0:
            raise ConfigError("config.yaml: auth.token_expire_minutes must be positive")

        try:
            self.min_password_length = int(auth.get("min_password_length", 8))
        except (TypeError, ValueError) as exc:
            raise ConfigError("config.yaml: auth.min_password_length must be an integer") from exc
        if self.min_password_length < 4:
            raise ConfigError("config.yaml: auth.min_password_length must be at least 4")

        admin = _require(auth, "admin")
        self.admin_username = _string(_require(admin, "username"), "auth.admin.username")
        self.admin_password = _string(_require(admin, "password"), "auth.admin.password")
        self.admin_display_name = str(admin.get("display_name", "Administrator")).strip() or "Administrator"

        self.severities = _enum_list(_require(data, "issues.severities"), "issues.severities")
        self.statuses = _enum_list(_require(data, "issues.statuses"), "issues.statuses")
        self.default_severity = self.severities[0]
        self.default_status = self.statuses[0]

        mcp = data.get("mcp") or {}
        self.mcp_enabled = bool(mcp.get("enabled", True))
        mcp_path = str(mcp.get("path", "/mcp")).strip() or "/mcp"
        if not mcp_path.startswith("/"):
            mcp_path = "/" + mcp_path
        self.mcp_path = mcp_path.rstrip("/") or "/mcp"
        self.mcp_api_token = str(mcp.get("api_token", "")).strip()
        self.mcp_agent_username = str(mcp.get("agent_username", "agent")).strip() or "agent"
        if self.mcp_enabled and not self.mcp_api_token:
            raise ConfigError("config.yaml: mcp.api_token is required when mcp.enabled is true")

        try:
            self.page_size = int(data.get("ui", {}).get("page_size", 200))
        except (TypeError, ValueError) as exc:
            raise ConfigError("config.yaml: ui.page_size must be an integer") from exc
        self.page_size = max(1, min(self.page_size, 2000))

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
