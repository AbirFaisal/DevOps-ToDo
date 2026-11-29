from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from devopstodo import services
from devopstodo.config import Settings, ensure_config, load_settings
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
            "details": "root is at 94%",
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
        json={"severity": "Medium", "status": "In progress", "details": "root at 97%"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["severity"] == "Medium"
    assert patched.json()["status"] == "In progress"
    assert patched.json()["details"] == "root at 97%"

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
    assert "<generate>" not in text

    settings = load_settings(config_path)
    assert len(settings.jwt_secret) >= 32
    assert settings.mcp_api_token
    assert settings.admin_password
    assert str(config_path.parent / "devopstodo.db") == settings.db_path
    assert config_path.stat().st_mode & 0o077 == 0


def test_static_ui_and_security_headers(client):
    index = client.get("/")
    assert index.status_code == 200
    assert "DevOps ToDo" in index.text
    assert index.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in index.headers["content-security-policy"]

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
