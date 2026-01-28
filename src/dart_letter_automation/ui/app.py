from __future__ import annotations

import threading
import tkinter as tk
from tkinter import ttk
import traceback

from dart_letter_automation.automation.browser import start_browser, stop_browser
from dart_letter_automation.automation.runner import run_interactive_click_rows
from dart_letter_automation.config import RunConfig, project_root
from dart_letter_automation.logging_utils import setup_file_logger


class App(ttk.Frame):
    def __init__(self, master: tk.Tk):
        super().__init__(master)
        self.master = master

        self._stop_event = threading.Event()
        self._run_thread: threading.Thread | None = None

        self.url_var = tk.StringVar()
        self.sheet_var = tk.StringVar(value="DART -EV APAC")
        self.headless_var = tk.BooleanVar(value=False)
        self.dry_run_var = tk.BooleanVar(value=False)
        self.keep_browser_open_var = tk.BooleanVar(value=True)
        self.batch_count_var = tk.StringVar(value="1")

        self._build()

    def _build(self) -> None:
        self.master.title("DART Letter Automation")
        self.pack(fill="both", expand=True, padx=12, pady=12)

        frm = ttk.LabelFrame(self, text="Workbook")
        frm.pack(fill="x")

        ttk.Label(frm, text="Excel Online URL:").grid(row=0, column=0, sticky="w")
        ttk.Entry(frm, textvariable=self.url_var, width=120).grid(row=0, column=1, sticky="we", padx=8)
        ttk.Label(frm, text="Sheet:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(frm, textvariable=self.sheet_var, width=40).grid(row=1, column=1, sticky="w", padx=8, pady=(6, 0))
        frm.columnconfigure(1, weight=1)

        frm2 = ttk.LabelFrame(self, text="Run options")
        frm2.pack(fill="x", pady=(10, 0))

        ttk.Label(frm2, text="Mode:").grid(row=0, column=0, sticky="w")
        ttk.Label(frm2, text="Click a cell in the target row; automation downloads DOCX from Column E and writes extracted text to Column Z.").grid(
            row=0, column=1, sticky="w", padx=(8, 16)
        )

        ttk.Checkbutton(frm2, text="Headless", variable=self.headless_var).grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Checkbutton(frm2, text="Dry run (no writeback)", variable=self.dry_run_var).grid(
            row=1, column=1, sticky="w", padx=(12, 0), pady=(6, 0)
        )
        ttk.Checkbutton(frm2, text="Keep browser open", variable=self.keep_browser_open_var).grid(
            row=1, column=2, sticky="w", padx=(12, 0), pady=(6, 0)
        )

        ttk.Label(frm2, text="Process N rows (from clicked row):").grid(row=2, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(frm2, textvariable=self.batch_count_var, width=6).grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

        btns = ttk.Frame(self)
        btns.pack(fill="x", pady=(10, 0))

        self.start_btn = ttk.Button(btns, text="Start", command=self._on_start)
        self.start_btn.pack(side="left")

        self.stop_btn = ttk.Button(btns, text="Stop / Close Browser", command=self._on_stop)
        self.stop_btn.pack(side="left", padx=8)

        self.status_var = tk.StringVar(value="Idle")
        ttk.Label(btns, textvariable=self.status_var).pack(side="left", padx=12)

        logfrm = ttk.LabelFrame(self, text="Log")
        logfrm.pack(fill="both", expand=True, pady=(10, 0))

        self.log = tk.Text(logfrm, height=18, wrap="word")
        self.log.pack(fill="both", expand=True)

    def _append_log(self, msg: str) -> None:
        self.log.insert("end", msg + "\n")
        self.log.see("end")

    def _on_stop(self) -> None:
        self._stop_event.set()
        self._append_log("Stop requested. Closing browser when safe...")

    def _on_start(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            self._append_log("Please enter an Excel Online URL.")
            return

        # Basic validation: we need the WORKBOOK URL (xlsx), not a template/docx URL.
        lowered = url.lower()
        if not (lowered.startswith("http://") or lowered.startswith("https://")):
            self._append_log(
                "The URL must start with https:// (copy the full workbook URL from the browser address bar)."
            )
            return
        if ".docx" in lowered or "/:w:/" in lowered:
            self._append_log(
                "It looks like you pasted a Word (.docx) link. Please paste the Excel workbook (.xlsx) link instead."
            )
            return

        self.start_btn.configure(state="disabled")
        self.status_var.set("Running...")
        self._stop_event.clear()

        cfg = RunConfig(
            excel_url=url,
            sheet_name=self.sheet_var.get().strip() or "DART -EV APAC",
            headless=bool(self.headless_var.get()),
            dry_run=bool(self.dry_run_var.get()),
            keep_browser_open=bool(self.keep_browser_open_var.get()),
        )

        try:
            batch_count = int(self.batch_count_var.get().strip() or "1")
        except Exception:
            batch_count = 1
        if batch_count < 1:
            batch_count = 1

        def worker() -> None:
            session = None
            logger = None
            log_paths = None
            try:
                logger, log_paths = setup_file_logger(log_dir=project_root() / "logs")

                session = start_browser(headless=cfg.headless, download_dir=cfg.download_dir)
                page = session.context.new_page()

                def log(msg: str) -> None:
                    # Always send to UI
                    self._ui_log(msg)
                    # Also persist to file
                    if logger is not None:
                        logger.info(msg)

                # Capture browser/page errors into the same log
                def _on_console(m) -> None:
                    try:
                        log(f"[browser console] {m.type}: {m.text}")
                    except Exception:
                        pass

                def _on_pageerror(err) -> None:
                    try:
                        log(f"[pageerror] {err}")
                    except Exception:
                        pass

                page.on("console", _on_console)
                page.on("pageerror", _on_pageerror)

                self._ui_log(
                    "Browser started (Playwright Chromium). If Microsoft login appears, complete it in that window; "
                    "this app will wait until Excel finishes loading."
                )
                if log_paths is not None:
                    self._ui_log(f"Log file: {log_paths.log_file.resolve()}")

                log(f"Project root: {project_root()}")
                log(f"Download dir: {cfg.download_dir.resolve()}")

                log(f"Workbook URL: {cfg.excel_url}")

                results = run_interactive_click_rows(
                    page,
                    cfg=cfg,
                    batch_count=batch_count,
                    log=log,
                    stop_check=self._stop_event.is_set,
                )
                log(f"Done. Processed {len(results)} row(s).")

                if cfg.keep_browser_open:
                    log("Browser is being kept open. Click 'Stop / Close Browser' to close it.")
                    while not self._stop_event.wait(timeout=0.5):
                        pass
            except Exception as e:
                tb = traceback.format_exc()
                self._ui_log(f"FAILED: {e}")
                self._ui_log(tb)
                if logger is not None:
                    logger.error(f"FAILED: {e}")
                    logger.error(tb)
            finally:
                if session is not None:
                    try:
                        stop_browser(session)
                    except Exception:
                        pass
                self.master.after(0, lambda: self.start_btn.configure(state="normal"))
                self.master.after(0, lambda: self.status_var.set("Idle"))

        self._run_thread = threading.Thread(target=worker, daemon=True)
        self._run_thread.start()

    def _ui_log(self, msg: str) -> None:
        self.master.after(0, lambda: self._append_log(msg))


def main() -> None:
    root = tk.Tk()
    App(root)
    root.mainloop()
