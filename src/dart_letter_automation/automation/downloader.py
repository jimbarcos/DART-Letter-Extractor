from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import re
import io
import zipfile
from urllib.parse import urljoin

from playwright.sync_api import Page

from dart_letter_automation.automation.excel_online import goto_cell


_ILLEGAL_WIN_CHARS = re.compile(r"[<>:\"/\\|?*]")


def _sanitize_filename(name: str, *, max_len: int = 180) -> str:
    name = name.strip()
    name = _ILLEGAL_WIN_CHARS.sub("_", name)
    name = re.sub(r"\s+", " ", name).strip()
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    return name


def _maybe_add_download_param(url: str) -> str:
    if "download=1" in url.lower():
        return url
    return url + ("&" if "?" in url else "?") + "download=1"


def _looks_like_docx(payload: bytes) -> bool:
    if not payload.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            names = set(zf.namelist())
            return "word/document.xml" in names
    except Exception:
        return False


def _download_via_request(page: Page, url: str) -> bytes:
    resp = page.context.request.get(url, timeout=60_000)
    if not resp.ok:
        raise RuntimeError(f"HTTP {resp.status} downloading {url}")
    return resp.body()


def download_docx_from_url(
    page: Page,
    *,
    url: str,
    download_dir: Path,
    suggested_name: str,
    log: Callable[[str], None] | None = None,
) -> Path:
    download_dir.mkdir(parents=True, exist_ok=True)

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    base_name = _sanitize_filename(suggested_name) or "template"
    if not base_name.lower().endswith(".docx"):
        base_name += ".docx"
    out = download_dir / base_name

    _log(f"Downloading via request: {url}")
    payload = _download_via_request(page, url)
    if not _looks_like_docx(payload):
        url2 = _maybe_add_download_param(url)
        _log("Response didn't look like DOCX; retrying with download=1")
        payload = _download_via_request(page, url2)

    if not _looks_like_docx(payload):
        raise RuntimeError("Downloaded content is not a valid .docx (likely HTML or blocked download).")

    out.write_bytes(payload)
    return out


def download_from_link_in_cell(
    page: Page,
    *,
    cell_ref: str,
    download_dir: Path,
    suggested_name: str,
    log: Callable[[str], None] | None = None,
) -> Path:
    """Clicks a hyperlink in a cell and captures the download.

    This is designed to avoid OS-level "Save As" dialogs by using Playwright's
    download event.
    """
    download_dir.mkdir(parents=True, exist_ok=True)

    goto_cell(page, cell_ref)

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    def _open_hyperlink_from_selected_cell() -> None:
        # 1) Directly click the <a> element inside the selected cell (most reliable).
        link = page.locator('[role="gridcell"][aria-selected="true"] a').first
        if link.count() > 0:
            link.click()
            return

        # 2) Context menu -> Open link/hyperlink
        page.keyboard.press("Shift+F10")
        page.wait_for_timeout(300)

        menu = page.get_by_role(
            "menuitem",
            name=re.compile(r"open(\s+in\s+new\s+tab)?\s+(link|hyperlink)", re.I),
        )
        if menu.count() > 0:
            menu.first.click()
            return

        # 3) Keyboard fallback: Ctrl+Enter sometimes follows hyperlink
        page.keyboard.press("Control+Enter")

    # Prefer request-based download (avoids flaky UI download / infinite loading)
    href: str | None = None
    try:
        link = page.locator('[role="gridcell"][aria-selected="true"] a').first
        if link.count() > 0:
            raw = link.get_attribute("href")
            if raw:
                href = urljoin(page.url, raw)
    except Exception:
        href = None

    # Determine output file name.
    base_name = _sanitize_filename(suggested_name) or "template"
    if not base_name.lower().endswith(".docx"):
        base_name += ".docx"
    out = download_dir / base_name

    if href:
        _log(f"Downloading via request: {href}")
        try:
            payload = _download_via_request(page, href)
            if not _looks_like_docx(payload):
                href2 = _maybe_add_download_param(href)
                _log("Response didn't look like DOCX; retrying with download=1")
                payload = _download_via_request(page, href2)

            if not _looks_like_docx(payload):
                raise RuntimeError("Downloaded content is not a valid .docx (likely HTML or blocked download).")

            out.write_bytes(payload)
            return out
        except Exception as e:
            _log(f"Request download failed, falling back to UI download: {e}")

    # Attempt 1: direct download
    try:
        with page.expect_download(timeout=10_000) as dl_info:
            _open_hyperlink_from_selected_cell()
        download = dl_info.value
    except Exception:
        # Attempt 2: opens in a new tab/popup
        with page.expect_popup(timeout=10_000) as pop:
            _open_hyperlink_from_selected_cell()
        popup = pop.value

        # The popup may itself trigger a download.
        with popup.expect_download(timeout=20_000) as dl_info2:
            # Sometimes just waiting is enough.
            popup.wait_for_timeout(500)
        download = dl_info2.value

    # Use Playwright's suggested filename when available.
    download.save_as(str(out))

    # Validate file isn't HTML/corrupt
    try:
        if not _looks_like_docx(out.read_bytes()):
            # Delete to avoid leaving confusing GUID/HTML artifacts behind.
            try:
                out.unlink(missing_ok=True)
            except Exception:
                pass
            raise RuntimeError(
                "Downloaded file is not a valid .docx (likely HTML/blocked download). "
                f"Deleted corrupt file: {out}"
            )
    except Exception as e:
        _log(str(e))
        raise

    return out
