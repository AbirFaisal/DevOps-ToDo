"""Configuration loading and first-run bootstrapping."""

from __future__ import annotations

import os
import re
import secrets
import string
from dataclasses import dataclass
from datetime import time as clock_time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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


def _bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "1"):
            return True
        if lowered in ("false", "no", "0"):
            return False
    raise ConfigError(f"config.yaml: {name} must be true or false")


_S3_DAILY_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_S3_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_S3_IP_RE = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_S3_SSE_VALUES = ("", "AES256", "aws:kms")


@dataclass(frozen=True)
class S3BackupSettings:
    """Validated backup.s3 configuration."""

    enabled: bool = False
    bucket: str = ""
    prefix: str = ""
    region: str = "us-east-1"
    endpoint_url: str = ""
    path_style: bool = False
    access_key_id: str = ""
    secret_access_key: str = ""
    session_token: str = ""
    server_side_encryption: str = ""
    kms_key_id: str = ""
    daily_at: str = "03:30"
    daily_time: clock_time = clock_time(3, 30)
    timezone: str = "UTC"


def _load_s3_settings(cfg: Dict[str, Any]) -> S3BackupSettings:
    enabled = _bool(cfg.get("enabled", False), "backup.s3.enabled")
    if not enabled:
        return S3BackupSettings()

    bucket = _string(cfg.get("bucket"), "backup.s3.bucket")
    if (
        not _S3_BUCKET_RE.match(bucket)
        or ".." in bucket
        or _S3_IP_RE.match(bucket)
    ):
        raise ConfigError(
            "config.yaml: backup.s3.bucket must be a valid S3 bucket name "
            "(3-63 lowercase letters, numbers, dots or hyphens; starts and ends "
            "with a letter or number)"
        )

    raw_prefix = str(cfg.get("prefix", "") or "").strip().replace("\\", "/")
    prefix = raw_prefix.lstrip("/")
    while "//" in prefix:
        prefix = prefix.replace("//", "/")
    if any(character in prefix for character in "\r\n\t"):
        raise ConfigError("config.yaml: backup.s3.prefix contains invalid characters")
    if len(prefix) > 512:
        raise ConfigError("config.yaml: backup.s3.prefix is too long")
    if prefix and not prefix.endswith("/"):
        prefix += "/"

    region = _string(cfg.get("region", "us-east-1"), "backup.s3.region")

    endpoint_url = str(cfg.get("endpoint_url", "") or "").strip()
    if endpoint_url:
        parsed = urlparse(endpoint_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ConfigError(
                "config.yaml: backup.s3.endpoint_url must be an http(s) URL"
            )

    daily_at = str(cfg.get("daily_at", "03:30") or "03:30").strip()
    match = _S3_DAILY_RE.match(daily_at)
    if not match:
        raise ConfigError(
            "config.yaml: backup.s3.daily_at must be a 24-hour HH:MM time"
        )
    daily_time = clock_time(int(match.group(1)), int(match.group(2)))

    timezone_name = str(cfg.get("timezone", "UTC") or "UTC").strip()
    try:
        ZoneInfo(timezone_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(
            f"config.yaml: backup.s3.timezone '{timezone_name}' is not a known IANA timezone"
        ) from exc

    access_key_id = str(cfg.get("access_key_id", "") or "").strip()
    secret_access_key = str(cfg.get("secret_access_key", "") or "").strip()
    session_token = str(cfg.get("session_token", "") or "").strip()
    if bool(access_key_id) != bool(secret_access_key):
        raise ConfigError(
            "config.yaml: backup.s3.access_key_id and secret_access_key must be set together"
        )
    if session_token and not access_key_id:
        raise ConfigError(
            "config.yaml: backup.s3.session_token requires access_key_id and secret_access_key"
        )

    server_side_encryption = str(
        cfg.get("server_side_encryption", "") or ""
    ).strip()
    if server_side_encryption.lower() == "aws:kms":
        server_side_encryption = "aws:kms"
    elif server_side_encryption:
        server_side_encryption = server_side_encryption.upper()
    if server_side_encryption not in _S3_SSE_VALUES:
        raise ConfigError(
            "config.yaml: backup.s3.server_side_encryption must be empty, AES256 or aws:kms"
        )
    kms_key_id = str(cfg.get("kms_key_id", "") or "").strip()
    if kms_key_id and server_side_encryption != "aws:kms":
        raise ConfigError(
            "config.yaml: backup.s3.kms_key_id requires server_side_encryption: aws:kms"
        )

    return S3BackupSettings(
        enabled=True,
        bucket=bucket,
        prefix=prefix,
        region=region,
        endpoint_url=endpoint_url,
        path_style=_bool(cfg.get("path_style", False), "backup.s3.path_style"),
        access_key_id=access_key_id,
        secret_access_key=secret_access_key,
        session_token=session_token,
        server_side_encryption=server_side_encryption,
        kms_key_id=kms_key_id,
        daily_at=daily_at,
        daily_time=daily_time,
        timezone=timezone_name,
    )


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
        self.company_name = str(app_cfg.get("company_name", "") or "").strip()
        if len(self.company_name) > 80:
            raise ConfigError(
                "config.yaml: app.company_name must be 80 characters or fewer"
            )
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

        backup_cfg = _mapping(data, "backup")
        self.backup_s3 = _load_s3_settings(_mapping(backup_cfg, "s3"))

    def _resolve(self, value: str) -> str:
        path = Path(str(value)).expanduser()
        if not path.is_absolute():
            path = self.base_dir / path
        return str(path)

    def public_config(self) -> Dict[str, Any]:
        """Configuration safe to expose to signed-in browser clients."""
        return {
            "app_name": self.app_name,
            "company_name": self.company_name,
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
