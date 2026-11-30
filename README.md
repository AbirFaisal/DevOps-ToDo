# DevOps ToDo

A small, self-hosted issue tracker for DevOps teams: project tabs across the top, an
issue table per project, admin-managed users, and a built-in MCP server so agents can
file and update issues directly.

![DevOps ToDo board](docs/screenshot.png)

## Features

- **Project tabs** — each project has its own issue table; admins manage projects.
- **Full issue CRUD** — create in a modal, edit Finding and Details inline by clicking the
  cell, delete with confirmation, and change severity/status inline with the same chip
  dropdowns as the reference design. The pencil opens the full editor.
- **Fields match `example.html`** — Severity, ID (`INFRA-12`), Finding, Details, and Status.
- **Multi-user auth** — username/password login, JWT bearer sessions, PBKDF2 password
  hashing, login throttling.
- **Roles** — admins manage users and projects; every signed-in user can CRUD issues in
  every project.
- **Built-in MCP server** — streamable HTTP at `/mcp`, with shared-token or per-user API
  token auth, so agents act with real attribution.
- **Single config file** — secrets, admin credentials, database path, severities/statuses
  and page size live in `config.yaml`.
- **SQLite** — WAL mode, no external services, easy backups.
- **Admin JSON backups** — download the whole database as JSON and restore it atomically
  from the account menu.
- **Scheduled S3 backups** — optional daily uploads to S3 (or an S3-compatible store);
  enabling it also restores the newest snapshot on every startup.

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
| `app.company_name` | Optional suffix shown as `app.name - company_name`. |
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
| `backup.s3.*` | Optional daily S3 backups and startup restore; see below. |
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
| Download or restore database backups | ✓ | |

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
| `create_issue` | Create an issue (`project`, `finding`, optional `severity`, `status`, `repro`). |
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
| `/api/meta/public` | GET | App and company name (no auth) |
| `/api/projects` | GET, POST | Create is admin-only |
| `/api/projects/{id}` | GET, PATCH, DELETE | PATCH/DELETE admin-only |
| `/api/projects/{id}/issues` | GET, POST | Filters: `status`, `severity`, `q`, `limit` |
| `/api/issues/{ref}` | GET, PATCH, DELETE | `ref` is `INFRA-12` or the numeric id |
| `/api/users` | GET, POST | Admin-only |
| `/api/users/{id}` | PATCH, DELETE | Admin-only |
| `/api/tokens` | GET, POST | Own tokens; admins may pass `user_id` |
| `/api/tokens/{id}` | DELETE | Owner or admin |
| `/api/admin/backup` | GET | Admin-only JSON download of all tables |
| `/api/admin/restore` | POST | Admin-only replace-all restore from a backup document |
| `/api/admin/backup/s3` | GET | Admin-only S3 backup status |
| `/api/admin/backup/s3/run` | POST | Admin-only upload a backup to S3 now |

Issue responses include `ref`, `project_key`, `created_by_name` and `updated_by_name`.

## Backup and restore

Admins can download and restore backups from *Account menu → Backup & restore*. The JSON
file is a complete snapshot: users (with password hashes), API tokens (with token
hashes), projects and issues. No plaintext passwords or token values are included, but
the hashes are sensitive — store backups like the database itself.

```json
{
  "format": "devopstodo.backup",
  "version": 1,
  "exported_at": "2026-11-29T11:30:00Z",
  "app": { "name": "DevOps ToDo" },
  "tables": {
    "users": [],
    "projects": [],
    "issues": [],
    "api_tokens": []
  }
}
```

Rows keep their original numeric IDs and timestamps, so project keys, issue references,
authorship and token attribution survive a round trip. `next_seq` is bumped if needed so
new issues never reuse a restored reference.

Restore is **replace-all**: the entire users, API tokens, projects and issues tables are
replaced inside one transaction. The whole document is validated first — format,
version, required arrays, unique IDs/usernames/project keys, valid hashes, foreign-key
references and field limits. If anything is invalid, or any insert fails, the
transaction rolls back and the current data is untouched. After a successful restore the
configured admin and MCP agent accounts are re-applied from `config.yaml`, the JWT
signing secret and shared MCP token stay unchanged, and everyone is signed out.

`POST /api/admin/restore` accepts the JSON document as the request body and is limited
to 50 MB:

```bash
curl -X POST http://localhost:8000/api/admin/restore \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @devopstodo-backup-20261129T113000Z.json
```

There is no automatic pre-restore snapshot, so download a backup before restoring one.
Credentials and API tokens created after the backup stop working, while the ones in the
backup become valid again.

## Scheduled S3 backups

Set `backup.s3.enabled: true` and fill in `bucket` to restore the newest backup at
startup, then upload a fresh JSON backup at startup and once per day. Uploaded files use
the same format as a manual download, so they can also be restored through the UI.

| Key | Purpose |
| --- | --- |
| `backup.s3.enabled` | Turn S3 backups on; also enables startup restore. |
| `backup.s3.bucket`, `region` | Destination bucket and region. |
| `backup.s3.prefix` | Key prefix; normalized to end with `/`. |
| `backup.s3.endpoint_url`, `path_style` | S3-compatible services such as MinIO, R2 or B2. |
| `backup.s3.access_key_id` / `secret_access_key` / `session_token` | Optional explicit credentials; otherwise the standard AWS chain (environment, shared profile, IAM role) is used. |
| `backup.s3.server_side_encryption`, `kms_key_id` | `AES256` or `aws:kms`. |
| `backup.s3.daily_at`, `timezone` | Daily upload time and IANA timezone. |

Objects are named `devopstodo-YYYYMMDDTHHMMSSZ.json` under the prefix, so keys sort by
time. The first upload runs during startup before requests are served, then the scheduler
continues inside the server process; a failed upload is logged and the next daily run
proceeds normally. Run a single process, or use the CLI from cron/systemd instead:

```bash
python -m devopstodo.s3_backup --once
```

### Startup restore

Enabling S3 also enables startup restore: the app lists the prefix, picks the newest
timestamped object, downloads it (50 MB cap), validates it with the same rules as a manual
restore, and replaces the tables before any request is served. Every restart therefore
rolls the database back to the newest snapshot: changes made since that upload are lost.
S3 is effectively the source of truth. Disable `backup.s3.enabled` if you only want local
data and no automatic restore.

A failed download, an invalid document or an empty prefix is logged and the app continues
with the local database, then uploads a fresh startup snapshot as usual. Only the newest
object is used; there is no fallback to older snapshots. Recover manually by downloading
another backup from S3 and uploading it under *Backup & restore*.

### IAM

A minimum policy for `s3://BUCKET/PREFIX/`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::BUCKET",
      "Condition": { "StringLike": { "s3:prefix": ["PREFIX*"] } }
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject"],
      "Resource": "arn:aws:s3:::BUCKET/PREFIX*"
    }
  ]
}
```

Add `kms:Decrypt` and `kms:GenerateDataKey` on the key when using SSE-KMS. No
`s3:DeleteObject` is needed: add a bucket lifecycle rule to expire old backups (for
example, keep 30 days).

The *Backup & restore* page shows the bucket, schedule, next run, startup-restore setting
and the last upload/restore result, with a **Back up now** button. Status is per process
and resets on restart.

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

# Real S3 upload and startup restore (uses the standard AWS credential chain)
python scripts/s3_smoke.py --bucket my-devopstodo-backups --prefix smoke/run-1/
```

The UI smoke script drives project/issue/user/token CRUD, a backup download and a full
restore in Chromium, and fails on any JS console error. The S3 smoke script uses a unique
prefix, verifies the uploaded document, restores it into a fresh database and checks the
failure paths; it never prints credentials.

## Deployment notes

- Run a **single process** (the default `run.py` behavior). The MCP streamable HTTP
  session manager keeps sessions in memory per process; multiple workers would require
  sticky routing or stateless MCP sessions.
- Put the app behind an HTTPS reverse proxy and keep `config.yaml` unreadable by other
  users (`chmod 600`).
- Back up `devopstodo.db` (and its `-wal` file, or checkpoint first). SQLite WAL mode is
  enabled; all timestamps are stored in UTC and rendered in the browser's local time.
  Admins can also download a JSON snapshot from the UI to keep an off-host copy, and an
  S3 bucket can hold automatic daily snapshots.
- S3 backups include password and token hashes. Encrypt the bucket (SSE-S3 or SSE-KMS),
  restrict access with the policy above, and expire old objects with a lifecycle rule.
- When S3 backups are enabled, do not run multiple instances against the same prefix:
  each one restores and then overwrites the others with its own snapshot.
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
  backup.py                # JSON export, validation and transactional restore
  s3_backup.py             # daily S3 uploads, startup restore, CLI
  mcp_server.py            # MCP tools, token middleware
  routers/                 # auth, meta, projects, issues, users, tokens, backup
  static/                  # index.html, styles.css, app.js
tests/test_api.py          # API, permissions, config and MCP tool tests
tests/test_backup.py       # backup format, restore round trip and validation tests
tests/test_s3_backup.py    # S3 schedule, upload, startup restore and status tests
scripts/                   # optional end-to-end smoke checks
```

## License

DevOps ToDo is Copyright (C) 2026 Abir Faisal and is free software: you can redistribute
it and/or modify it under the terms of the GNU General Public License as published by the
Free Software Foundation, either version 3 of the License, or (at your option) any later
version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the GNU General Public License for more details.

The full license text is in [LICENSE.md](LICENSE.md).
SPDX-License-Identifier: `GPL-3.0-or-later`.
