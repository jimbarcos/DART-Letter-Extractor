from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import BrowserContext, Playwright, sync_playwright


@dataclass(frozen=True)
class BrowserSession:
    playwright: Playwright
    context: BrowserContext


def start_browser(*, headless: bool, download_dir: Path) -> BrowserSession:
    download_dir.mkdir(parents=True, exist_ok=True)

    pw = sync_playwright().start()

    # Persistent context helps keep SharePoint/Office logins.
    user_data_dir = download_dir.parent / "pw_profile"

    context = pw.chromium.launch_persistent_context(
        user_data_dir=str(user_data_dir),
        headless=headless,
        accept_downloads=True,
        downloads_path=str(download_dir),
        args=[
            "--disable-popup-blocking",
        ],
    )

    # Improves our ability to read copied cell text via navigator.clipboard.
    try:
        context.grant_permissions(["clipboard-read", "clipboard-write"])
    except Exception:
        pass

    # Office sites can be heavy; increase default timeouts.
    context.set_default_timeout(60_000)
    context.set_default_navigation_timeout(120_000)

    return BrowserSession(playwright=pw, context=context)


def stop_browser(session: BrowserSession) -> None:
    try:
        session.context.close()
    finally:
        session.playwright.stop()
