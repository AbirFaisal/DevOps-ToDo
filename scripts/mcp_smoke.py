"""Manual end-to-end check: start the server, use REST + MCP clients."""

import asyncio
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from devopstodo.config import ensure_config, load_settings  # noqa: E402

PORT = 8899
BASE = f"http://127.0.0.1:{PORT}"


async def mcp_check(token: str):
    from mcp import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    async with create_mcp_http_client(headers={"Authorization": f"Bearer {token}"}) as http_client:
        async with streamable_http_client(f"{BASE}/mcp", http_client=http_client) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                print("MCP tools:", [tool.name for tool in tools.tools])
                result = await session.call_tool(
                    "create_issue",
                    {
                        "project": "OPS",
                        "finding": "MCP created this issue",
                        "severity": "High",
                        "status": "Open",
                        "repro": "call create_issue",
                        "details": "via streamable HTTP",
                    },
                )
                print("MCP create result:", result.content[0].text[:400])
                listing = await session.call_tool("list_issues", {"project": "OPS"})
                print("MCP list result:", listing.content[0].text[:400])


def main():
    work = Path(tempfile.mkdtemp(prefix="dtd-smoke-"))
    cfg = work / "config.yaml"
    cfg.write_text((ROOT / "config.example.yaml").read_text())
    ensure_config(cfg)
    settings = load_settings(cfg)

    proc = subprocess.Popen(
        [sys.executable, "run.py", "--config", str(cfg), "--port", str(PORT), "--host", "127.0.0.1"],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{BASE}/", timeout=0.5).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        else:
            raise RuntimeError("server did not start: " + (proc.stdout.read() if proc.stdout else ""))

        with httpx.Client(base_url=BASE, timeout=10) as client:
            login = client.post(
                "/api/auth/login",
                json={"username": settings.admin_username, "password": settings.admin_password},
            )
            login.raise_for_status()
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            project = client.post("/api/projects", headers=headers, json={"name": "Ops", "key": "OPS"})
            print("REST project:", project.status_code, project.json())
            issue = client.post(
                f"/api/projects/{project.json()['id']}/issues",
                headers=headers,
                json={"finding": "REST created this issue", "severity": "Medium", "status": "Open"},
            )
            print("REST issue:", issue.status_code, issue.json()["ref"])
            token = client.post("/api/tokens", headers=headers, json={"name": "smoke"}).json()["token"]

        asyncio.run(mcp_check(settings.mcp_api_token))
        asyncio.run(mcp_check(token))

        with httpx.Client(base_url=BASE, timeout=10) as client:
            headers = {"Authorization": "Bearer " + login.json()["access_token"]}
            issues = client.get(f"/api/projects/1/issues", headers=headers).json()
            print("Final issues:", [(item["ref"], item["finding"], item["created_by_name"]) for item in issues])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        output = proc.stdout.read() if proc.stdout else ""
        print("--- server log tail ---")
        print("\n".join(output.splitlines()[-15:]))
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
