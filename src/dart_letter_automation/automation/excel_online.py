from __future__ import annotations

import time
from dataclasses import dataclass
import re
from urllib.parse import urljoin

from playwright.sync_api import Page


@dataclass(frozen=True)
class ExcelGrid:
    page: Page


_CELL_REF_RE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$", re.I)


def _get_name_box_value(page: Page) -> str | None:
    # The Name box can appear inside iframes; try all frames.
    selectors = [
        'input[aria-label*="Name box" i]',
        'input[aria-label*="Name Box" i]',
    ]
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel).first
                if loc.count() > 0:
                    val = loc.input_value(timeout=500).strip()
                    if val:
                        return val
            except Exception:
                continue
    return None


def _get_name_box_locator(page: Page):
    # Return a locator for the Name box, searching across frames.
    selectors = [
        'input[aria-label*="Name box" i]',
        'input[aria-label*="Name Box" i]',
    ]
    for frame in page.frames:
        for sel in selectors:
            try:
                loc = frame.locator(sel).first
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
    return None


def get_selected_row(page: Page) -> int | None:
    """Best-effort: return the currently selected row number in Excel Online."""
    val = _get_name_box_value(page)
    if not val:
        return None

    # Sometimes Excel shows a row selection as "38:38" or just "38".
    m = re.match(r"^(\d+):(\d+)$", val)
    if m and m.group(1) == m.group(2):
        return int(m.group(1))
    if re.fullmatch(r"\d+", val):
        return int(val)

    m = _CELL_REF_RE.match(val)
    if m:
        return int(m.group(2))

    return None


def get_selected_cell_ref(page: Page) -> tuple[str, int] | None:
    """Return the active cell reference (col, row) from the Name box.

    If the user selected an entire row, Excel may show "39" or "39:39"; in that
    case we treat it as column A on that row.
    """
    val = _get_name_box_value(page)
    if not val:
        return None

    m = re.match(r"^(\d+):(\d+)$", val)
    if m and m.group(1) == m.group(2):
        return "A", int(m.group(1))
    if re.fullmatch(r"\d+", val):
        return "A", int(val)

    m = _CELL_REF_RE.match(val)
    if not m:
        return None
    return m.group(1).upper(), int(m.group(2))


def _col_to_index(col: str) -> int:
    # A->1, B->2, ... Z->26, AA->27
    col = col.upper()
    acc = 0
    for ch in col:
        acc = acc * 26 + (ord(ch) - ord("A") + 1)
    return acc


def _index_to_col(idx: int) -> str:
    out = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        out = chr(ord("A") + rem) + out
    return out


def move_selection_to_column(
    page: Page,
    *,
    expected_row: int,
    target_col: str,
    log: callable | None = None,
) -> bool:
    """Move the active selection horizontally to target_col within expected_row.

    Returns True if we believe we're on the right cell; False otherwise.
    """

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    try:
        page.keyboard.press("Escape")
    except Exception:
        pass

    # Ensure the grid has focus so arrow keys move the active cell.
    try:
        for frame in page.frames:
            cell = frame.locator('[role="gridcell"][aria-selected="true"]').first
            if cell.count() > 0:
                cell.click(timeout=500)
                break
    except Exception:
        pass

    ref = get_selected_cell_ref(page)
    if ref is None:
        _log("Could not read active cell from Name box.")
        return False

    cur_col, cur_row = ref
    if cur_row != expected_row:
        _log(f"Active row={cur_row} doesn't match expected row={expected_row}.")
        return False

    # If the user clicked the row header, treat as column A and move right.
    target_col = target_col.upper()
    delta = _col_to_index(target_col) - _col_to_index(cur_col)

    key = "ArrowRight" if delta > 0 else "ArrowLeft"
    steps = abs(delta)
    if steps == 0:
        return True

    _log(f"Moving selection from {cur_col}{cur_row} -> {target_col}{cur_row} ({steps} step(s)).")
    for _ in range(steps):
        page.keyboard.press(key)
        page.wait_for_timeout(80)

    ref2 = get_selected_cell_ref(page)
    if ref2 is None:
        return False
    col2, row2 = ref2
    return row2 == expected_row and col2.upper() == target_col


def read_selected_cell_display_text(page: Page, *, log: callable | None = None) -> str:
    """Read display text from the *currently selected* cell, with retries."""

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    bad_clipboard = "Retrieving data. Wait a few seconds and try to cut or copy again."
    for attempt in range(1, 6):
        # Try DOM text first (fast and avoids clipboard). Excel often lives in iframes.
        try:
            for frame in page.frames:
                selected = frame.locator('[role="gridcell"][aria-selected="true"]').first
                if selected.count() > 0:
                    txt = selected.inner_text(timeout=1000).strip()
                    if txt and txt != bad_clipboard:
                        return txt

                    # Hyperlink cells often render the text inside an <a>.
                    link = selected.locator("a").first
                    if link.count() > 0:
                        txt2 = link.inner_text(timeout=500).strip()
                        if txt2 and txt2 != bad_clipboard:
                            return txt2
        except Exception:
            pass

        # Clipboard fallback (sometimes necessary for hyperlinks).
        try:
            page.keyboard.press("Control+C")
            page.wait_for_timeout(150)
            txt = page.evaluate("() => navigator.clipboard.readText()")
            if isinstance(txt, str):
                txt = txt.strip()
                if txt and txt != bad_clipboard:
                    return txt
        except Exception:
            pass

        _log(f"Selected cell text not ready (attempt {attempt}/5); retrying...")
        page.wait_for_timeout(400)

    return ""


def get_href_from_selected_cell_dom(page: Page) -> tuple[str | None, str | None]:
    """Best-effort: return (display_text, href) from a selected cell's <a> tag."""
    for frame in page.frames:
        try:
            link = frame.locator('[role="gridcell"][aria-selected="true"] a').first
            if link.count() == 0:
                continue
            href = link.get_attribute("href")
            display = link.inner_text(timeout=500).strip() or None
            if href:
                return display, urljoin(page.url, href)
        except Exception:
            continue
    return None, None


def get_hyperlink_from_current_selection(page: Page, *, log: callable | None = None) -> tuple[str, str | None]:
    """Return (display_text, hyperlink_url) for the currently selected cell."""
    # Fast path: selected cell contains an <a href>.
    dom_display, dom_href = get_href_from_selected_cell_dom(page)
    if dom_href:
        return (dom_display or ""), dom_href

    display = read_selected_cell_display_text(page, log=log)

    # Try to open the hyperlink editor (Insert Link) UI.
    try:
        page.keyboard.press("Control+K")
        page.wait_for_timeout(400)
    except Exception:
        return display, None

    address_selectors = [
        'input[type="url"]',
        'input[aria-label*="Address" i]',
        'input[placeholder*="Address" i]',
        'input[aria-label*="Link" i]',
        'input[placeholder*="Link" i]',
    ]

    href: str | None = None
    try:
        for frame in page.frames:
            for sel in address_selectors:
                try:
                    loc = frame.locator(sel).first
                    if loc.count() > 0:
                        val = loc.input_value(timeout=500).strip()
                        if val.startswith("http://") or val.startswith("https://"):
                            href = val
                            raise StopIteration
                except Exception:
                    continue
    except StopIteration:
        pass
    finally:
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(100)
            page.keyboard.press("Escape")
        except Exception:
            pass

    return display, href


def get_row_column_e_hyperlink_from_user_selection(
    page: Page,
    *,
    row: int,
    log: callable | None = None,
) -> tuple[str, str | None]:
    """Return the hyperlink in Column E for the given row.

    We intentionally navigate via the Name box (non-destructive) instead of relying on
    arrow-key movement/clicks, which can be flaky when focus shifts.
    """
    return get_cell_hyperlink(page, f"E{row}")


def wait_for_user_row_selection(
    page: Page,
    *,
    timeout_ms: int = 120_000,
    log: callable | None = None,
    stop_check: callable | None = None,
) -> int:
    """Wait until the user changes selection and return its row number.

    We trigger on Name box value change (cell ref change), so clicking a different
    cell in the same row still works.
    """

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    start = time.time()
    initial_token = _get_name_box_value(page)
    initial_row = get_selected_row(page)
    if initial_row is None:
        _log("Click any cell in the target row (then I'll read Column E).")
    else:
        _log(f"Click any cell in the target row (current selection row={initial_row}).")

    next_debug = 0.0
    while (time.time() - start) * 1000 < timeout_ms:
        if stop_check is not None and stop_check():
            raise RuntimeError("Stopped")

        token = _get_name_box_value(page)
        if token and token != initial_token:
            row = get_selected_row(page)
            if row is not None:
                _log(f"Selected row detected: {row}")
                return row

        now = time.time()
        if now >= next_debug:
            next_debug = now + 5.0
            _log("Waiting for you to click the target row...")

        page.wait_for_timeout(250)

    raise TimeoutError("Timed out waiting for you to click a row in Excel.")


def goto_cell(page: Page, cell_ref: str) -> None:
    # Prevent accidental typing into the active cell (which can overwrite content)
    # by preferring the Name box control when present.
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass

    name_box = _get_name_box_locator(page)
    if name_box is None:
        raise RuntimeError("Could not find Excel Name box; cannot navigate without opening the Go To dialog.")

    name_box.click(timeout=2000)
    page.keyboard.press("Control+A")
    page.keyboard.type(cell_ref)
    page.keyboard.press("Enter")
    page.wait_for_timeout(250)


def select_sheet(page: Page, sheet_name: str, *, log: callable | None = None) -> None:
    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    # Excel often renders tabs inside iframes; search across frames.
    pattern = re.compile(re.escape(sheet_name), re.I)

    def _find_tab():
        for frame in page.frames:
            try:
                tab = frame.get_by_role("tab", name=pattern)
                if tab.count() > 0:
                    return tab
                tab = frame.get_by_role("button", name=pattern)
                if tab.count() > 0:
                    return tab
                tab = frame.locator(f"[role='tab']:has-text('{sheet_name}')")
                if tab.count() > 0:
                    return tab
            except Exception:
                continue
        return None

    tab = _find_tab()

    if tab is None or tab.count() == 0:
        _log(f"WARNING: Could not find sheet tab '{sheet_name}'.")
        return

    try:
        tab.first.click(timeout=10_000)
        page.wait_for_timeout(500)
        _log(f"Selected sheet: {sheet_name}")
    except Exception as e:
        _log(f"WARNING: Failed selecting sheet '{sheet_name}': {e}")


def wait_until_excel_ready(
    page: Page,
    *,
    timeout_ms: int = 15 * 60 * 1000,
    log: callable | None = None,
) -> None:
    """Wait until Excel Online workbook UI is usable.

    This intentionally tolerates long waits so you can manually login in the
    Playwright Chromium window (since your auth is not on Brave).
    """
    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    _log("Waiting for Excel Online to load (login if prompted)...")

    # Excel Online DOM varies by tenant/build and can render inside iframes.
    # We'll poll for several common UI markers across all frames.
    candidates: list[tuple[str, str]] = [
        ('[aria-label="Formula bar"]', "Formula bar"),
        ('input[aria-label*="Formula" i]', "Formula input"),
        ('input[aria-label*="Name box" i]', "Name box"),
        ('input[aria-label*="Name Box" i]', "Name box"),
        ('[role="grid"]', "Grid"),
        ('[aria-label^="Cell "]', "Cell"),
    ]

    deadline = time.time() + (timeout_ms / 1000)
    next_debug = 0.0

    while time.time() < deadline:
        for selector, label in candidates:
            try:
                for frame in page.frames:
                    # query_selector is fast and avoids long waits
                    if frame.query_selector(selector) is not None:
                        _log(f"Excel UI detected ({label}).")
                        return
            except Exception:
                # ignore transient frame errors while SPA is loading
                continue

        now = time.time()
        if now >= next_debug:
            next_debug = now + 5.0
            try:
                _log(f"Still waiting... url={page.url}")
            except Exception:
                _log("Still waiting...")

        page.wait_for_timeout(500)

    raise TimeoutError("Timed out waiting for Excel Online UI to become ready.")


def open_excel(
    page: Page,
    excel_url: str,
    *,
    sheet_name: str | None = None,
    log: callable | None = None,
) -> ExcelGrid:
    try:
        page.goto(excel_url, wait_until="domcontentloaded")
    except Exception as e:
        # Office/SharePoint links sometimes trigger a download-style navigation or redirect chain
        # that Playwright reports as ERR_ABORTED even though the page proceeds.
        if "ERR_ABORTED" in str(e) or "net::ERR_ABORTED" in str(e):
            if log is not None:
                log(f"WARNING: navigation reported aborted; continuing to wait for Excel UI. Details: {e}")
        else:
            raise
    wait_until_excel_ready(page, log=log)
    if sheet_name:
        select_sheet(page, sheet_name, log=log)
    return ExcelGrid(page=page)


def _goto_cell_via_ctrl_g(page: Page, cell_ref: str) -> None:
    # Excel Online generally supports Ctrl+G (Go To)
    page.keyboard.press("Control+G")
    page.wait_for_timeout(500)
    page.keyboard.type(cell_ref)
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)


def set_cell_value(page: Page, cell_ref: str, value: str) -> None:
    goto_cell(page, cell_ref)

    # Edit cell: typing will overwrite selection in many cases.
    page.keyboard.press("F2")
    page.keyboard.press("Control+A")
    # Preserve in-cell line breaks without moving to another row.
    # Excel uses Alt+Enter for a line break inside the same cell.
    parts = (value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(parts) <= 1:
        page.keyboard.type(value)
    else:
        page.keyboard.insert_text(parts[0])
        for part in parts[1:]:
            page.keyboard.press("Alt+Enter")
            page.keyboard.insert_text(part)
    page.keyboard.press("Enter")
    page.wait_for_timeout(150)


def read_cell_value(page: Page, cell_ref: str) -> str:
    # Minimal approach: go to cell, copy, then read from clipboard is not available.
    # Instead, we use the formula bar if present.
    goto_cell(page, cell_ref)

    bad_clipboard = "Retrieving data. Wait a few seconds and try to cut or copy again."
    for _ in range(6):
        # Preferred: read from the selected gridcell's rendered text (across iframes).
        try:
            for frame in page.frames:
                selected = frame.locator('[role="gridcell"][aria-selected="true"]').first
                if selected.count() > 0:
                    txt = selected.inner_text(timeout=1000).strip()
                    if txt and txt != bad_clipboard:
                        return txt

                    link = selected.locator("a").first
                    if link.count() > 0:
                        txt2 = link.inner_text(timeout=500).strip()
                        if txt2 and txt2 != bad_clipboard:
                            return txt2
        except Exception:
            pass

        # Clipboard fallback (sometimes needed for hyperlink display text).
        try:
            page.keyboard.press("Control+C")
            page.wait_for_timeout(150)
            txt = page.evaluate("() => navigator.clipboard.readText()")
            if isinstance(txt, str):
                txt = txt.strip()
                if txt and txt != bad_clipboard:
                    return txt
        except Exception:
            pass

        page.wait_for_timeout(300)

    # Formula bar commonly has aria-label "Formula bar".
    formula = page.locator('[aria-label="Formula bar"]')
    if formula.count() > 0:
        try:
            return formula.input_value(timeout=2000).strip()
        except Exception:
            pass

    # Fallback: attempt to read active cell text via selection container.
    # This may fail depending on Excel Online DOM; we keep it best-effort.
    active = page.locator('[aria-label^="Cell "]')
    if active.count() > 0:
        try:
            return active.first.inner_text(timeout=2000).strip()
        except Exception:
            return ""

    return ""


def get_cell_hyperlink(page: Page, cell_ref: str) -> tuple[str, str | None]:
    """Return (display_text, hyperlink_url) for a cell.

    This avoids clicking the hyperlink (which can navigate the page/popup and
    sometimes closes the page), by opening the hyperlink editor UI.
    """
    display = read_cell_value(page, cell_ref)
    # Sometimes Excel returns the cell reference (e.g., "E38") instead of the
    # hyperlink display text. Treat that as empty and try a better read.
    if display and _CELL_REF_RE.match(display.strip()):
        alt_display = read_selected_cell_display_text(page)
        if alt_display and not _CELL_REF_RE.match(alt_display.strip()):
            display = alt_display
        else:
            display = ""

    goto_cell(page, cell_ref)

    # Fast path: selected cell contains an <a href>.
    dom_display, dom_href = get_href_from_selected_cell_dom(page)
    if dom_href:
        return (dom_display or display or ""), dom_href

    # Try to open the hyperlink editor (Insert Link) UI.
    try:
        page.keyboard.press("Control+K")
        page.wait_for_timeout(400)
    except Exception:
        return display, None

    # Look for an address/url input across frames.
    address_selectors = [
        'input[type="url"]',
        'input[aria-label*="Address" i]',
        'input[placeholder*="Address" i]',
        'input[aria-label*="Link" i]',
        'input[placeholder*="Link" i]',
    ]

    href: str | None = None
    try:
        for frame in page.frames:
            for sel in address_selectors:
                try:
                    loc = frame.locator(sel).first
                    if loc.count() > 0:
                        val = loc.input_value(timeout=500).strip()
                        if val.startswith("http://") or val.startswith("https://"):
                            href = val
                            raise StopIteration
                except Exception:
                    continue
    except StopIteration:
        pass
    finally:
        # Close any open link dialog/pane.
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(100)
            page.keyboard.press("Escape")
        except Exception:
            pass

    return display, href
