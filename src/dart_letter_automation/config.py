from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


def project_root() -> Path:
    # src/dart_letter_automation/config.py -> project root is two parents up from package dir
    # .../src/dart_letter_automation/config.py
    # parents[0]=dart_letter_automation, parents[1]=src, parents[2]=<project root>
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class SignatoryConfig:
    coe_signatory_1: str
    sos_signatory_1: str
    involuntary_termination_signatory_1: str


@dataclass(frozen=True)
class RunConfig:
    excel_url: str
    sheet_name: str = "DART -EV APAC"
    start_row: int = 2
    end_row: int = 200
    headless: bool = False
    dry_run: bool = True
    download_dir: Path = project_root() / "downloads"
    open_word: bool = False  # reserved; we parse docx without Word
    keep_browser_open: bool = False

    # Defaults per your spec
    default_business_process: str = "EMPLOYMENT VERIFICATION"
    default_sub_process: str = "STANDARD LETTER"
    default_source_data: str = "WORKDAY"
