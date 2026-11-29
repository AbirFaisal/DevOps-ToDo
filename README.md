# DevOps ToDo

A small, self-hosted issue tracker for DevOps teams: project tabs across the top, an
issue table per project, admin-managed users, and a built-in MCP server so agents can
file and update issues directly.

![DevOps ToDo board](docs/screenshot.png)

## Features

- **Project tabs** — each project has its own issue table; admins manage projects.
- **Full issue CRUD** — create and edit in a modal, delete with confirmation, and change
  severity/status inline with the same chip dropdowns as the reference design.
- **Fields match `example.html`** — Severity, ID (`INFRA-12`), Finding, Repro in a phrase,
  Status, plus optional longer Details.
- **Multi-user auth** — username/password login, JWT bearer sessions, PBKDF2 password
  hashing, login throttling.
- **Roles** — admins manage users and projects; every signed-in user can CRUD issues in
  every project.
- **Built-in MCP server** — streamable HTTP at `/mcp`, with shared-token or per-user API
  token auth, so agents act with real attribution.
- **Single config file** — secrets, admin credentials, database path, severities/statuses
  and page size live in `config.yaml`.
- **SQLite** — WAL mode, no external services, easy backups.

## Quick start

Requires Python 3.10+ (the MCP SDK does not support 3.9). Tested on Python 3.15.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open <http://localhost:8000>.

On first run, `run.py` copies `config.example.yaml` to `config.yaml` and replaces every
`<generate>` placeholder with a random value, including the admin password. Read it from
`config.yaml`:

```bash
grep -A3 'admin:' config.yaml
```

Change the admin password (and anything else) in `config.yaml`, then restart. The
configured admin is re-applied at startup: it always exists, stays an active admin, and
its password follows the config file.

Useful overrides:

```bash
python run.py --config /etc/devopstodo/config.yaml --host 0.0.0.0 --port 8080
```

## Configuration

`config.yaml` is created from [`config.example.yaml`](config.example.yaml). Relative
paths resolve against the directory containing the config file.

| Key | Purpose |
| --- | --- |
| `app.name` | Name shown in the header and login page. |
| `app.host`, `app.port` | Bind address and port used by `run.py`. |
| `database.path` | SQLite file path. |
| `auth.jwt_secret` | HMAC secret for JWTs. Generate a long random value. |
| `auth.jwt_algorithm` | JWT algorithm (`HS256`). |
| `auth.token_expire_minutes` | Session lifetime. |
| `auth.min_password_length` | Minimum password length for accounts. |
| `auth.admin.username/password/display_name` | Config-managed admin account. |
| `issues.severities` | Allowed severity values, in display order. |
| `issues.statuses` | Allowed status values, in display order. |
| `mcp.enabled` | Turn the built-in MCP server on/off. |
| `mcp.path` | Mount path (default `/mcp`). |
| `mcp.api_token` | Shared bearer token for agents; attributed to `agent_username`. |
| `mcp.agent_username` | Account that owns the shared token (created automatically). |
| `ui.page_size` | Maximum issues loaded per project (default 200, max 2000). |

The severity/status lists drive both the chips and the API validation. Changing them
does not rewrite existing issues; old values still render until edited.

## Users and permissions

| Capability | Admin | User |
| --- | --- | --- |
| Sign in, view all projects and issues | ✓ | ✓ |
| Create/edit/delete issues in any project | ✓ | ✓ |
| Create/edit/delete projects | ✓ | |
| Create/edit/deactivate/delete users | ✓ | |
| Manage personal API tokens | ✓ | ✓ |
| Manage other users' API tokens | ✓ | |

The configured admin and the config-managed MCP `agent` account are protected: they
cannot be deleted or deactivated, and their roles are fixed. Admin passwords for the
configured account are re-synced from `config.yaml` on every start.

## Connecting agents with MCP

The MCP server runs inside the same FastAPI process at `http://HOST:PORT/mcp` using the
streamable HTTP transport. Two bearer token types are accepted:

1. **Shared agent token** — `mcp.api_token` from `config.yaml`. Actions are attributed to
   the `mcp.agent_username` account (default `agent`).
2. **Personal API token** — create one in the web UI under *Account menu → API tokens*.
   Actions are attributed to that user.

Example client configuration:

```json
{
  "mcpServers": {
    "devopstodo": {
      "type": "http",
      "url": "http://localhost:8000/mcp",
      "headers": {
        "Authorization": "Bearer dtd_your-token-here"
      }
    }
  }
}
```

Some clients call the transport `streamable-http` rather than `http`; both point at the
same endpoint. Personal tokens are shown once and stored as SHA-256 hashes.

### MCP tools

| Tool | Purpose |
| --- | --- |
| `list_projects` | List projects with keys and issue counts. |
| `metadata` | Return allowed severities/statuses and the project list. |
| `list_issues` | List issues, optionally filtered by status, severity or text. |
| `get_issue` | Fetch one issue by `INFRA-12` or numeric id. |
| `create_issue` | Create an issue (`project`, `finding`, optional `severity`, `status`, `repro`, `details`). |
| `update_issue` | Update any subset of fields. |
| `delete_issue` | Delete an issue. |
| `bulk_create_issues` | Create up to 100 issues in one call. |

All tools require `Authorization: Bearer <token>` (or `X-API-Key`).

## REST API

The browser UI uses these endpoints; they are also usable directly with a JWT or API
token as a bearer token.

| Endpoint | Method | Notes |
| --- | --- | --- |
| `/api/auth/login` | POST | `{username, password}` → JWT |
| `/api/auth/me` | GET | Current user |
| `/api/meta` | GET | App name, enums, MCP path |
| `/api/projects` | GET, POST | Create is admin-only |
| `/api/projects/{id}` | GET, PATCH, DELETE | PATCH/DELETE admin-only |
| `/api/projects/{id}/issues` | GET, POST | Filters: `status`, `severity`, `q`, `limit` |
| `/api/issues/{ref}` | GET, PATCH, DELETE | `ref` is `INFRA-12` or the numeric id |
| `/api/users` | GET, POST | Admin-only |
| `/api/users/{id}` | PATCH, DELETE | Admin-only |
| `/api/tokens` | GET, POST | Own tokens; admins may pass `user_id` |
| `/api/tokens/{id}` | DELETE | Owner or admin |

Issue responses include `ref`, `project_key`, `created_by_name` and `updated_by_name`.

## Development

```bash
pip install -r requirements-dev.txt
pytest -q
```

Two optional end-to-end smoke scripts start a throwaway server with a temporary config:

```bash
# REST + MCP transport (uses the SDK client, both token types)
python scripts/mcp_smoke.py

# Browser UI (Playwright)
pip install playwright
playwright install chromium
python scripts/ui_smoke.py
```

The UI smoke script drives project/issue/user/token CRUD in Chromium and fails on any JS
console error.

## Deployment notes

- Run a **single process** (the default `run.py` behavior). The MCP streamable HTTP
  session manager keeps sessions in memory per process; multiple workers would require
  sticky routing or stateless MCP sessions.
- Put the app behind an HTTPS reverse proxy and keep `config.yaml` unreadable by other
  users (`chmod 600`).
- Back up `devopstodo.db` (and its `-wal` file, or checkpoint first). SQLite WAL mode is
  enabled; all timestamps are stored in UTC and rendered in the browser's local time.
- Issue bodies are rendered with `textContent`; a strict CSP blocks inline scripts
  (`script-src 'self'`), alongside `nosniff`/`DENY` frame headers.
- JWT sessions live in `localStorage`; API tokens are hashed at rest.

## Layout

```
run.py                     # launcher: bootstrap config, start uvicorn
config.example.yaml        # documented configuration template
devopstodo/
  config.py                # config loading/validation
  db.py                    # schema, connections, timestamps
  security.py              # password hashing, JWTs, API tokens
  services.py              # shared business logic (REST + MCP)
  mcp_server.py            # MCP tools, token middleware
  routers/                 # auth, meta, projects, issues, users, tokens
  static/                  # index.html, styles.css, app.js
tests/test_api.py          # API, permissions, config and MCP tool tests
scripts/                   # optional end-to-end smoke checks
```
