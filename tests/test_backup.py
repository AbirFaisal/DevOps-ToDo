from __future__ import annotations

import copy
import json

import pytest
from fastapi.testclient import TestClient

from devopstodo.config import Settings
from devopstodo.main import create_app

ADMIN_PASSWORD = "admin-password"


def make_settings(tmp_path, mcp: bool = False, admin_password: str = ADMIN_PASSWORD) -> Settings:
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
                "password": admin_password,
                "display_name": "Administrator",
            },
        },
        "issues": {
            "severities": ["Critical", "High", "Security", "Medium", "Low"],
            "statuses": ["Open", "In progress", "Fixed", "Won't fix"],
            "default_severity": "Medium",
            "default_status": "Open",
        },
        "mcp": {
            "enabled": mcp,
            "path": "/mcp",
            "api_token": "dtd_shared-agent-token" if mcp else "",
            "agent_username": "agent",
        },
        "ui": {"page_size": 200},
    }
    return Settings(data, tmp_path)


@pytest.fixture()
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture()
def client(settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def auth_headers(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD):
    token = login(client, username, password)["access_token"]
    return {"Authorization": f"Bearer {token}"}


def create_user(client, headers, username="bob", password="bob-password", role="user"):
    response = client.post(
        "/api/users",
        headers=headers,
        json={
            "username": username,
            "password": password,
            "display_name": username.title(),
            "role": role,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def backup(client, headers):
    response = client.get("/api/admin/backup", headers=headers)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    return json.loads(response.text)


def restore(client, headers, payload):
    return client.post("/api/admin/restore", headers=headers, json=payload)


# --------------------------------------------------------------------------- #
# Access control
# --------------------------------------------------------------------------- #

def test_backup_and_restore_require_admin(client):
    assert client.get("/api/admin/backup").status_code == 401
    assert client.post("/api/admin/restore", json={}).status_code == 401

    admin = auth_headers(client)
    create_user(client, admin)
    bob = auth_headers(client, "bob", "bob-password")

    assert client.get("/api/admin/backup", headers=bob).status_code == 403
    assert client.post("/api/admin/restore", headers=bob, json={}).status_code == 403


# --------------------------------------------------------------------------- #
# Export
# --------------------------------------------------------------------------- #

def test_backup_contains_hashes_but_no_plaintext_secrets(client):
    admin = auth_headers(client)
    create_user(client, admin)
    token = client.post("/api/tokens", headers=admin, json={"name": "agent"}).json()["token"]

    payload = backup(client, admin)

    assert payload["format"] == "devopstodo.backup"
    assert payload["version"] == 1
    assert payload["exported_at"]
    assert set(payload["tables"]) == {"users", "projects", "issues", "api_tokens"}

    text = json.dumps(payload)
    assert "bob-password" not in text
    assert ADMIN_PASSWORD not in text
    assert token not in text
    assert all("token" not in row for row in payload["tables"]["api_tokens"])

    admin_row = next(row for row in payload["tables"]["users"] if row["username"] == "admin")
    assert admin_row["password_hash"].startswith("pbkdf2_sha256$")
    assert admin_row["role"] == "admin"
    assert admin_row["is_active"] is True

    assert len(payload["tables"]["api_tokens"]) == 1
    assert len(payload["tables"]["api_tokens"][0]["token_hash"]) == 64


# --------------------------------------------------------------------------- #
# Restore
# --------------------------------------------------------------------------- #

def test_restore_round_trip_restores_all_tables(client):
    admin = auth_headers(client)
    bob = create_user(client, admin)
    bob_headers = auth_headers(client, "bob", "bob-password")

    project = client.post(
        "/api/projects", headers=admin, json={"name": "Web", "key": "WEB"}
    ).json()
    issue = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=bob_headers,
        json={"finding": "Buttons overlap", "severity": "High"},
    ).json()
    token = client.post("/api/tokens", headers=bob_headers, json={"name": "bob-agent"}).json()

    saved = backup(client, admin)
    assert "details" not in saved["tables"]["issues"][0]

    # Mutate everything, then restore the earlier snapshot.
    client.post("/api/projects", headers=admin, json={"name": "Extra", "key": "EXTRA"})
    client.post(
        "/api/users",
        headers=admin,
        json={"username": "eve", "password": "eve-password", "role": "user"},
    )
    client.patch(
        f"/api/users/{bob['id']}", headers=admin, json={"display_name": "Changed"}
    )
    client.delete(f"/api/tokens/{token['id']}", headers=admin)
    client.delete(f"/api/issues/{issue['id']}", headers=admin)

    response = restore(client, admin, saved)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["restored"] is True
    assert body["counts"] == {
        "users": 2,
        "projects": 1,
        "issues": 1,
        "api_tokens": 1,
    }

    users = client.get("/api/users", headers=admin).json()
    assert {user["username"] for user in users} == {"admin", "bob"}
    assert next(user for user in users if user["username"] == "bob")["display_name"] == "Bob"

    projects = client.get("/api/projects", headers=admin).json()
    assert [p["key"] for p in projects] == ["WEB"]
    assert projects[0]["issue_count"] == 1

    issues = client.get(f"/api/projects/{projects[0]['id']}/issues", headers=admin).json()
    assert [i["ref"] for i in issues] == ["WEB-1"]
    assert issues[0]["created_by"] == bob["id"]
    assert issues[0]["created_by_name"] == "bob"

    # Restored API token keeps working.
    assert client.get(
        "/api/auth/me", headers={"Authorization": f"Bearer {token['token']}"}
    ).status_code == 200

    # Sequence allocation continues after the restored issue.
    created = client.post(
        f"/api/projects/{projects[0]['id']}/issues",
        headers=admin,
        json={"finding": "New after restore"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["ref"] == "WEB-2"


def test_restore_accepts_backups_with_legacy_details(client):
    admin = auth_headers(client)
    project = client.post(
        "/api/projects", headers=admin, json={"name": "Web", "key": "WEB"}
    ).json()
    client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": "Buttons overlap", "repro": "open settings"},
    )
    legacy = copy.deepcopy(backup(client, admin))
    legacy["tables"]["issues"][0]["details"] = "old long-form evidence"

    response = restore(client, admin, legacy)
    assert response.status_code == 200, response.text

    issues = client.get(
        f"/api/projects/{project['id']}/issues", headers=admin
    ).json()
    assert issues[0]["repro"] == "open settings"
    assert "details" not in issues[0]
    assert "old long-form evidence" not in json.dumps(backup(client, admin))


def test_restore_reapplies_config_admin_and_agent(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    with TestClient(create_app(settings)) as client:
        admin = auth_headers(client)
        saved = backup(client, admin)
        assert {row["username"] for row in saved["tables"]["users"]} == {"admin", "agent"}

        # A backup from an instance without the MCP agent, and with a demoted
        # admin, must still end up with the config-managed accounts.
        tampered = copy.deepcopy(saved)
        tampered["tables"]["users"] = [
            row for row in tampered["tables"]["users"] if row["username"] != "agent"
        ]
        for row in tampered["tables"]["users"]:
            if row["username"] == "admin":
                row["role"] = "user"
                row["is_active"] = False

        response = restore(client, admin, tampered)
        assert response.status_code == 200, response.text

        users = {user["username"]: user for user in client.get("/api/users", headers=admin).json()}
        assert users["admin"]["role"] == "admin"
        assert users["admin"]["is_active"] is True
        assert users["agent"]["role"] == "user"

        assert client.post(
            "/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}
        ).status_code == 200


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #

def test_restore_rejects_invalid_backups_without_changing_data(client):
    admin = auth_headers(client)
    create_user(client, admin)
    project = client.post(
        "/api/projects", headers=admin, json={"name": "Web", "key": "WEB"}
    ).json()
    client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": "Keep me"},
    )
    saved = backup(client, admin)
    before = client.get("/api/admin/backup", headers=admin).json()

    cases = []
    unsupported = copy.deepcopy(saved)
    unsupported["version"] = 2
    cases.append(unsupported)

    wrong_format = copy.deepcopy(saved)
    wrong_format["format"] = "something.else"
    cases.append(wrong_format)

    missing_table = copy.deepcopy(saved)
    del missing_table["tables"]["issues"]
    cases.append(missing_table)

    duplicate_key = copy.deepcopy(saved)
    duplicate_key["tables"]["projects"].append(
        {**duplicate_key["tables"]["projects"][0], "id": 999, "name": "Copy"}
    )
    cases.append(duplicate_key)

    broken_fk = copy.deepcopy(saved)
    broken_fk["tables"]["issues"][0]["created_by"] = 12345
    cases.append(broken_fk)

    bad_hash = copy.deepcopy(saved)
    bad_hash["tables"]["users"][0]["password_hash"] = "plaintext"
    cases.append(bad_hash)

    for payload in cases:
        response = client.post("/api/admin/restore", headers=admin, json=payload)
        assert response.status_code == 400, response.text
        assert response.json()["detail"].startswith("Invalid backup:")
        assert client.get("/api/admin/backup", headers=admin).json()["tables"] == before["tables"]

    assert client.post(
        "/api/admin/restore", headers=admin, content=b"{not json"
    ).status_code == 400


def test_restore_rejects_non_object_payload(client):
    admin = auth_headers(client)
    response = client.post("/api/admin/restore", headers=admin, json=[1, 2, 3])
    assert response.status_code == 400
    assert response.json()["detail"].startswith("Invalid backup:")
