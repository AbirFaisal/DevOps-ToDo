"""Scheduled S3 backups and optional startup restore."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from . import backup
from .config import DEFAULT_CONFIG_PATH, Settings, ensure_config, load_settings
from .db import utcnow
from .errors import ConflictError, InvalidError, UpstreamError

logger = logging.getLogger("devopstodo.s3")

BACKUP_KEY_RE = re.compile(r"^devopstodo-\d{8}T\d{6}Z\.json$")


# --------------------------------------------------------------------------- #
# S3 operations
# --------------------------------------------------------------------------- #

def build_client(settings: Settings):
    """Create a boto3 S3 client for the configured bucket."""
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - exercised only without extras
        raise UpstreamError(
            "S3 backups require boto3; install it with 'pip install boto3'"
        ) from exc

    s3 = settings.backup_s3
    config = Config(
        connect_timeout=10,
        read_timeout=60,
        retries={"max_attempts": 3, "mode": "standard"},
        s3={"addressing_style": "path" if s3.path_style else "auto"},
    )
    if s3.access_key_id:
        session = boto3.session.Session(
            aws_access_key_id=s3.access_key_id,
            aws_secret_access_key=s3.secret_access_key,
            aws_session_token=s3.session_token or None,
            region_name=s3.region,
        )
    else:
        session = boto3.session.Session(region_name=s3.region)

    kwargs: Dict[str, Any] = {"config": config}
    if s3.endpoint_url:
        kwargs["endpoint_url"] = s3.endpoint_url
    return session.client("s3", **kwargs)


def backup_key(prefix: str, exported_at: str) -> str:
    """Build the timestamped S3 key for a backup document."""
    stamp = exported_at.replace("-", "").replace(":", "")
    return f"{prefix}devopstodo-{stamp}.json"


def upload_backup(
    settings: Settings,
    client=None,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Export the database and upload one JSON backup to S3."""
    s3 = settings.backup_s3
    if not s3.enabled:
        raise InvalidError("S3 backups are disabled")

    payload = payload or backup.export_backup(settings)
    body = backup.serialize_backup(payload)
    key = backup_key(s3.prefix, payload["exported_at"])
    client = client or build_client(settings)

    extra: Dict[str, Any] = {}
    if s3.server_side_encryption:
        extra["ServerSideEncryption"] = s3.server_side_encryption
    if s3.server_side_encryption == "aws:kms" and s3.kms_key_id:
        extra["SSEKMSKeyId"] = s3.kms_key_id

    try:
        client.put_object(
            Bucket=s3.bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            Metadata={
                "format": backup.BACKUP_FORMAT,
                "version": str(backup.BACKUP_VERSION),
            },
            **extra,
        )
    except Exception as exc:
        raise UpstreamError(f"S3 upload failed for s3://{s3.bucket}/{key}: {exc}") from exc

    return {
        "bucket": s3.bucket,
        "key": key,
        "bytes": len(body),
        "uploaded_at": utcnow(),
    }


def list_backup_keys(client, bucket: str, prefix: str) -> List[str]:
    """List timestamped backup objects under a prefix, oldest first."""
    keys: List[str] = []
    token: Optional[str] = None
    while True:
        kwargs: Dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        try:
            response = client.list_objects_v2(**kwargs)
        except Exception as exc:
            raise UpstreamError(
                f"S3 list failed for s3://{bucket}/{prefix}: {exc}"
            ) from exc

        for item in response.get("Contents") or []:
            key = item.get("Key") or ""
            name = key[len(prefix):] if key.startswith(prefix) else ""
            if BACKUP_KEY_RE.match(name):
                keys.append(key)

        if not response.get("IsTruncated"):
            break
        token = response.get("NextContinuationToken")
        if not token:
            break

    keys.sort()
    return keys


def download_backup(client, bucket: str, key: str) -> Dict[str, Any]:
    """Download and parse one backup object with a hard size limit."""
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        raise UpstreamError(
            f"S3 download failed for s3://{bucket}/{key}: {exc}"
        ) from exc

    content_length = response.get("ContentLength")
    if content_length is not None and content_length > backup.MAX_BACKUP_BYTES:
        raise InvalidError(
            f"Backup s3://{bucket}/{key} is too large "
            f"(limit {backup.MAX_BACKUP_BYTES // (1024 * 1024)} MB)"
        )

    body = response.get("Body")
    if body is None:
        raise InvalidError(f"Backup s3://{bucket}/{key} has no body")
    try:
        data = body.read(backup.MAX_BACKUP_BYTES + 1)
    except Exception as exc:
        raise UpstreamError(
            f"S3 download failed for s3://{bucket}/{key}: {exc}"
        ) from exc
    finally:
        close = getattr(body, "close", None)
        if close is not None:
            try:
                close()
            except Exception:
                pass

    if isinstance(data, str):
        data = data.encode("utf-8")
    if len(data) > backup.MAX_BACKUP_BYTES:
        raise InvalidError(
            f"Backup s3://{bucket}/{key} is too large "
            f"(limit {backup.MAX_BACKUP_BYTES // (1024 * 1024)} MB)"
        )

    try:
        payload = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise InvalidError(
            f"Invalid backup from s3://{bucket}/{key}: not valid JSON"
        ) from exc
    return payload


def restore_latest(settings: Settings, client=None) -> Optional[Dict[str, Any]]:
    """Restore the newest backup under the configured prefix."""
    s3 = settings.backup_s3
    if not s3.enabled:
        raise InvalidError("S3 backups are disabled")
    client = client or build_client(settings)

    keys = list_backup_keys(client, s3.bucket, s3.prefix)
    if not keys:
        logger.info(
            "No S3 backups found under s3://%s/%s", s3.bucket, s3.prefix
        )
        return None

    key = keys[-1]
    payload = download_backup(client, s3.bucket, key)
    result = backup.restore_backup(settings, payload)
    return {
        "bucket": s3.bucket,
        "key": key,
        "counts": result["counts"],
        "restored_at": result["restored_at"],
    }


# --------------------------------------------------------------------------- #
# Schedule and status
# --------------------------------------------------------------------------- #

def next_run_at(now: datetime, settings: Settings) -> datetime:
    """Return the next daily run as an aware UTC datetime."""
    s3 = settings.backup_s3
    zone = ZoneInfo(s3.timezone)
    local_now = now.astimezone(zone)
    candidate = datetime.combine(local_now.date(), s3.daily_time, tzinfo=zone)
    if candidate < local_now:
        candidate = datetime.combine(
            local_now.date() + timedelta(days=1), s3.daily_time, tzinfo=zone
        )
    return candidate.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )


@dataclass
class S3BackupStatus:
    last_attempt_at: Optional[str] = None
    last_success_at: Optional[str] = None
    last_key: Optional[str] = None
    last_error: Optional[str] = None
    last_restore_attempt_at: Optional[str] = None
    last_restore_at: Optional[str] = None
    last_restore_key: Optional[str] = None
    last_restore_counts: Optional[Dict[str, int]] = None
    last_restore_note: Optional[str] = None
    last_restore_error: Optional[str] = None
    running: bool = False


class S3BackupRunner:
    """Owns the daily upload loop and startup restore for one process."""

    def __init__(
        self,
        settings: Settings,
        client_factory: Optional[Callable[[], Any]] = None,
    ):
        self.settings = settings
        self.s3 = settings.backup_s3
        self.status = S3BackupStatus()
        self._client_factory = client_factory or (lambda: build_client(settings))
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    def next_run_at(self, now: Optional[datetime] = None) -> datetime:
        return next_run_at(now or datetime.now(timezone.utc), self.settings)

    async def restore_on_startup(self) -> None:
        if not self.s3.enabled:
            return

        self.status.last_restore_attempt_at = utcnow()
        try:
            result = await asyncio.to_thread(
                restore_latest, self.settings, self._client_factory()
            )
            if result is None:
                self.status.last_restore_note = (
                    "No backups were found under the configured prefix."
                )
                return
            self.status.last_restore_at = result["restored_at"]
            self.status.last_restore_key = result["key"]
            self.status.last_restore_counts = result["counts"]
            self.status.last_restore_note = None
            self.status.last_restore_error = None
            logger.info(
                "Restored startup backup s3://%s/%s (%s)",
                result["bucket"],
                result["key"],
                result["counts"],
            )
        except Exception as exc:
            self.status.last_restore_note = None
            self.status.last_restore_error = str(exc)
            logger.exception(
                "Startup restore from S3 failed; continuing with local data"
            )

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="s3-backup")

    async def stop(self) -> None:
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # pragma: no cover - defensive
                logger.exception("S3 backup scheduler stopped unexpectedly")

    async def _run(self) -> None:
        try:
            while not self._stop.is_set():
                target = self.next_run_at()
                delay = max(
                    0.0,
                    (target - datetime.now(timezone.utc)).total_seconds(),
                )
                logger.info("Next S3 backup scheduled for %s", _iso(target))
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=delay)
                    return
                except asyncio.TimeoutError:
                    pass
                await self.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - defensive
            logger.exception("S3 backup scheduler stopped unexpectedly")

    async def run_once(self) -> Optional[Dict[str, Any]]:
        if self._lock.locked():
            logger.info("S3 backup already in progress; skipping this run")
            return None

        async with self._lock:
            self.status.running = True
            self.status.last_attempt_at = utcnow()
            try:
                client = self._client_factory()
                result = await asyncio.to_thread(
                    upload_backup, self.settings, client
                )
                self.status.last_success_at = result["uploaded_at"]
                self.status.last_key = result["key"]
                self.status.last_error = None
                logger.info(
                    "S3 backup uploaded to s3://%s/%s (%s bytes)",
                    result["bucket"],
                    result["key"],
                    result["bytes"],
                )
                return result
            except Exception as exc:
                self.status.last_error = str(exc)
                logger.exception("S3 backup upload failed")
                return None
            finally:
                self.status.running = False

    async def run_manual(self) -> Dict[str, Any]:
        if self._lock.locked():
            raise ConflictError("An S3 backup is already running")
        result = await self.run_once()
        if result is None:
            raise UpstreamError(self.status.last_error or "S3 backup failed")
        return result


def status_payload(settings: Settings, runner: Optional[S3BackupRunner]) -> Dict[str, Any]:
    """Return the non-secret S3 status shown in the admin UI."""
    s3 = settings.backup_s3
    if not s3.enabled or runner is None:
        return {"enabled": False}

    status = runner.status
    return {
        "enabled": True,
        "bucket": s3.bucket,
        "prefix": s3.prefix,
        "region": s3.region,
        "endpoint_url": s3.endpoint_url,
        "path_style": s3.path_style,
        "daily_at": s3.daily_at,
        "timezone": s3.timezone,
        "next_run_at": _iso(runner.next_run_at()),
        "last_attempt_at": status.last_attempt_at,
        "last_success_at": status.last_success_at,
        "last_key": status.last_key,
        "last_error": status.last_error,
        "last_restore_attempt_at": status.last_restore_attempt_at,
        "last_restore_at": status.last_restore_at,
        "last_restore_key": status.last_restore_key,
        "last_restore_counts": status.last_restore_counts,
        "last_restore_note": status.last_restore_note,
        "last_restore_error": status.last_restore_error,
        "running": status.running,
    }


# --------------------------------------------------------------------------- #
# CLI for cron/systemd users
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Upload one DevOps ToDo JSON backup to S3."
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to config.yaml.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Upload one backup and exit (the default action).",
    )
    args = parser.parse_args(argv)

    try:
        settings = load_settings(ensure_config(Path(args.config)))
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    if not settings.backup_s3.enabled:
        print("S3 backups are disabled in config.yaml", file=sys.stderr)
        return 1

    try:
        result = upload_backup(settings)
    except Exception as exc:
        print(f"S3 backup failed: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
