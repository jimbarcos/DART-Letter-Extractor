from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from playwright.sync_api import Page

from dart_letter_automation.analysis.doc_parser import extract_doc_parts, write_doc_parts_text
from dart_letter_automation.automation.downloader import download_docx_from_url, download_from_link_in_cell
from dart_letter_automation.automation.excel_online import (
    get_row_column_e_hyperlink_from_user_selection,
    open_excel,
    set_cell_value,
    wait_for_user_row_selection,
)
from dart_letter_automation.config import RunConfig


@dataclass(frozen=True)
class RowResult:
    row: int
    template_title: str
    downloaded_path: Path | None


def _format_parts_for_excel(parts_text: str) -> str:
    # Excel cell hard limit is 32,767 characters.
    # Keep a little headroom for the truncation marker.
    max_chars = 32_700
    if len(parts_text) <= max_chars:
        return parts_text
    return parts_text[:max_chars].rstrip() + "\n\n[TRUNCATED]"


def _cell(col: str, row: int) -> str:
    return f"{col}{row}"


def run_interactive_click_rows(
    page: Page,
    *,
    cfg: RunConfig,
    batch_count: int = 1,
    log: callable,
    stop_check: callable | None = None,
) -> list[RowResult]:
    """Continuously wait for the user to click a row and process it.

    Stops when stop_check indicates stop has been requested.
    """
    grid = open_excel(page, cfg.excel_url, sheet_name=cfg.sheet_name, log=log)
    _ = grid

    results: list[RowResult] = []
    log("Excel is ready. Click any cell in the row you want to process. Click Stop to end.")

    while True:
        if stop_check is not None and stop_check():
            break

        try:
            row = wait_for_user_row_selection(page, log=log, stop_check=stop_check)
        except Exception as e:
            if str(e) == "Stopped":
                break
            raise

        # Process N rows starting from the clicked row.
        count = max(1, batch_count)
        for offset in range(count):
            target_row = row + offset

            template_title, template_href = get_row_column_e_hyperlink_from_user_selection(
                page, row=target_row, log=log
            )
            if not template_title and not template_href:
                log(f"Row {target_row}: empty template (E); nothing to do.")
                results.append(RowResult(row=target_row, template_title="", downloaded_path=None))
                continue
            if not template_title and template_href:
                template_title = f"row_{target_row}_template"

            log(f"Row {target_row}: template='{template_title}'")

            suggested_name = template_title
            if suggested_name.lower().startswith("http://") or suggested_name.lower().startswith("https://"):
                suggested_name = f"row_{target_row}_template"

            downloaded_path: Path | None = None
            extracted_for_excel: str = ""
            try:
                if template_href:
                    downloaded_path = download_docx_from_url(
                        page,
                        url=template_href,
                        download_dir=cfg.download_dir,
                        suggested_name=suggested_name,
                        log=log,
                    )
                else:
                    downloaded_path = download_from_link_in_cell(
                        page,
                        cell_ref=_cell("E", target_row),
                        download_dir=cfg.download_dir,
                        suggested_name=suggested_name,
                        log=log,
                    )
                log(f"Row {target_row}: downloaded -> {downloaded_path}")

                parts = extract_doc_parts(downloaded_path)
                extracted_txt = write_doc_parts_text(downloaded_path, parts)
                log(
                    f"Row {target_row}: extracted header/body/footer (chars): "
                    f"{len(parts.header_text)}/{len(parts.body_text)}/{len(parts.footer_text)}"
                )
                log(f"Row {target_row}: extracted text saved -> {extracted_txt}")

                extracted_for_excel = (
                    "=== HEADER ===\n"
                    + (parts.header_text or "")
                    + "\n\n=== BODY ===\n"
                    + (parts.body_text or "")
                    + "\n\n=== FOOTER ===\n"
                    + (parts.footer_text or "")
                ).strip()
            except Exception as e:
                log(f"Row {target_row}: download/parse failed: {e}")

            if cfg.dry_run:
                log(f"Row {target_row}: dry-run, not writing back.")
            else:
                set_cell_value(page, _cell("Z", target_row), _format_parts_for_excel(extracted_for_excel))
                if extracted_for_excel:
                    log(f"Row {target_row}: wrote extracted text to Z")
                else:
                    log(f"Row {target_row}: no extracted text; cleared Z")

            results.append(RowResult(row=target_row, template_title=template_title, downloaded_path=downloaded_path))

        log("Ready for next row. Click another row to process.")

    return results
