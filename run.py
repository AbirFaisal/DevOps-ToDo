#!/usr/bin/env python3
"""Start the DevOps ToDo server."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

from devopstodo.config import DEFAULT_CONFIG_PATH, ConfigError, ensure_config, load_settings
from devopstodo.main import create_app


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Run the DevOps ToDo server.")
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to config.yaml (created from config.example.yaml if missing).",
    )
    parser.add_argument("--host", default=None, help="Override app.host from config.")
    parser.add_argument("--port", type=int, default=None, help="Override app.port from config.")
    parser.add_argument("--log-level", default="info", help="Uvicorn log level.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    try:
        config_path = ensure_config(Path(args.config))
        settings = load_settings(config_path)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    host = args.host or settings.host
    port = settings.port if args.port is None else args.port
    app = create_app(settings)

    shown_host = "localhost" if host in ("0.0.0.0", "::") else host
    print(f"{settings.app_name} listening on http://{shown_host}:{port}")
    print(f"Admin user: {settings.admin_username} (password in {config_path})")
    if settings.mcp_enabled:
        print(f"MCP endpoint: http://{shown_host}:{port}{settings.mcp_path}")
    print("Press Ctrl+C to stop.")

    uvicorn.run(app, host=host, port=port, log_level=args.log_level)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
