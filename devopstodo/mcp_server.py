"""Built-in MCP server exposing issue CRUD to agents over streamable HTTP."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from . import services
from .errors import AppError


def build_mcp(settings) -> MCPServer:
    server = MCPServer(
        name="devopstodo",
        title=f"{settings.app_name} MCP",
        instructions=(
            "Manage DevOps ToDo issues. Every tool requires a bearer token: use the "
            "shared MCP token from config.yaml or a personal API token created in the "
            "web UI (Account menu -> API tokens). Issue IDs look like 'INFRA-12' and "
            "are unique within a project."
        ),
        version="0.1.0",
    )

    def authenticate(ctx: Context) -> Dict[str, Any]:
        token = _header_value(ctx.headers, "authorization")
        if token:
            scheme, _, value = token.partition(" ")
            if scheme.lower() == "bearer":
                token = value.strip()
            else:
                token = None
        if not token:
            token = _header_value(ctx.headers, "x-api-key")
        user = services.resolve_request_token(settings, token)
        if user is None:
            raise ToolError(
                "Unauthorized: send 'Authorization: Bearer <MCP token or API token>'"
            )
        return user

    def fail(exc: Exception) -> ToolError:
        if isinstance(exc, AppError):
            return ToolError(exc.message)
        return ToolError(str(exc))

    @server.tool()
    def list_projects(ctx: Context) -> List[Dict[str, Any]]:
        """List all projects with their keys, names and issue counts."""
        authenticate(ctx)
        return services.list_projects(settings)

    @server.tool()
    def metadata(ctx: Context) -> Dict[str, Any]:
        """Return the allowed severity and status values plus the project list."""
        authenticate(ctx)
        return {
            "severities": settings.severities,
            "statuses": settings.statuses,
            "projects": [
                {"key": p["key"], "name": p["name"], "issue_count": p["issue_count"]}
                for p in services.list_projects(settings)
            ],
        }

    @server.tool()
    def list_issues(
        ctx: Context,
        project: str,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        query: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """List issues in a project (project key like 'INFRA' or numeric id).

        Optionally filter by status, severity or a text query.
        """
        authenticate(ctx)
        try:
            return services.list_issues(
                settings,
                project,
                status=status,
                severity=severity,
                query=query,
                limit=limit,
            )
        except Exception as exc:
            raise fail(exc) from exc

    @server.tool()
    def get_issue(ctx: Context, issue_id: str) -> Dict[str, Any]:
        """Fetch one issue by its ID ('INFRA-12') or numeric database id."""
        authenticate(ctx)
        try:
            return services.get_issue(settings, issue_id)
        except Exception as exc:
            raise fail(exc) from exc

    @server.tool()
    def create_issue(
        ctx: Context,
        project: str,
        finding: str,
        severity: Optional[str] = None,
        status: Optional[str] = None,
        repro: str = "",
        details: str = "",
    ) -> Dict[str, Any]:
        """Create an issue in a project and return it.

        severity defaults to the configured first severity; status to the first status.
        """
        user = authenticate(ctx)
        try:
            return services.create_issue(
                settings,
                user["id"],
                project,
                finding=finding,
                severity=severity,
                status=status,
                repro=repro,
                details=details,
            )
        except Exception as exc:
            raise fail(exc) from exc

    @server.tool()
    def update_issue(
        ctx: Context,
        issue_id: str,
        finding: Optional[str] = None,
        repro: Optional[str] = None,
        details: Optional[str] = None,
        severity: Optional[str] = None,
        status: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update fields on an existing issue; omitted fields are left unchanged."""
        user = authenticate(ctx)
        try:
            return services.update_issue(
                settings,
                user["id"],
                issue_id,
                finding=finding,
                repro=repro,
                details=details,
                severity=severity,
                status=status,
            )
        except Exception as exc:
            raise fail(exc) from exc

    @server.tool()
    def delete_issue(ctx: Context, issue_id: str) -> Dict[str, Any]:
        """Delete an issue by ID. Returns the deleted issue reference."""
        authenticate(ctx)
        try:
            issue = services.get_issue(settings, issue_id)
            services.delete_issue(settings, issue_id)
            return {"deleted": True, "ref": issue["ref"]}
        except Exception as exc:
            raise fail(exc) from exc

    @server.tool()
    def bulk_create_issues(
        ctx: Context, project: str, issues: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Create several issues at once (max 100). Each item accepts the same
        fields as create_issue: finding, severity, status, repro, details."""
        user = authenticate(ctx)
        if not isinstance(issues, list) or not issues:
            raise ToolError("issues must be a non-empty list")
        if len(issues) > 100:
            raise ToolError("At most 100 issues can be created at once")
        created = []
        for index, item in enumerate(issues):
            if not isinstance(item, dict):
                raise ToolError(f"issues[{index}] must be an object")
            try:
                created.append(
                    services.create_issue(
                        settings,
                        user["id"],
                        project,
                        finding=item.get("finding", ""),
                        severity=item.get("severity"),
                        status=item.get("status"),
                        repro=item.get("repro", ""),
                        details=item.get("details", ""),
                    )
                )
            except Exception as exc:
                raise fail(exc) from exc
        return created

    return server


def _header_value(headers: Optional[Mapping[str, str]], name: str) -> Optional[str]:
    if not headers:
        return None
    value = headers.get(name)
    if value is not None:
        return value
    lowered = name.lower()
    for key, candidate in headers.items():
        if key.lower() == lowered:
            return candidate
    return None


class MCPTokenMiddleware:
    """Reject unauthenticated MCP requests before they reach the MCP app."""

    def __init__(self, app, settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # This middleware wraps the app mounted at "/" so the MCP endpoint can
        # live at its exact configured path. Leave every other path to the
        # mounted app so unknown URLs return a normal 404 instead of a 401.
        mcp_path = self.settings.mcp_path.rstrip("/") or "/"
        path = scope.get("path", "")
        if path != mcp_path and not path.startswith(mcp_path + "/"):
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        token = None
        authorization = headers.get("authorization")
        if authorization:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() == "bearer":
                token = value.strip()
        if not token:
            token = headers.get("x-api-key")

        if services.resolve_request_token(self.settings, token) is None:
            response = JSONResponse(
                {"detail": "Unauthorized: a valid MCP or API token is required"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
