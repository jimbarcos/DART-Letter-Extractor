from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import csv
import re

try:
    from rapidfuzz import fuzz  # type: ignore
except Exception:  # pragma: no cover
    fuzz = None  # type: ignore


@dataclass(frozen=True)
class ProcessMapping:
    business_process: str
    sub_process: str
    source_data: str
    all_keywords: tuple[str, ...]
    any_keywords: tuple[str, ...]
    priority: int = 0


@dataclass(frozen=True)
class ProcessClassification:
    business_process: str
    sub_process: str
    source_data: str
    score: float
    matched: tuple[str, ...]


def _split_keywords(raw: str) -> tuple[str, ...]:
    raw = (raw or "").strip()
    if not raw:
        return ()
    parts = [p.strip() for p in raw.split(";")]
    return tuple(p for p in parts if p)


def _norm(text: str) -> str:
    t = (text or "").lower()
    # Template titles often use underscores; treat them as word separators.
    t = re.sub(r"[_\-\/]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _keyword_match(text_norm: str, keyword: str) -> bool:
    # Support alternatives with '|'
    alts = [a.strip().lower() for a in keyword.split("|") if a.strip()]
    if not alts:
        return False

    for alt in alts:
        if not alt:
            continue

        # Multi-word -> substring match
        if " " in alt:
            if alt in text_norm:
                return True
            # Optional fuzzy for multiword phrases
            if fuzz is not None and len(alt) >= 8:
                try:
                    if fuzz.partial_ratio(alt, text_norm) >= 92:
                        return True
                except Exception:
                    pass
            continue

        # Single word -> word boundary match
        if re.search(rf"\b{re.escape(alt)}\b", text_norm):
            return True

    return False


def load_process_mappings_csv(path: Path) -> list[ProcessMapping]:
    if not path.exists():
        return []

    mappings: list[ProcessMapping] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            bp = (row.get("business_process") or "").strip()
            sp = (row.get("sub_process") or "").strip()
            sd = (row.get("source_data") or "").strip()
            if not (bp and sp and sd):
                continue

            all_kw = _split_keywords(row.get("all_keywords") or "")
            any_kw = _split_keywords(row.get("any_keywords") or "")
            try:
                prio = int((row.get("priority") or "0").strip() or 0)
            except Exception:
                prio = 0

            mappings.append(
                ProcessMapping(
                    business_process=bp,
                    sub_process=sp,
                    source_data=sd,
                    all_keywords=all_kw,
                    any_keywords=any_kw,
                    priority=prio,
                )
            )

    return mappings


@lru_cache(maxsize=16)
def _load_cached(path_str: str, mtime_ns: int) -> tuple[ProcessMapping, ...]:
    path = Path(path_str)
    return tuple(load_process_mappings_csv(path))


def load_process_mappings(path: Path) -> list[ProcessMapping]:
    try:
        mtime = path.stat().st_mtime_ns
    except Exception:
        mtime = 0
    return list(_load_cached(str(path), mtime))


def classify_process(
    *,
    text: str,
    mappings: list[ProcessMapping],
    min_score: float = 1.0,
) -> ProcessClassification | None:
    text_norm = _norm(text)
    if not text_norm:
        return None

    best: ProcessClassification | None = None

    for m in mappings:
        matched: list[str] = []

        # Require all_keywords
        ok_all = True
        for kw in m.all_keywords:
            if _keyword_match(text_norm, kw):
                matched.append(kw)
            else:
                ok_all = False
                break
        if not ok_all:
            continue

        # any_keywords boosts score; if provided, require at least one.
        any_hits = 0
        for kw in m.any_keywords:
            if _keyword_match(text_norm, kw):
                any_hits += 1
                matched.append(kw)

        if m.any_keywords and any_hits == 0:
            continue

        score = float(len(m.all_keywords) + any_hits) + (m.priority / 100.0)
        if score < min_score:
            continue

        cand = ProcessClassification(
            business_process=m.business_process,
            sub_process=m.sub_process,
            source_data=m.source_data,
            score=score,
            matched=tuple(matched),
        )

        if best is None or cand.score > best.score:
            best = cand

    return best
