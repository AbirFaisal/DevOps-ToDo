"""End-to-end S3 smoke test using a real bucket.

Exercises the same code paths as a deployment:

1. preflight: credentials work and the prefix is empty,
2. upload two timestamped snapshots and verify the newest document,
3. restore the newest snapshot on startup into a fresh database,
4. start normally with an empty prefix,
5. keep local data when the newest snapshot is invalid,
6. remove the objects created under the test prefix.

Credentials come from the standard AWS chain (environment variables, shared
profile or IAM role). They are never accepted as arguments or printed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from devopstodo import backup, s3_backup, services  # noqa: E402
from devopstodo.config import Settings, load_settings  # noqa: E402
from devopstodo.db import init_db  # noqa: E402
from devopstodo.main import create_app  # noqa: E402

ADMIN_PASSWORD = "s3-smoke-admin-password"

CONFIG_TEMPLATE = """\
app:
  name: S3 smoke
  host: 127.0.0.1
  port: 8000
database:
  path: {db_path}
auth:
  jwt_secret: smoke-secret-that-is-long-enough-for-hs256-signing
  jwt_algorithm: HS256
  token_expire_minutes: 60
  min_password_length: 8
  admin:
    username: admin
    password: {password}
    display_name: Administrator
issues:
  severities: [Critical, High, Medium, Low]
  statuses: [Open, In progress, Fixed, Won't fix]
mcp:
  enabled: false
  path: /mcp
  api_token: ""
  agent_username: agent
ui:
  page_size: 200
backup:
  s3:
    enabled: true
    bucket: {bucket}
    prefix: {prefix}
    region: {region}
    endpoint_url: {endpoint_url}
    path_style: {path_style}
    daily_at: "03:30"
    timezone: UTC
"""


class SmokeFailure(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SmokeFailure(message)
    print(f"  ok  {message}")


def write_settings(
    directory: Path,
    *,
    bucket: str,
    prefix: str,
    region: str,
    endpoint_url: str,
    path_style: bool,
    db_name: str = "devopstodo.db",
) -> Settings:
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / "config.yaml"
    config_path.write_text(
        CONFIG_TEMPLATE.format(
            db_path=json.dumps(str(directory / db_name)),
            password=json.dumps(ADMIN_PASSWORD),
            bucket=json.dumps(bucket),
            prefix=json.dumps(prefix),
            region=json.dumps(region),
            endpoint_url=json.dumps(endpoint_url),
            path_style="true" if path_style else "false",
        ),
        encoding="utf-8",
    )
    return load_settings(config_path)


def login(client: TestClient) -> Dict[str, str]:
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": ADMIN_PASSWORD},
    )
    check(response.status_code == 200, "config admin can sign in")
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def project_keys(client: TestClient, headers: Dict[str, str]) -> List[str]:
    response = client.get("/api/projects", headers=headers)
    check(response.status_code == 200, "projects endpoint responds")
    return [project["key"] for project in response.json()]


def seed_source(settings: Settings) -> None:
    init_db(settings.db_path)
    services.ensure_builtin_users(settings)
    project = services.create_project(settings, "S3 smoke", "SMOKE")
    admin = services.get_user_by_username(settings, "admin")
    services.create_issue(
        settings, admin["id"], project["id"], "First finding", "High", "Open", "Run it"
    )
    services.create_issue(
        settings, admin["id"], project["id"], "Second finding", "Low", "Fixed"
    )


def newer_payload(settings: Settings) -> Dict[str, Any]:
    payload = backup.export_backup(settings)
    stale = datetime.now(timezone.utc) - timedelta(days=2)
    payload["exported_at"] = stale.strftime("%Y-%m-%dT%H:%M:%SZ")
    return payload


def list_all_keys(client, bucket: str, prefix: str) -> List[str]:
    keys: List[str] = []
    token: Optional[str] = None
    while True:
        kwargs: Dict[str, Any] = {"Bucket": bucket, "Prefix": prefix}
        if token:
            kwargs["ContinuationToken"] = token
        response = client.list_objects_v2(**kwargs)
        keys.extend(item["Key"] for item in response.get("Contents") or [])
        if not response.get("IsTruncated"):
            break
        token = response.get("NextContinuationToken")
        if not token:
            break
    return keys


def run(args: argparse.Namespace) -> None:
    workdir = Path(tempfile.mkdtemp(prefix="devopstodo-s3-smoke-"))
    client = None
    uploaded_keys: List[str] = []
    prefix = args.prefix
    if not prefix.endswith("/"):
        prefix += "/"

    try:
        source_settings = write_settings(
            workdir / "source",
            bucket=args.bucket,
            prefix=prefix,
            region=args.region,
            endpoint_url=args.endpoint_url,
            path_style=args.path_style,
        )
        client = s3_backup.build_client(source_settings)
        normalized = source_settings.backup_s3.prefix

        print("Preflight")
        client.head_bucket(Bucket=args.bucket)
        print(f"  ok  bucket {args.bucket} is reachable")
        existing = s3_backup.list_backup_keys(client, args.bucket, normalized)
        check(not existing, f"prefix {normalized} is empty")

        print("Upload")
        seed_source(source_settings)
        first = s3_backup.upload_backup(
            source_settings, client=client, payload=newer_payload(source_settings)
        )
        uploaded_keys.append(first["key"])
        check(
            first["key"].startswith(normalized),
            f"uploaded under prefix ({first['key']})",
        )

        services.create_project(source_settings, "Added later", "SECOND")
        newest = s3_backup.upload_backup(source_settings, client=client)
        uploaded_keys.append(newest["key"])
        check(newest["key"] > first["key"], "newest key sorts after the older key")

        keys = s3_backup.list_backup_keys(client, args.bucket, normalized)
        check(keys == sorted(uploaded_keys), "list returns both timestamped objects")

        payload = s3_backup.download_backup(client, args.bucket, newest["key"])
        check(payload["format"] == backup.BACKUP_FORMAT, "downloaded format is correct")
        check(
            {project["key"] for project in payload["tables"]["projects"]}
            == {"SMOKE", "SECOND"},
            "downloaded snapshot contains both projects",
        )

        print("CLI upload")
        time.sleep(1.1)  # key timestamps have one-second resolution
        before = set(s3_backup.list_backup_keys(client, args.bucket, normalized))
        code = s3_backup.main(["--config", str(source_settings.path), "--once"])
        check(code == 0, "CLI exits successfully")
        after = set(s3_backup.list_backup_keys(client, args.bucket, normalized))
        check(len(after - before) == 1, "CLI uploaded one new timestamped object")
        latest_key = sorted(after)[-1]

        print("Startup restore")
        target_settings = write_settings(
            workdir / "target",
            bucket=args.bucket,
            prefix=prefix,
            region=args.region,
            endpoint_url=args.endpoint_url,
            path_style=args.path_style,
        )
        app = create_app(target_settings)
        with TestClient(app) as web:
            headers = login(web)
            check(
                project_keys(web, headers) == ["SMOKE", "SECOND"],
                "startup restored the newest snapshot before serving",
            )
            status = web.get("/api/admin/backup/s3", headers=headers).json()
            check(
                status["last_restore_key"] == latest_key,
                "status reports the restored key",
            )
            check(
                status["last_restore_counts"]["issues"] == 2,
                "status reports restored issue counts",
            )

        print("Empty prefix")
        empty_settings = write_settings(
            workdir / "empty",
            bucket=args.bucket,
            prefix=normalized + "empty/",
            region=args.region,
            endpoint_url=args.endpoint_url,
            path_style=args.path_style,
        )
        with TestClient(create_app(empty_settings)) as web:
            headers = login(web)
            check(project_keys(web, headers) == [], "server starts with no backups")
            status = web.get("/api/admin/backup/s3", headers=headers).json()
            check(
                status["last_restore_note"] is not None,
                "status explains that no backup was found",
            )
        empty_keys = s3_backup.list_backup_keys(
            client, args.bucket, empty_settings.backup_s3.prefix
        )
        check(len(empty_keys) == 1, "enabled S3 uploads one backup at startup")

        print("Invalid newest snapshot")
        bad_prefix = normalized + "invalid/"
        bad_key = bad_prefix + "devopstodo-20260101T000000Z.json"
        client.put_object(
            Bucket=args.bucket,
            Key=bad_key,
            Body=b"{not json",
            ContentType="application/json",
        )
        invalid_settings = write_settings(
            workdir / "invalid",
            bucket=args.bucket,
            prefix=bad_prefix,
            region=args.region,
            endpoint_url=args.endpoint_url,
            path_style=args.path_style,
        )
        init_db(invalid_settings.db_path)
        services.ensure_builtin_users(invalid_settings)
        services.create_project(invalid_settings, "Local only", "LOCAL")
        with TestClient(create_app(invalid_settings)) as web:
            headers = login(web)
            check(
                project_keys(web, headers) == ["LOCAL"],
                "invalid backup leaves local data untouched",
            )
            status = web.get("/api/admin/backup/s3", headers=headers).json()
            check(
                "not valid JSON" in (status["last_restore_error"] or ""),
                "status reports the restore error",
            )

        print("Smoke test passed")
    finally:
        if client is not None and not args.keep:
            print("Cleanup")
            try:
                keys = list_all_keys(client, args.bucket, prefix)
                for start in range(0, len(keys), 500):
                    chunk = keys[start:start + 500]
                    client.delete_objects(
                        Bucket=args.bucket,
                        Delete={"Objects": [{"Key": key} for key in chunk], "Quiet": True},
                    )
                print(f"  ok  deleted {len(keys)} test objects")
            except Exception as exc:  # noqa: BLE001 - report, do not mask the result
                print(
                    f"  !!  could not delete test objects under {prefix}: {exc}",
                    file=sys.stderr,
                )
        elif client is not None:
            print(f"Kept test objects under {prefix}")
        shutil.rmtree(workdir, ignore_errors=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True, help="Bucket dedicated to the test.")
    parser.add_argument(
        "--prefix",
        default=f"smoke/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}/",
        help="Unique prefix; it must be empty before the run.",
    )
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--endpoint-url", default="")
    parser.add_argument("--path-style", action="store_true")
    parser.add_argument("--keep", action="store_true", help="Do not delete test objects.")
    args = parser.parse_args(argv)

    try:
        run(args)
    except SmokeFailure as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - surface boto3/config errors
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
