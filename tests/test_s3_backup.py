from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from devopstodo import backup, s3_backup, services
from devopstodo.config import ConfigError, Settings
from devopstodo.db import init_db
from devopstodo.main import create_app

ADMIN_PASSWORD = "admin-password"


def make_settings(tmp_path: Path, s3: dict | None = None) -> Settings:
    data = {
        "app": {"name": "Test ToDo", "host": "127.0.0.1", "port": 8000},
        "database": {"path": str(tmp_path / "test.db")},
        "auth": {
            "jwt_secret": "test-secret-that-is-long-enough-for-hs256",
            "jwt_algorithm": "HS256",
            "token_expire_minutes": 60,
            "min_password_length": 8,
            "admin": {
                "username": "admin",
                "password": ADMIN_PASSWORD,
                "display_name": "Administrator",
            },
        },
        "issues": {
            "severities": ["Critical", "High", "Medium", "Low"],
            "statuses": ["Open", "In progress", "Fixed", "Won't fix"],
        },
        "mcp": {"enabled": False, "path": "/mcp", "api_token": "", "agent_username": "agent"},
        "ui": {"page_size": 200},
    }
    if s3 is not None:
        data["backup"] = {"s3": s3}
    return Settings(data, tmp_path)


def s3_config(**overrides):
    config = {
        "enabled": True,
        "bucket": "test-bucket",
        "prefix": "backups/devopstodo/",
        "region": "us-east-1",
        "daily_at": "03:30",
        "timezone": "UTC",
    }
    config.update(overrides)
    return config


def login(client: TestClient) -> dict:
    response = client.post(
        "/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def init_local(settings: Settings) -> None:
    init_db(settings.db_path)
    services.ensure_builtin_users(settings)


class FakeBody:
    def __init__(self, data: bytes):
        self.data = data
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            return self.data
        return self.data[:size]

    def close(self) -> None:
        self.closed = True


class FakeS3:
    def __init__(self, objects: dict[str, bytes] | None = None, page_size: int | None = None):
        self.objects = dict(objects or {})
        self.page_size = page_size
        self.puts = []
        self.list_calls = 0
        self.get_calls = []
        self.fail_put = False

    def put_object(self, **kwargs):
        if self.fail_put:
            raise RuntimeError("put denied")
        self.puts.append(kwargs)
        self.objects[kwargs["Key"]] = kwargs["Body"]
        return {}

    def list_objects_v2(self, Bucket, Prefix="", ContinuationToken=None):
        self.list_calls += 1
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        limit = self.page_size or max(len(keys), 1)
        page = keys[start:start + limit]
        next_index = start + len(page)
        next_token = str(next_index) if next_index < len(keys) else None
        response = {
            "Contents": [{"Key": key} for key in page],
            "IsTruncated": next_token is not None,
        }
        if next_token:
            response["NextContinuationToken"] = next_token
        return response

    def get_object(self, Bucket, Key):
        self.get_calls.append(Key)
        data = self.objects.get(Key)
        if data is None:
            raise KeyError(Key)
        if isinstance(data, str):
            data = data.encode("utf-8")
        return {"Body": FakeBody(data), "ContentLength": len(data)}


# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #

def test_s3_defaults_to_disabled(tmp_path):
    settings = make_settings(tmp_path)
    assert settings.backup_s3.enabled is False
    assert settings.backup_s3.daily_at == "03:30"


@pytest.mark.parametrize(
    "overrides",
    [
        {"bucket": ""},
        {"bucket": "UPPER-case"},
        {"bucket": "-leading"},
        {"bucket": "has+plus"},
        {"bucket": "192.168.1.1"},
        {"bucket": "has..dots"},
        {"daily_at": "25:00"},
        {"daily_at": "3:30"},
        {"timezone": "Mars/Olympus"},
        {"access_key_id": "only-key"},
        {"session_token": "token"},
        {"server_side_encryption": "rot13"},
        {"server_side_encryption": "AES256", "kms_key_id": "key-id"},
    ],
)
def test_s3_rejects_invalid_enabled_config(tmp_path, overrides):
    with pytest.raises(ConfigError):
        make_settings(tmp_path, s3=s3_config(**overrides))


def test_s3_prefix_is_normalized(tmp_path):
    settings = make_settings(
        tmp_path, s3=s3_config(prefix="//backups//devopstodo")
    )
    assert settings.backup_s3.prefix == "backups/devopstodo/"


def test_next_run_utc_and_rollover(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config(daily_at="03:30", timezone="UTC"))

    before = datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc)
    assert s3_backup.next_run_at(before, settings) == datetime(
        2026, 11, 29, 3, 30, tzinfo=timezone.utc
    )

    after = datetime(2026, 11, 29, 4, 0, tzinfo=timezone.utc)
    assert s3_backup.next_run_at(after, settings) == datetime(
        2026, 11, 30, 3, 30, tzinfo=timezone.utc
    )


def test_next_run_uses_configured_timezone(tmp_path):
    settings = make_settings(
        tmp_path, s3=s3_config(daily_at="03:30", timezone="Europe/Berlin")
    )
    now = datetime(2026, 1, 15, 1, 0, tzinfo=timezone.utc)  # 02:00 in Berlin
    assert s3_backup.next_run_at(now, settings) == datetime(
        2026, 1, 15, 2, 30, tzinfo=timezone.utc
    )


def test_backup_key_uses_exported_timestamp():
    assert (
        s3_backup.backup_key("backups/", "2026-11-29T20:23:19Z")
        == "backups/devopstodo-20261129T202319Z.json"
    )


# --------------------------------------------------------------------------- #
# Upload and download
# --------------------------------------------------------------------------- #

def test_upload_backup_uses_json_and_metadata(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()

    result = s3_backup.upload_backup(settings, client=fake)

    assert result["bucket"] == "test-bucket"
    assert result["key"].startswith("backups/devopstodo/")
    assert result["bytes"] > 0
    assert len(fake.puts) == 1

    uploaded = fake.puts[0]
    assert uploaded["Bucket"] == "test-bucket"
    assert uploaded["ContentType"] == "application/json"
    assert uploaded["Metadata"] == {"format": "devopstodo.backup", "version": "1"}
    payload = json.loads(uploaded["Body"])
    assert payload["format"] == "devopstodo.backup"
    assert {row["username"] for row in payload["tables"]["users"]} == {"admin"}


def test_upload_adds_sse_options(tmp_path):
    settings = make_settings(
        tmp_path,
        s3=s3_config(
            server_side_encryption="aws:kms", kms_key_id="kms-key-id"
        ),
    )
    init_local(settings)
    fake = FakeS3()

    s3_backup.upload_backup(settings, client=fake)

    uploaded = fake.puts[0]
    assert uploaded["ServerSideEncryption"] == "aws:kms"
    assert uploaded["SSEKMSKeyId"] == "kms-key-id"


def test_list_backup_keys_filters_and_paginates(tmp_path):
    fake = FakeS3(
        {
            "backups/devopstodo/notes.txt": b"ignore",
            "backups/devopstodo/devopstodo-20260101T000000Z.json": b"{}",
            "backups/devopstodo/devopstodo-20260103T000000Z.json": b"{}",
            "backups/devopstodo/devopstodo-20260102T000000Z.json": b"{}",
        },
        page_size=1,
    )

    keys = s3_backup.list_backup_keys(fake, "test-bucket", "backups/devopstodo/")

    assert keys == [
        "backups/devopstodo/devopstodo-20260101T000000Z.json",
        "backups/devopstodo/devopstodo-20260102T000000Z.json",
        "backups/devopstodo/devopstodo-20260103T000000Z.json",
    ]
    assert fake.list_calls == 4


def test_restore_latest_uses_newest_backup(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    services.create_project(settings, "Original", "ORIG")

    old_payload = backup.export_backup(settings)
    services.delete_project(settings, old_payload["tables"]["projects"][0]["id"])
    services.create_project(settings, "Newest", "NEW")
    new_payload = backup.export_backup(settings)

    fake = FakeS3(
        {
            "backups/devopstodo/devopstodo-20260101T000000Z.json": backup.serialize_backup(
                old_payload
            ),
            "backups/devopstodo/devopstodo-20260102T000000Z.json": backup.serialize_backup(
                new_payload
            ),
        }
    )

    services.delete_project(settings, new_payload["tables"]["projects"][0]["id"])

    result = s3_backup.restore_latest(settings, client=fake)

    assert result["key"].endswith("20260102T000000Z.json")
    assert [project["key"] for project in services.list_projects(settings)] == ["NEW"]
    assert fake.get_calls == [result["key"]]


def test_restore_latest_returns_none_without_backups(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()

    assert s3_backup.restore_latest(settings, client=fake) is None
    assert fake.get_calls == []


def test_download_enforces_size_limit(tmp_path, monkeypatch):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    monkeypatch.setattr(s3_backup.backup, "MAX_BACKUP_BYTES", 32)
    fake = FakeS3({"backups/devopstodo/devopstodo-20260101T000000Z.json": b"x" * 64})

    with pytest.raises(Exception) as excinfo:
        s3_backup.restore_latest(settings, client=fake)
    assert "too large" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# Startup restore
# --------------------------------------------------------------------------- #

def _seed_remote_backup(source_settings: Settings, fake: FakeS3) -> dict:
    init_local(source_settings)
    services.create_project(source_settings, "Restored", "REST")
    payload = backup.export_backup(source_settings)
    fake.objects[
        "backups/devopstodo/devopstodo-20260101T000000Z.json"
    ] = backup.serialize_backup(payload)
    return payload


def test_startup_restore_replaces_database_before_serving(tmp_path):
    source = make_settings(tmp_path / "source", s3=None)
    (tmp_path / "source").mkdir(exist_ok=True)
    fake = FakeS3()
    _seed_remote_backup(source, fake)

    target_dir = tmp_path / "target"
    target_dir.mkdir()
    target = make_settings(
        target_dir,
        s3=s3_config(),
    )

    app = create_app(target, s3_client_factory=lambda: fake)
    with TestClient(app) as client:
        headers = login(client)
        projects = client.get("/api/projects", headers=headers).json()
        assert [project["key"] for project in projects] == ["REST"]

    assert fake.get_calls == ["backups/devopstodo/devopstodo-20260101T000000Z.json"]
    assert target.backup_s3.enabled is True


def test_startup_restore_failure_keeps_local_data(tmp_path):
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    target = make_settings(
        target_dir,
        s3=s3_config(),
    )
    init_local(target)
    services.create_project(target, "Keep", "KEEP")

    fake = FakeS3(
        {
            "backups/devopstodo/devopstodo-20260101T000000Z.json": b"{not json"
        }
    )
    app = create_app(target, s3_client_factory=lambda: fake)

    with TestClient(app) as client:
        headers = login(client)
        projects = client.get("/api/projects", headers=headers).json()
        assert [project["key"] for project in projects] == ["KEEP"]

    assert fake.get_calls == ["backups/devopstodo/devopstodo-20260101T000000Z.json"]


def test_startup_restore_always_checks_s3(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()

    app = create_app(settings, s3_client_factory=lambda: fake)
    with TestClient(app):
        pass

    assert fake.list_calls == 1
    assert fake.get_calls == []
    assert len(fake.puts) == 1


def test_enabled_s3_uploads_once_at_startup(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()

    with TestClient(create_app(settings, s3_client_factory=lambda: fake)):
        pass

    assert len(fake.puts) == 1
    assert fake.puts[0]["Key"].startswith("backups/devopstodo/")


def test_startup_restore_with_no_backups_starts_normally(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    fake = FakeS3()

    app = create_app(settings, s3_client_factory=lambda: fake)
    with TestClient(app) as client:
        headers = login(client)
        assert client.get("/api/projects", headers=headers).status_code == 200

    assert fake.list_calls == 1


# --------------------------------------------------------------------------- #
# Admin endpoints
# --------------------------------------------------------------------------- #

def test_s3_status_and_manual_run_require_admin(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()

    app = create_app(settings, s3_client_factory=lambda: fake)
    with TestClient(app) as client:
        assert client.get("/api/admin/backup/s3").status_code == 401
        assert client.post("/api/admin/backup/s3/run").status_code == 401

        admin = login(client)
        status = client.get("/api/admin/backup/s3", headers=admin)
        assert status.status_code == 200
        body = status.json()
        assert body["enabled"] is True
        assert body["bucket"] == "test-bucket"
        assert body["last_restore_note"] is not None
        assert body["next_run_at"].endswith("Z")
        assert body["last_key"] == fake.puts[0]["Key"]
        assert len(fake.puts) == 1

        run = client.post("/api/admin/backup/s3/run", headers=admin)
        assert run.status_code == 200, run.text
        assert run.json()["key"].startswith("backups/devopstodo/")
        assert len(fake.puts) == 2

        created = client.post(
            "/api/users",
            headers=admin,
            json={"username": "bob", "password": "bob-password", "role": "user"},
        )
        assert created.status_code == 201
        bob_token = client.post(
            "/api/auth/login",
            json={"username": "bob", "password": "bob-password"},
        ).json()["access_token"]
        bob = {"Authorization": f"Bearer {bob_token}"}
        assert client.get("/api/admin/backup/s3", headers=bob).status_code == 403
        assert client.post("/api/admin/backup/s3/run", headers=bob).status_code == 403


def test_s3_run_reports_upload_failure(tmp_path):
    settings = make_settings(tmp_path, s3=s3_config())
    init_local(settings)
    fake = FakeS3()
    fake.fail_put = True

    app = create_app(settings, s3_client_factory=lambda: fake)
    with TestClient(app) as client:
        admin = login(client)
        response = client.post("/api/admin/backup/s3/run", headers=admin)
        assert response.status_code == 502
        assert "S3 upload failed" in response.json()["detail"]


def test_s3_endpoints_report_disabled(tmp_path):
    settings = make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        admin = login(client)
        status = client.get("/api/admin/backup/s3", headers=admin)
        assert status.json() == {"enabled": False}
        run = client.post("/api/admin/backup/s3/run", headers=admin)
        assert run.status_code == 400
