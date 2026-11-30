"""Manual browser smoke test for the web UI (Playwright + Chromium)."""

import argparse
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

PORT = 8901
BASE = f"http://127.0.0.1:{PORT}"


def wait_for_server():
    for _ in range(150):
        try:
            if httpx.get(f"{BASE}/", timeout=0.5).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError("server did not start")


def main():
    parser = argparse.ArgumentParser(description="Run Playwright UI smoke check.")
    parser.add_argument(
        "--keep-shots",
        action="store_true",
        help="Keep the temporary directory containing screenshots after exit.",
    )
    args = parser.parse_args()

    shots = Path(tempfile.mkdtemp(prefix="dtd-ui-"))
    config_path = shots / "config.yaml"
    config_path.write_text(
        (ROOT / "config.example.yaml")
        .read_text()
        .replace('company_name: ""', 'company_name: "Acme Corp"', 1)
    )
    ensure_config(config_path)
    settings = load_settings(config_path)

    proc = subprocess.Popen(
        [sys.executable, "run.py", "--config", str(config_path), "--port", str(PORT), "--host", "127.0.0.1"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    errors = []
    failed = False
    try:
        wait_for_server()
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("console", lambda msg: errors.append(f"console {msg.type}: {msg.text}") if msg.type == "error" else None)
            page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))

            page.goto(BASE)
            page.wait_for_selector("#login-view:not([hidden])")
            page.wait_for_selector(
                "#login-app-name:has-text('DevOps ToDo - Acme Corp')"
            )
            assert "Acme Corp" in page.title()
            page.fill("#login-username", settings.admin_username)
            page.fill("#login-password", settings.admin_password)
            page.click("#login-submit")
            try:
                page.wait_for_selector("#topbar-wrap:not([hidden])", timeout=15000)
                assert page.inner_text("#app-name") == "DevOps ToDo - Acme Corp"
                assert "Acme Corp" in page.title()
            except Exception:
                print("LOGIN FAILED")
                print("login error:", page.locator("#login-error").inner_text())
                print("topbar hidden attr:", page.locator("#topbar-wrap").get_attribute("hidden"))
                print("toast:", page.locator("#toast").inner_text())
                print("errors:", errors)
                page.screenshot(path=str(shots / "login-failure.png"), full_page=True)
                failed = True
                raise
            page.wait_for_selector("text=No projects yet")

            # First project from the empty board.
            page.click("#issues-empty button:has-text('Create project')")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=name]", "Infrastructure")
            page.fill(".modal input[name=key]", "INFRA")
            page.fill(".modal textarea[name=description]", "Production servers and networking")
            page.click(".modal-foot button:has-text('Create project')")
            page.wait_for_selector("#board-title:has-text('Infrastructure')")
            assert page.inner_text("#board-subtitle").endswith("INFRA")

            # Create an issue.
            page.click("#new-issue-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=finding]", "Disk almost full on db-1")
            page.fill(".modal textarea[name=repro]", "df -h on db-1\nroot is at 94%")
            assert page.locator(
                ".modal label.field:has-text('Details') textarea[name=repro]"
            ).count() == 1
            assert page.locator(".modal input[name=repro]").count() == 0
            page.select_option(".modal select[name=severity]", "High")
            page.click(".modal-foot button:has-text('Create issue')")
            page.wait_for_selector("text=INFRA-1")
            row = page.locator("#issues-body tr").first
            assert "Disk almost full on db-1" in row.inner_text()
            assert "df -h on db-1" in row.inner_text()
            assert "root is at 94%" in row.inner_text()
            details_cell = row.locator("td.col-repro")
            assert details_cell.evaluate(
                "el => getComputedStyle(el.querySelector('.details-text')).whiteSpace"
            ) == "pre-wrap"
            assert "\n" in details_cell.inner_text()
            chips = row.locator(".ldoc-chip").evaluate_all(
                """els => els.map(el => {
                    const s = getComputedStyle(el);
                    return { width: s.borderTopWidth, color: s.color, border: s.borderTopColor };
                })"""
            )
            assert len(chips) == 2
            for chip in chips:
                assert chip["width"] == "1px", chip
                assert chip["border"] == chip["color"], chip

            # Inline edit the finding by clicking its text.
            row.locator(".finding-text").click()
            finding_editor = row.locator("input.cell-editor")
            assert finding_editor.input_value() == "Disk almost full on db-1"
            assert page.locator(".modal").count() == 0
            finding_editor.fill("Disk almost full on db-1 (94%)")
            finding_editor.press("Enter")
            page.wait_for_selector(
                "#issues-body tr:first-child .finding-text"
                ":has-text('Disk almost full on db-1 (94%)')"
            )
            assert page.locator(".modal").count() == 0

            # Escape cancels an inline edit without saving.
            row.locator(".finding-text").click()
            row.locator("input.cell-editor").fill("Discarded text")
            page.keyboard.press("Escape")
            assert row.locator("input.cell-editor").count() == 0
            assert "Discarded text" not in row.inner_text()

            # A blank finding is rejected and the editor stays open.
            row.locator(".finding-text").click()
            row.locator("input.cell-editor").fill("   ")
            row.locator("input.cell-editor").press("Enter")
            assert row.locator("input.cell-editor").count() == 1
            page.keyboard.press("Escape")

            # Inline edit the details; Enter adds a line, Ctrl+Enter saves.
            row.locator(".details-text").click()
            details_editor = row.locator("textarea.cell-editor")
            assert details_editor.input_value() == "df -h on db-1\nroot is at 94%"
            details_editor.fill("df -h on db-1\nroot is at 96%")
            details_editor.press("Control+Enter")
            page.wait_for_selector(
                "#issues-body tr:first-child .details-text:has-text('root is at 96%')"
            )
            assert "\n" in row.locator("td.col-repro").inner_text()

            # Clicking away also saves.
            row.locator(".details-text").click()
            row.locator("textarea.cell-editor").fill("df -h on db-1\nroot is at 97%")
            page.click("#board-title")
            page.wait_for_selector(
                "#issues-body tr:first-child .details-text:has-text('root is at 97%')"
            )

            # Inline severity chip change.
            row.locator(".ldoc-chip").first.click()
            page.wait_for_selector(".chip-pop")
            page.click(".chip-pop .chip-option:has-text('Critical')")
            page.wait_for_selector("#issues-body tr:first-child .ldoc-chip:has-text('Critical')")

            # The pencil still opens the full editor.
            page.click('#issues-body tr:first-child .row-actions button[aria-label="Edit INFRA-1"]')
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=finding]", "Disk almost full on db-1 (94%)")
            page.select_option(".modal select[name=status]", "In progress")
            page.click(".modal-foot button:has-text('Save changes')")
            page.wait_for_selector("#issues-body tr:first-child .ldoc-chip:has-text('In progress')")

            # Search and filter.
            page.fill("#search-input", "db-1")
            assert page.locator("#issues-body tr").count() == 1
            page.fill("#search-input", "no-such-issue")
            page.wait_for_selector("text=No issues match the current filters.")
            page.fill("#search-input", "")

            # Second issue and status chip.
            page.click("#new-issue-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=finding]", "TLS certificate expires in 7 days")
            page.fill(".modal textarea[name=repro]", "openssl s_client -connect api:443")
            page.select_option(".modal select[name=severity]", "High")
            page.select_option(".modal select[name=status]", "Open")
            page.click(".modal-foot button:has-text('Create issue')")
            page.wait_for_selector("text=INFRA-2")
            page.locator("#issues-body tr").nth(1).locator(".ldoc-chip").nth(1).click()
            page.wait_for_selector(".chip-pop")
            page.click(".chip-pop .chip-option:has-text('Fixed')")
            page.wait_for_selector("#issues-body tr:nth-child(2) .ldoc-chip:has-text('Fixed')")
            page.select_option("#status-filter", "Fixed")
            assert page.locator("#issues-body tr").count() == 1
            page.select_option("#status-filter", "")

            # Committing one cell by clicking another cell keeps both usable.
            row.locator(".finding-text").click()
            row.locator("input.cell-editor").fill("Disk almost full on db-1 (95%)")
            page.locator("#issues-body tr").nth(1).locator(".details-text").click()
            assert page.locator("#issues-body tr").nth(1).locator("textarea.cell-editor").count() == 1
            page.keyboard.press("Escape")
            page.wait_for_selector(
                "#issues-body tr:first-child .finding-text:has-text('(95%)')"
            )

            page.screenshot(path=str(shots / "board-desktop.png"), full_page=True)

            # Projects admin view and second project.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='projects']")
            page.wait_for_selector("#projects-view:not([hidden])")
            page.click("#new-project-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=name]", "Web App")
            page.fill(".modal input[name=key]", "WEB")
            page.click(".modal-foot button:has-text('Create project')")
            page.wait_for_selector("#projects-body:has-text('Web App')")
            assert page.locator("#tabs .tab").count() == 2

            # Users admin view.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='users']")
            page.wait_for_selector("#users-view:not([hidden])")
            page.click("#new-user-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=username]", "bob")
            page.fill(".modal input[name=display_name]", "Bob Operator")
            page.fill(".modal input[name=password]", "bob-password")
            page.click(".modal-foot button:has-text('Create user')")
            page.wait_for_selector("#users-body:has-text('bob')")
            assert page.locator("#users-body tr").count() == 3  # admin, agent, bob

            # API tokens.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='tokens']")
            page.wait_for_selector("#tokens-view:not([hidden])")
            page.click("#new-token-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input", "ci-agent")
            page.click(".modal-foot button:has-text('Create token')")
            page.wait_for_selector(".token-reveal")
            revealed = page.inner_text(".token-reveal")
            assert revealed.startswith("dtd_"), revealed
            page.click(".modal-foot button:has-text('Done')")
            page.wait_for_selector("#tokens-body:has-text('ci-agent')")
            page.locator("#tokens-body button:has-text('Revoke')").click()
            page.click(".modal-foot button:has-text('Revoke token')")
            page.wait_for_selector("#tokens-empty:not([hidden])")

            # Log out and sign in as the regular user.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='logout']")
            page.wait_for_selector("#login-view:not([hidden])")
            page.fill("#login-username", "bob")
            page.fill("#login-password", "bob-password")
            page.click("#login-submit")
            page.wait_for_selector("#topbar-wrap:not([hidden])")
            assert page.locator("#menu-users").is_hidden()
            assert page.locator("#menu-projects").is_hidden()
            assert page.locator("#menu-backup").is_hidden()
            page.wait_for_selector("#board-title:has-text('Infrastructure')")
            assert "2 issues" in page.inner_text("#board-subtitle")

            # Bob can add an issue.
            page.click("#new-issue-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=finding]", "Bob found the cache stampede")
            page.click(".modal-foot button:has-text('Create issue')")
            page.wait_for_selector("text=INFRA-3")

            # Empty details show a clickable placeholder.
            bob_row = page.locator("#issues-body tr").last
            assert bob_row.locator(".details-text").inner_text() == "—"
            bob_row.locator(".details-text").click()
            bob_row.locator("textarea.cell-editor").fill("cache stampede on login")
            bob_row.locator("textarea.cell-editor").press("Control+Enter")
            page.wait_for_selector(
                "#issues-body tr:last-child .details-text:has-text('cache stampede on login')"
            )

            # Admin backup download and restore.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='logout']")
            page.wait_for_selector("#login-view:not([hidden])")
            page.fill("#login-username", settings.admin_username)
            page.fill("#login-password", settings.admin_password)
            page.click("#login-submit")
            page.wait_for_selector("#topbar-wrap:not([hidden])")
            page.wait_for_selector("#board-title:has-text('Infrastructure')")

            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='backup']")
            page.wait_for_selector("#backup-view:not([hidden])")
            with page.expect_download() as download_info:
                page.click("#download-backup-btn")
            download = download_info.value
            backup_path = shots / "backup.json"
            download.save_as(str(backup_path))
            assert backup_path.exists() and backup_path.stat().st_size > 0

            # Change data after the snapshot.
            page.click("#tabs .tab:has-text('Infrastructure')")
            page.wait_for_selector("#board-title:has-text('Infrastructure')")
            page.click("#new-issue-btn")
            page.wait_for_selector(".modal")
            page.fill(".modal input[name=finding]", "Created after the backup")
            page.click(".modal-foot button:has-text('Create issue')")
            page.wait_for_selector("text=INFRA-4")

            # Restore the snapshot.
            page.click("#user-menu-btn")
            page.click("#user-menu button[data-action='backup']")
            page.wait_for_selector("#backup-view:not([hidden])")
            page.set_input_files("#restore-file", str(backup_path))
            page.wait_for_selector("#restore-preview:not([hidden])")
            assert "3 issues" in page.inner_text("#restore-preview")
            page.click("#restore-preview button:has-text('Restore from this file')")
            page.wait_for_selector(".modal")
            page.fill(".modal input[aria-label='Type RESTORE to confirm']", "RESTORE")
            page.click(".modal-foot button:has-text('Restore backup')")
            page.wait_for_selector("#login-view:not([hidden])")
            assert "Sign in again" in page.inner_text("#login-error")

            # Restored data replaced the post-backup issue.
            page.fill("#login-username", settings.admin_username)
            page.fill("#login-password", settings.admin_password)
            page.click("#login-submit")
            page.wait_for_selector("#topbar-wrap:not([hidden])")
            page.wait_for_selector("#board-title:has-text('Infrastructure')")
            assert page.locator("#issues-body tr").count() == 3
            assert "Created after the backup" not in page.inner_text("#issues-body")

            # Mobile layout screenshot.
            page.set_viewport_size({"width": 390, "height": 844})
            page.screenshot(path=str(shots / "board-mobile.png"), full_page=True)

            browser.close()
    except Exception:
        failed = True
        raise
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        if not args.keep_shots and not failed and not errors:
            shutil.rmtree(shots, ignore_errors=True)

    if errors:
        print("BROWSER ERRORS:")
        for error in errors:
            print(" -", error)
        print("Screenshots:", shots)
        raise SystemExit(1)

    print("UI smoke test passed")
    if args.keep_shots:
        print("Screenshots:", shots)


if __name__ == "__main__":
    main()
