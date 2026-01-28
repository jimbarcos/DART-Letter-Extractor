from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from pathlib import Path
import re

from dart_letter_automation.analysis.process_classifier import classify_process, load_process_mappings


@dataclass(frozen=True)
class DerivedRowValues:
    business_process: str  # Col C
    sub_process: str  # Col D
    title_english: str  # Col F
    title_local: str  # Col G
    source_data: str  # Col H
    source_other: str  # Col I
    signatory_1: str  # Col J
    signatory_2: str  # Col K
    employee_signature: str  # Col L
    wd_data_elements: str  # Col X
    jj_branding: str  # Col Y


def looks_non_english(text: str) -> bool:
    # Heuristic: if there are CJK characters or a lot of non-ASCII.
    if any("\u4e00" <= ch <= "\u9fff" for ch in text):
        return True
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    return non_ascii >= 3


def infer_sub_process(template_title: str, default_sub_process: str = "COE") -> str:
    t = template_title.lower()
    if "involuntary" in t and "termination" in t:
        return "Involuntary Termination"
    if "sos" in t:
        return "STANDARD LETTER, STATEMENT OF SERVICE"
    return default_sub_process


def infer_signatory_1(sub_process: str, signatory_cfg: dict[str, str]) -> str:
    # signatory_cfg keys: COE, SOS, Involuntary Termination
    if "statement of service" in (sub_process or "").lower():
        return signatory_cfg.get("SOS", signatory_cfg.get("COE", ""))
    return signatory_cfg.get(sub_process, signatory_cfg.get("COE", ""))


def infer_signatory_2(sub_process: str, signatory_cfg: dict[str, str]) -> str:
    return signatory_cfg.get(sub_process, signatory_cfg.get("COE", ""))


def infer_employee_signature(sub_process: str, signatory_cfg: dict[str, str]) -> str:
    return signatory_cfg.get(sub_process, signatory_cfg.get("COE", ""))


_BOLD_MAP: dict[str, str] = {
    **{c: chr(ord("𝐀") + i) for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")},
    **{c: chr(ord("𝐚") + i) for i, c in enumerate("abcdefghijklmnopqrstuvwxyz")},
}


def _to_unicode_bold(text: str) -> str:
    return "".join(_BOLD_MAP.get(ch, ch) for ch in text)


def format_signatory(signatory_text: str) -> str:
    lines = [ln.rstrip() for ln in (signatory_text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    if lines[0].strip().lower() == "digital signature":
        lines[0] = _to_unicode_bold(lines[0])
    return "\n".join(lines)


def sanitize_title(template_title: str) -> str:
    # Use only the first non-empty line from Column E.
    for ln in (template_title or "").splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def extract_wd_data_elements(extracted_text: str | None) -> str:
    text = (extracted_text or "").lower()
    found: list[str] = []

    def _has_regex(patterns: list[str]) -> bool:
        return any(re.search(p, text, re.IGNORECASE) for p in patterns)

    def _has(patterns: list[str]) -> bool:
        return any(p in text for p in patterns)

    if _has(["employee name", "employee full name", "name of employee", "full legal name"]) or _has_regex(
        [r"\[\s*full\s+legal\s+name\s*\]", r"\[\s*employee\s+name\s*\]"]
    ):
        found.append("Employee Name")
    if _has(["position title", "job title", "title of position"]) or _has_regex(
        [r"\[\s*position\s+title\s*\]"]
    ):
        found.append("Position Title")
    if _has(["hire date", "hired date", "continuous date", "continuous service date"]) or _has_regex(
        [r"\[\s*continuous\s+service\s+date\s*\]", r"\[\s*hire\s+date\s*\]"]
    ):
        found.append("Hire Date")
    if _has(["location", "address", "insert address"]) or _has_regex(
        [r"\[\s*insert\s+address\s*\]", r"\[\s*location\s*\]"]
    ):
        found.append("Location")
    if _has(["salary", "compensation", "allowance", "allowances", "allowance/s"]) or _has_regex(
        [r"\[\s*monthly/annual\s+base\s+salary\s*\]", r"\[\s*allowance/s\s*\]"]
    ):
        if "Salary" not in found:
            found.append("Salary")
        if "Allowances" not in found and (
            _has(["allowance", "allowances", "allowance/s"]) or _has_regex([r"\[\s*allowance/s\s*\]"])
        ):
            found.append("Allowances")
    if _has(["termination date", "document issuance date"]) or _has_regex(
        [r"\[\s*termination\s+date\s*\]", r"\[\s*document\s+issuance\s+date\s*\]"]
    ):
        found.append("Termination Date")
    if _has(["wwid", "worker id", "employee id"]) or _has_regex([r"\bwwid\b"]):
        found.append("WWID")
    if _has(["national id", "passport", "passport no", "passport number"]) or _has_regex(
        [r"\bpassport\b", r"\bnational\s+id\b"]
    ):
        found.append("National ID")

    # Always include Legal Entity by default
    if "Legal Entity" not in found:
        found.append("Legal Entity")

    return "\n".join(found) if found else "Legal Entity"


def extract_jj_branding(extracted_text: str | None) -> str:
    if not extracted_text:
        return "N/A"

    def _clean_company(line: str) -> str:
        # Drop parentheticals like "(Australia)"
        cleaned = re.sub(r"\s*\([^)]*\)", "", line).strip()
        # Remove common legal suffixes
        cleaned = re.sub(
            r"\b(pty\s*ltd|limited|ltd|inc\.?|llc|company|co\.?|corp\.?|corporation)\b\.?",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        # Normalize spaces
        return re.sub(r"\s+", " ", cleaned).strip(" ,.")

    for line in extracted_text.splitlines():
        low = line.lower()
        if "johnson & johnson" in low and "family of companies" not in low:
            return _clean_company(line.strip()) or "N/A"

    return "N/A"


def derive_values_from_template_title(
    template_title: str,
    *,
    default_business_process: str = "EV",
    default_sub_process: str = "COE",
    default_source_data: str = "Workday",
    signatory_cfg: dict[str, str],
    signatory_cfg_2: dict[str, str],
    employee_signature_cfg: dict[str, str],
    extracted_text: str | None = None,
    process_mapping_csv: Path | None = None,
    debug_log: Callable[[str], None] | None = None,
) -> DerivedRowValues:
    clean_title = sanitize_title(template_title)
    sub_process = infer_sub_process(clean_title, default_sub_process=default_sub_process)

    if looks_non_english(clean_title):
        title_english = "N/A"
        title_local = clean_title
    else:
        title_english = clean_title
        title_local = "N/A"

    business_process = default_business_process
    source_data = default_source_data

    # Optional: override business_process/sub_process/source_data based on mapping rules.
    # We match primarily on the Column E template title (e.g., EV / Standard / PV / BV),
    # and use extracted text as additional signal when available.
    if process_mapping_csv is not None:
        try:
            mappings = load_process_mappings(process_mapping_csv)
            if mappings:
                combined = clean_title
                if extracted_text:
                    combined = f"{clean_title}\n{extracted_text}"
                hit = classify_process(text=combined, mappings=mappings)
                if hit is not None:
                    business_process = hit.business_process
                    sub_process = hit.sub_process
                    source_data = hit.source_data
                    if debug_log is not None:
                        debug_log(
                            "Process mapping matched: "
                            f"{business_process} / {sub_process} / {source_data} "
                            f"(score={hit.score:.2f}, matched={list(hit.matched)})"
                        )
                elif debug_log is not None:
                    debug_log("Process mapping: no match; using defaults.")
        except Exception:
            # Best-effort: if mapping fails, keep defaults.
            pass

    signatory_1 = format_signatory(infer_signatory_1(sub_process, signatory_cfg))
    signatory_2 = format_signatory(infer_signatory_2(sub_process, signatory_cfg_2))
    employee_signature = format_signatory(infer_employee_signature(sub_process, employee_signature_cfg))
    wd_data_elements = extract_wd_data_elements(extracted_text)
    jj_branding = extract_jj_branding(extracted_text)

    return DerivedRowValues(
        business_process=business_process,
        sub_process=sub_process,
        title_english=title_english,
        title_local=title_local,
        source_data=source_data,
        source_other="N/A",
        signatory_1=signatory_1,
        signatory_2=signatory_2,
        employee_signature=employee_signature,
        wd_data_elements=wd_data_elements,
        jj_branding=jj_branding,
    )
