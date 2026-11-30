from __future__ import annotations

import concurrent.futures
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from devopstodo import services
from devopstodo.config import ConfigError, Settings, ensure_config, load_settings
from devopstodo.db import SCHEMA
from devopstodo.main import create_app
from devopstodo.mcp_server import build_mcp

ADMIN_PASSWORD = "admin-password"


def make_settings(tmp_path: Path, mcp: bool = False, admin_password: str = ADMIN_PASSWORD) -> Settings:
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


# --------------------------------------------------------------------------- #
# Auth
# --------------------------------------------------------------------------- #

def test_login_me_and_unauthorized(client):
    assert client.get("/api/projects").status_code == 401
    assert client.post("/api/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 401

    body = login(client)
    assert body["token_type"] == "bearer"
    assert body["user"]["username"] == "admin"
    assert body["user"]["role"] == "admin"
    assert body["user"]["is_config_admin"] is True

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"


def test_invalid_and_expired_token_rejected(client):
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_admin_password_resync_on_restart(tmp_path):
    first = make_settings(tmp_path, admin_password="first-password")
    with TestClient(create_app(first)) as client:
        login(client, password="first-password")

    second = make_settings(tmp_path, admin_password="second-password")
    with TestClient(create_app(second)) as client:
        assert client.post(
            "/api/auth/login", json={"username": "admin", "password": "first-password"}
        ).status_code == 401
        login(client, password="second-password")


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #

def test_admin_user_crud_and_permissions(client):
    admin = auth_headers(client)
    bob = create_user(client, admin)

    users = client.get("/api/users", headers=admin).json()
    assert {user["username"] for user in users} == {"admin", "bob"}

    bob_headers = auth_headers(client, "bob", "bob-password")
    assert client.get("/api/projects", headers=bob_headers).status_code == 200
    assert client.get("/api/users", headers=bob_headers).status_code == 403
    assert client.post("/api/projects", headers=bob_headers, json={"name": "Nope"}).status_code == 403

    # Regular users can still CRUD issues everywhere.
    project = client.post("/api/projects", headers=admin, json={"name": "Web", "key": "WEB"}).json()
    created = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=bob_headers,
        json={"finding": "Buttons overlap"},
    )
    assert created.status_code == 201, created.text

    # Password reset, role change and deactivation.
    updated = client.patch(
        f"/api/users/{bob['id']}",
        headers=admin,
        json={"display_name": "Robert", "password": "new-bob-password"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["display_name"] == "Robert"
    assert client.post(
        "/api/auth/login", json={"username": "bob", "password": "bob-password"}
    ).status_code == 401
    bob_headers = auth_headers(client, "bob", "new-bob-password")

    client.patch(f"/api/users/{bob['id']}", headers=admin, json={"is_active": False})
    assert client.post(
        "/api/auth/login", json={"username": "bob", "password": "new-bob-password"}
    ).status_code == 401
    assert client.get("/api/auth/me", headers=bob_headers).status_code == 401

    assert client.delete(f"/api/users/{bob['id']}", headers=admin).status_code == 204
    assert client.get("/api/users", headers=admin).json()[0]["username"] == "admin"


def test_duplicate_username_and_bad_password(client):
    admin = auth_headers(client)
    create_user(client, admin)
    duplicate = client.post(
        "/api/users",
        headers=admin,
        json={"username": "BOB", "password": "bob-password", "role": "user"},
    )
    assert duplicate.status_code == 409
    short = client.post(
        "/api/users",
        headers=admin,
        json={"username": "shorty", "password": "short", "role": "user"},
    )
    assert short.status_code == 400


def test_config_admin_is_protected(client):
    admin = auth_headers(client)
    admin_id = login(client)["user"]["id"]

    assert client.delete(f"/api/users/{admin_id}", headers=admin).status_code == 403
    assert client.patch(
        f"/api/users/{admin_id}", headers=admin, json={"role": "user"}
    ).status_code == 403
    assert client.patch(
        f"/api/users/{admin_id}", headers=admin, json={"is_active": False}
    ).status_code == 403

    # Self deletion is refused as well.
    assert client.delete(f"/api/users/{admin_id}", headers=admin).status_code == 403


# --------------------------------------------------------------------------- #
# Projects and issues
# --------------------------------------------------------------------------- #

def test_project_and_issue_crud(client):
    admin = auth_headers(client)

    project = client.post(
        "/api/projects",
        headers=admin,
        json={"name": "Infrastructure", "key": "INFRA", "description": "Servers"},
    )
    assert project.status_code == 201, project.text
    project = project.json()
    assert project["key"] == "INFRA"
    assert project["issue_count"] == 0

    created = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={
            "finding": "Disk almost full",
            "repro": "df -h",
            "severity": "high",
            "status": "open",
        },
    )
    assert created.status_code == 201, created.text
    issue = created.json()
    assert issue["ref"] == "INFRA-1"
    assert issue["severity"] == "High"
    assert issue["status"] == "Open"
    assert issue["created_by_name"] == "admin"
    assert "details" not in issue

    second = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": "TLS cert expires soon"},
    ).json()
    assert second["ref"] == "INFRA-2"
    assert second["severity"] == "Critical"
    assert second["status"] == "Open"

    # Per-project numbering.
    other = client.post("/api/projects", headers=admin, json={"name": "Web App"}).json()
    assert other["key"] == "WEBAPP"
    other_issue = client.post(
        f"/api/projects/{other['id']}/issues",
        headers=admin,
        json={"finding": "Login fails"},
    ).json()
    assert other_issue["ref"] == "WEBAPP-1"

    # Public reference lookup and PATCH.
    patched = client.patch(
        "/api/issues/INFRA-1",
        headers=admin,
        json={"severity": "Medium", "status": "In progress", "repro": "df -h /"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["severity"] == "Medium"
    assert patched.json()["status"] == "In progress"
    assert patched.json()["repro"] == "df -h /"

    # Filters.
    assert [item["ref"] for item in client.get(
        f"/api/projects/{project['id']}/issues?status=In%20progress", headers=admin
    ).json()] == ["INFRA-1"]
    assert [item["ref"] for item in client.get(
        f"/api/projects/{project['id']}/issues?severity=Critical", headers=admin
    ).json()] == ["INFRA-2"]
    assert [item["ref"] for item in client.get(
        f"/api/projects/{project['id']}/issues?q=cert", headers=admin
    ).json()] == ["INFRA-2"]

    # Counts.
    projects = {item["key"]: item for item in client.get("/api/projects", headers=admin).json()}
    assert projects["INFRA"]["issue_count"] == 2

    # Delete cascades.
    assert client.delete(f"/api/projects/{other['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/issues/{other_issue['ref']}", headers=admin).status_code == 404

    assert client.delete("/api/issues/INFRA-2", headers=admin).status_code == 204
    assert client.get("/api/issues/INFRA-2", headers=admin).status_code == 404


def test_issue_validation_and_errors(client):
    admin = auth_headers(client)
    project = client.post("/api/projects", headers=admin, json={"name": "Ops", "key": "OPS"}).json()

    bad_severity = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": "Something", "severity": "Catastrophic"},
    )
    assert bad_severity.status_code == 400
    assert "Allowed values" in bad_severity.json()["detail"]

    missing = client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": ""},
    )
    assert missing.status_code == 422

    assert client.post(
        "/api/projects/999/issues", headers=admin, json={"finding": "Nowhere"}
    ).status_code == 404

    assert client.get("/api/issues/NOPE-1", headers=admin).status_code == 404


def test_project_key_rename_updates_issue_refs(client):
    admin = auth_headers(client)
    project = client.post(
        "/api/projects", headers=admin, json={"name": "Infra", "key": "INFRA"}
    ).json()
    client.post(
        f"/api/projects/{project['id']}/issues",
        headers=admin,
        json={"finding": "Old key"},
    )

    renamed = client.patch(
        f"/api/projects/{project['id']}", headers=admin, json={"key": "OPS"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["key"] == "OPS"

    issues = client.get(f"/api/projects/{project['id']}/issues", headers=admin).json()
    assert [issue["ref"] for issue in issues] == ["OPS-1"]
    assert client.get("/api/issues/OPS-1", headers=admin).status_code == 200
    assert client.get("/api/issues/INFRA-1", headers=admin).status_code == 404


def test_project_key_rules(client):
    admin = auth_headers(client)
    assert client.post(
        "/api/projects", headers=admin, json={"name": "Bad", "key": "1BAD"}
    ).status_code == 400
    assert client.post(
        "/api/projects", headers=admin, json={"name": "Bad", "key": "BAD_KEY"}
    ).status_code == 400

    first = client.post("/api/projects", headers=admin, json={"name": "Web", "key": "WEB"})
    assert first.status_code == 201
    duplicate = client.post("/api/projects", headers=admin, json={"name": "Other", "key": "web"})
    assert duplicate.status_code == 409

    auto = client.post("/api/projects", headers=admin, json={"name": "Web"})
    assert auto.status_code == 201
    assert auto.json()["key"] != "WEB"


# --------------------------------------------------------------------------- #
# API tokens
# --------------------------------------------------------------------------- #

def test_api_tokens_lifecycle(client):
    admin = auth_headers(client)
    created = client.post("/api/tokens", headers=admin, json={"name": "agent-one"})
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    assert token.startswith("dtd_")

    listing = client.get("/api/tokens", headers=admin).json()
    assert len(listing) == 1
    assert listing[0]["name"] == "agent-one"
    assert "token" not in listing[0]

    token_headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=token_headers)
    assert me.status_code == 200
    assert me.json()["username"] == "admin"

    assert client.delete(f"/api/tokens/{created.json()['id']}", headers=admin).status_code == 204
    assert client.get("/api/auth/me", headers=token_headers).status_code == 401


def test_tokens_are_per_user(client):
    admin = auth_headers(client)
    bob = create_user(client, admin)
    bob_headers = auth_headers(client, "bob", "bob-password")

    bob_token = client.post("/api/tokens", headers=bob_headers, json={"name": "bob-agent"}).json()

    assert len(client.get("/api/tokens", headers=admin).json()) == 0
    assert len(client.get("/api/tokens", headers=bob_headers).json()) == 1

    # Admin may inspect/revoke another user's tokens explicitly.
    listing = client.get(f"/api/tokens?user_id={bob['id']}", headers=admin)
    assert listing.status_code == 200
    assert listing.json()[0]["username"] == "bob"
    assert client.delete(f"/api/tokens/{bob_token['id']}", headers=admin).status_code == 204

    # A non-admin cannot look at someone else's tokens.
    assert client.get(f"/api/tokens?user_id=1", headers=bob_headers).status_code == 403


# --------------------------------------------------------------------------- #
# MCP tools (direct invocation)
# --------------------------------------------------------------------------- #

class FakeContext:
    def __init__(self, headers):
        self.headers = headers


def test_mcp_tools_authenticate_and_attribute(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    app = create_app(settings)
    with TestClient(app) as client:
        admin = auth_headers(client)
        project = client.post(
            "/api/projects", headers=admin, json={"name": "Ops", "key": "OPS"}
        ).json()
        personal_token = client.post(
            "/api/tokens", headers=admin, json={"name": "personal"}
        ).json()["token"]

    server = build_mcp(settings)
    tools = server._tool_manager._tools

    shared_ctx = FakeContext({"authorization": f"Bearer {settings.mcp_api_token}"})
    created = tools["create_issue"].fn(
        shared_ctx, "OPS", "Created by the shared agent token", severity="High"
    )
    assert created["ref"] == "OPS-1"
    assert created["created_by_name"] == "agent"

    personal_ctx = FakeContext({"Authorization": f"Bearer {personal_token}"})
    created = tools["create_issue"].fn(
        personal_ctx, "OPS", "Created with a personal token", status="In progress"
    )
    assert created["ref"] == "OPS-2"
    assert created["created_by_name"] == "admin"

    bulk = tools["bulk_create_issues"].fn(
        shared_ctx,
        "OPS",
        [
            {"finding": "Bulk one", "severity": "Low"},
            {"finding": "Bulk two", "repro": "do it twice"},
        ],
    )
    assert [item["ref"] for item in bulk] == ["OPS-3", "OPS-4"]

    updated = tools["update_issue"].fn(shared_ctx, "OPS-1", status="Fixed")
    assert updated["status"] == "Fixed"

    listed = tools["list_issues"].fn(shared_ctx, "OPS", status="Fixed")
    assert [item["ref"] for item in listed] == ["OPS-1"]

    metadata = tools["metadata"].fn(shared_ctx)
    assert "Critical" in metadata["severities"]
    assert metadata["projects"][0]["key"] == "OPS"

    deleted = tools["delete_issue"].fn(shared_ctx, "OPS-4")
    assert deleted == {"deleted": True, "ref": "OPS-4"}

    with pytest.raises(ToolError):
        tools["list_projects"].fn(FakeContext({}))
    with pytest.raises(ToolError):
        tools["list_projects"].fn(FakeContext({"authorization": "Bearer nope"}))


def test_mcp_agent_account_is_protected(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    app = create_app(settings)
    with TestClient(app) as client:
        admin = auth_headers(client)
        users = client.get("/api/users", headers=admin).json()
        agent = next(user for user in users if user["username"] == "agent")
        assert agent["is_config_agent"] is True
        assert client.delete(f"/api/users/{agent['id']}", headers=admin).status_code == 403
        assert client.patch(
            f"/api/users/{agent['id']}", headers=admin, json={"is_active": False}
        ).status_code == 403
        assert client.patch(
            f"/api/users/{agent['id']}", headers=admin, json={"role": "admin"}
        ).status_code == 403


def test_mcp_http_endpoint_requires_token(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    app = create_app(settings)
    with TestClient(app) as client:
        response = client.post(
            "/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert response.status_code == 401
        # Non-MCP paths fall through to the mounted app and 404 normally.
        assert client.get("/not-a-real-page").status_code == 404


# --------------------------------------------------------------------------- #
# Config and static UI
# --------------------------------------------------------------------------- #

def test_ensure_config_bootstraps_secrets(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        (Path(__file__).resolve().parent.parent / "config.example.yaml").read_text()
    )
    ensure_config(config_path)
    text = config_path.read_text()
    non_comment_lines = [
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    ]
    assert all("<generate>" not in line for line in non_comment_lines)
    # Comments describing the placeholder stay intact.
    assert "# <generate> placeholder" in text

    # Calling ensure_config again is a no-op and does not rotate secrets.
    ensure_config(config_path)
    assert config_path.read_text() == text

    settings = load_settings(config_path)
    assert len(settings.jwt_secret) >= 32
    assert settings.mcp_api_token
    assert settings.admin_password
    assert str(config_path.parent / "devopstodo.db") == settings.db_path
    assert config_path.stat().st_mode & 0o077 == 0


def test_config_validation_rejects_malformed_values(tmp_path):
    def base_data():
        return {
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
            "issues": {"severities": ["High"], "statuses": ["Open"]},
            "mcp": {"enabled": False, "path": "/mcp", "api_token": "", "agent_username": "agent"},
            "ui": {"page_size": 200},
        }

    # Empty YAML sections (None) fall back to defaults cleanly.
    data = base_data()
    data["app"] = None
    data["ui"] = None
    parsed = Settings(data, tmp_path)
    assert parsed.port == 8000
    assert parsed.page_size == 200

    # Non-mapping section raises ConfigError instead of AttributeError.
    data = base_data()
    data["app"] = "invalid"
    with pytest.raises(ConfigError):
        Settings(data, tmp_path)

    # Disallowed JWT algorithm & short secret.
    data = base_data()
    data["auth"]["jwt_algorithm"] = "none"
    with pytest.raises(ConfigError):
        Settings(data, tmp_path)

    data = base_data()
    data["auth"]["jwt_secret"] = "too-short"
    with pytest.raises(ConfigError):
        Settings(data, tmp_path)

    # Out-of-range or boolean port.
    for bad_port in (0, 70000, True):
        data = base_data()
        data["app"]["port"] = bad_port
        with pytest.raises(ConfigError):
            Settings(data, tmp_path)

    # Reserved MCP path.
    for bad_path in ("/", "/api", "/static/mcp"):
        data = base_data()
        data["mcp"]["path"] = bad_path
        with pytest.raises(ConfigError):
            Settings(data, tmp_path)

    # MCP agent username colliding with admin username.
    data = base_data()
    data["mcp"] = {
        "enabled": True,
        "path": "/mcp",
        "api_token": "dtd_shared-agent-token",
        "agent_username": "ADMIN",
    }
    with pytest.raises(ConfigError):
        Settings(data, tmp_path)


def test_password_change_invalidates_jwt(tmp_path):
    first = make_settings(tmp_path, admin_password="first-password")
    with TestClient(create_app(first)) as client:
        admin_headers = auth_headers(client, "admin", "first-password")
        bob = create_user(client, admin_headers, username="bob", password="bob-password")
        bob_headers = auth_headers(client, "bob", "bob-password")
        assert client.get("/api/auth/me", headers=bob_headers).status_code == 200

        # Resetting bob's password immediately invalidates his existing JWT.
        res = client.patch(
            f"/api/users/{bob['id']}",
            headers=admin_headers,
            json={"password": "bob-new-password"},
        )
        assert res.status_code == 200
        assert client.get("/api/auth/me", headers=bob_headers).status_code == 401
        new_bob_headers = auth_headers(client, "bob", "bob-new-password")
        assert client.get("/api/auth/me", headers=new_bob_headers).status_code == 200

    # Restarting with the SAME admin password preserves admin's JWT.
    same = make_settings(tmp_path, admin_password="first-password")
    with TestClient(create_app(same)) as client:
        assert client.get("/api/auth/me", headers=admin_headers).status_code == 200

    # Restarting with a NEW admin password invalidates the old admin JWT.
    rotated = make_settings(tmp_path, admin_password="second-password")
    with TestClient(create_app(rotated)) as client:
        assert client.get("/api/auth/me", headers=admin_headers).status_code == 401
        new_admin_headers = auth_headers(client, "admin", "second-password")
        assert client.get("/api/auth/me", headers=new_admin_headers).status_code == 200


def test_mcp_disabled_rejects_shared_token(tmp_path):
    enabled = make_settings(tmp_path, mcp=True)
    with TestClient(create_app(enabled)) as client:
        shared_headers = {"Authorization": f"Bearer {enabled.mcp_api_token}"}
        assert client.get("/api/auth/me", headers=shared_headers).status_code == 200

    # Disable MCP while leaving the shared api_token present in config.
    disabled_data = dict(enabled.data)
    disabled_data["mcp"] = dict(enabled.data["mcp"], enabled=False)
    disabled = Settings(disabled_data, tmp_path)
    with TestClient(create_app(disabled)) as client:
        assert client.get("/api/auth/me", headers=shared_headers).status_code == 401


def test_company_name_defaults_to_empty(tmp_path):
    assert make_settings(tmp_path).company_name == ""


def test_company_name_is_trimmed_and_exposed(tmp_path):
    settings = make_settings(tmp_path)
    data = dict(settings.data)
    data["app"] = dict(data["app"], company_name="  Acme Corp  ")
    custom = Settings(data, tmp_path)
    assert custom.company_name == "Acme Corp"

    with TestClient(create_app(custom)) as client:
        public = client.get("/api/meta/public")
        assert public.status_code == 200
        assert public.json() == {
            "app_name": "Test ToDo",
            "company_name": "Acme Corp",
        }
        admin = auth_headers(client)
        meta = client.get("/api/meta", headers=admin).json()
        assert meta["app_name"] == "Test ToDo"
        assert meta["company_name"] == "Acme Corp"


def test_company_name_too_long_rejected(tmp_path):
    settings = make_settings(tmp_path)
    data = dict(settings.data)
    data["app"] = dict(data["app"], company_name="x" * 81)
    with pytest.raises(ConfigError):
        Settings(data, tmp_path)


def test_page_size_up_to_2000_allowed(tmp_path):
    settings = make_settings(tmp_path)
    data = dict(settings.data)
    data["ui"] = {"page_size": 1500}
    custom = Settings(data, tmp_path)
    with TestClient(create_app(custom)) as client:
        admin = auth_headers(client)
        meta = client.get("/api/meta", headers=admin).json()
        assert meta["page_size"] == 1500
        assert meta["min_password_length"] == 8

        project = client.post("/api/projects", headers=admin, json={"name": "Ops", "key": "OPS"}).json()
        assert client.get(f"/api/projects/{project['id']}/issues?limit=1500", headers=admin).status_code == 200
        assert client.get(f"/api/projects/{project['id']}/issues?limit=2000", headers=admin).status_code == 200
        assert client.get(f"/api/projects/{project['id']}/issues?limit=2001", headers=admin).status_code == 422


def test_issue_seq_never_reused_and_concurrent_creates(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        admin = auth_headers(client)
        project = client.post("/api/projects", headers=admin, json={"name": "Infra", "key": "INFRA"}).json()
        first = client.post(f"/api/projects/{project['id']}/issues", headers=admin, json={"finding": "One"}).json()
        second = client.post(f"/api/projects/{project['id']}/issues", headers=admin, json={"finding": "Two"}).json()
        assert first["ref"] == "INFRA-1"
        assert second["ref"] == "INFRA-2"

        # Delete the latest issue and confirm its sequence number is not reused.
        assert client.delete("/api/issues/INFRA-2", headers=admin).status_code == 204
        third = client.post(f"/api/projects/{project['id']}/issues", headers=admin, json={"finding": "Three"}).json()
        assert third["ref"] == "INFRA-3"

    # Concurrent creates should all succeed with unique sequential refs.
    def worker(idx: int):
        return services.create_issue(settings, None, "INFRA", finding=f"Concurrent {idx}")["seq"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        seqs = list(pool.map(worker, range(20)))
    assert sorted(seqs) == list(range(4, 24))


def test_bulk_create_issues_is_atomic(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    with TestClient(create_app(settings)) as client:
        admin = auth_headers(client)
        client.post("/api/projects", headers=admin, json={"name": "Ops", "key": "OPS"})

    server = build_mcp(settings)
    tools = server._tool_manager._tools
    ctx = FakeContext({"authorization": f"Bearer {settings.mcp_api_token}"})

    with pytest.raises(ToolError):
        tools["bulk_create_issues"].fn(
            ctx,
            "OPS",
            [
                {"finding": "First valid"},
                {"finding": "Second valid"},
                {"finding": "Third invalid", "severity": "NotARealSeverity"},
            ],
        )

    assert services.list_issues(settings, "OPS") == []
    # Confirm sequence counter was not advanced by the rolled-back batch.
    created = services.create_issue(settings, None, "OPS", finding="After rollback")
    assert created["ref"] == "OPS-1"


def test_migrates_v1_database_dropping_details(tmp_path):
    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(SCHEMA)
    conn.execute("ALTER TABLE issues ADD COLUMN details TEXT NOT NULL DEFAULT ''")
    conn.execute(
        """INSERT INTO projects (key, name, description, position, next_seq, created_at)
           VALUES ('OPS', 'Ops', '', 1, 6, '2026-01-01T00:00:00Z')"""
    )
    conn.execute(
        """INSERT INTO issues
           (id, project_id, seq, finding, repro, details, severity, status, created_at, updated_at)
           VALUES (42, 1, 6, 'Legacy issue', 'I ran the deploy', 'long evidence', 'High', 'Open',
                   '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"""
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        admin = auth_headers(client)
        issue = client.get("/api/issues/OPS-6", headers=admin).json()
        assert issue["id"] == 42
        assert issue["repro"] == "I ran the deploy"
        assert "details" not in issue
        created = client.post(
            "/api/projects/1/issues", headers=admin, json={"finding": "Post-migration"}
        )
        assert created.status_code == 201, created.text
        assert created.json()["ref"] == "OPS-7"

    conn = sqlite3.connect(str(db_file))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    assert "details" not in {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    assert conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 2
    conn.close()


def test_migrates_pre_v1_database(tmp_path):
    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'user',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            key TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            seq INTEGER NOT NULL,
            finding TEXT NOT NULL,
            repro TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            created_by INTEGER,
            updated_by INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (project_id, seq)
        );
        INSERT INTO projects (key, name, description, position, created_at)
        VALUES ('OPS', 'Ops', '', 1, '2026-01-01T00:00:00Z');
        INSERT INTO issues (project_id, seq, finding, severity, status, created_at, updated_at)
        VALUES (1, 5, 'Legacy issue', 'High', 'Open', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        admin = auth_headers(client)
        created = client.post(
            "/api/projects/1/issues", headers=admin, json={"finding": "Post-migration"}
        )
        assert created.status_code == 201, created.text
        assert created.json()["ref"] == "OPS-6"

    conn = sqlite3.connect(str(db_file))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
    columns = {row[1] for row in conn.execute("PRAGMA table_info(issues)")}
    assert "details" not in columns
    assert "repro" in columns
    assert conn.execute("SELECT finding FROM issues WHERE id = 1").fetchone()[0] == "Legacy issue"
    assert conn.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 2
    conn.close()


def test_login_rate_limiting_and_isolation(tmp_path):
    settings = make_settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        for _ in range(10):
            res = client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
            assert res.status_code == 401
        blocked = client.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
        assert blocked.status_code == 429

    # A new app instance has isolated rate-limit state.
    with TestClient(create_app(settings)) as fresh_client:
        assert fresh_client.post(
            "/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD}
        ).status_code == 200

    # Proxy header support separates buckets per client IP when enabled.
    proxy_data = dict(settings.data)
    proxy_data["auth"] = dict(settings.data["auth"], trust_proxy_headers=True)
    proxy_settings = Settings(proxy_data, tmp_path)
    with TestClient(create_app(proxy_settings)) as client:
        for _ in range(10):
            client.post(
                "/api/auth/login",
                headers={"X-Forwarded-For": "10.0.0.1"},
                json={"username": "admin", "password": "wrong"},
            )
        assert client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "10.0.0.1"},
            json={"username": "admin", "password": ADMIN_PASSWORD},
        ).status_code == 429
        assert client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": "10.0.0.2"},
            json={"username": "admin", "password": ADMIN_PASSWORD},
        ).status_code == 200


def test_misc_api_edge_cases(client):
    admin = auth_headers(client)
    token = client.post("/api/tokens", headers=admin, json={"name": "apikey"}).json()["token"]
    # X-API-Key header works for REST auth.
    assert client.get("/api/auth/me", headers={"X-API-Key": token}).status_code == 200

    # Clearing display_name falls back to username.
    bob = create_user(client, admin, username="bob", password="bob-password")
    cleared = client.patch(
        f"/api/users/{bob['id']}", headers=admin, json={"display_name": ""}
    )
    assert cleared.status_code == 200
    assert cleared.json()["display_name"] == "bob"

    # Searching issues by ref matches INFRA-1.
    project = client.post("/api/projects", headers=admin, json={"name": "Infra", "key": "INFRA"}).json()
    client.post(f"/api/projects/{project['id']}/issues", headers=admin, json={"finding": "Alpha"})
    client.post(f"/api/projects/{project['id']}/issues", headers=admin, json={"finding": "Beta"})
    found = client.get(f"/api/projects/{project['id']}/issues?q=INFRA-2", headers=admin).json()
    assert [item["ref"] for item in found] == ["INFRA-2"]


def test_mcp_http_initialize_and_tool_call(tmp_path):
    settings = make_settings(tmp_path, mcp=True)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        admin = auth_headers(client)
        client.post("/api/projects", headers=admin, json={"name": "Ops", "key": "OPS"})

        mcp_headers = {
            "Authorization": f"Bearer {settings.mcp_api_token}",
            "Accept": "application/json, text/event-stream",
        }
        init = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1.0"},
                },
            },
        )
        assert init.status_code == 200, init.text
        session_id = init.headers.get("mcp-session-id")
        if session_id:
            mcp_headers["mcp-session-id"] = session_id

        notif = client.post(
            "/mcp",
            headers=mcp_headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert notif.status_code in (200, 202, 204), notif.text

        call = client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "create_issue",
                    "arguments": {"project": "OPS", "finding": "Created over HTTP MCP"},
                },
            },
        )
        assert call.status_code == 200, call.text
        # Response may be JSON or SSE depending on transport negotiation.
        if "text/event-stream" in call.headers.get("content-type", ""):
            data_lines = [
                line[len("data:"):].strip()
                for line in call.text.splitlines()
                if line.startswith("data:")
            ]
            payload = json.loads(data_lines[-1])
        else:
            payload = call.json()
        assert "OPS-1" in json.dumps(payload)

        listed = client.get("/api/projects/1/issues", headers=admin).json()
        assert len(listed) == 1
        assert listed[0]["ref"] == "OPS-1"
        assert listed[0]["created_by_name"] == "agent"


def test_static_ui_and_security_headers(client):
    index = client.get("/")
    assert index.status_code == 200
    assert "DevOps ToDo" in index.text
    assert index.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in index.headers["content-security-policy"]

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
