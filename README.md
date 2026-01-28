# DART Letter Automation (Excel Online + DOCX)

Tkinter GUI app that:
- Opens an Excel Online workbook link
- Iterates rows in the **Letter - BR** sheet
- Clicks the template link in Column E to download a DOCX
- Extracts header/body/footer text from the DOCX
- Writes the extracted text back into the row (Column Z)

## Setup (Windows)

1) Create/activate a venv

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2) Install dependencies

```powershell
pip install -r requirements.txt
pip install -e .
python -m playwright install chromium
```

3) Run the app

```powershell
python -m dart_letter_automation
```

Notes:
- `python -m` requires a module name (e.g. `dart_letter_automation`), not a path like `./dart_letter_automation/`.
- After `pip install -e .`, you can also run: `dart-letter-automation`

## Notes

- This uses **Playwright** to drive the browser.
- Downloads are handled via Playwright download events (no OS “Save As” dialog).
- DOCX parsing uses `python-docx` (does not require opening Word).

If your Excel Online tenant forces a native file-save prompt, we’ll adjust the browser profile/prefs.
