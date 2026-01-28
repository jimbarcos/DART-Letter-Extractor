from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import zipfile

from docx import Document
from lxml import etree


@dataclass(frozen=True)
class DocParts:
    header_text: str
    body_text: str
    footer_text: str


def write_doc_parts_text(docx_path: Path, parts: DocParts, *, out_dir: Path | None = None) -> Path:
    """Write extracted parts to a sidecar .txt file for easy review."""
    target_dir = out_dir if out_dir is not None else docx_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)

    out_path = target_dir / f"{docx_path.stem}__extracted.txt"
    content = (
        "=== HEADER ===\n"
        + (parts.header_text or "")
        + "\n\n=== BODY ===\n"
        + (parts.body_text or "")
        + "\n\n=== FOOTER ===\n"
        + (parts.footer_text or "")
        + "\n"
    )
    out_path.write_text(content, encoding="utf-8")
    return out_path


def _join_lines(lines: list[str]) -> str:
    cleaned = [ln.strip() for ln in lines if ln and ln.strip()]
    return "\n".join(cleaned)


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_NS = {"w": _W_NS}


def _extract_text_from_word_xml(xml_bytes: bytes) -> str:
    """Extract visible text from a WordprocessingML XML part.

    This catches text that python-docx sometimes misses (notably text in
    textboxes/shapes), by reading <w:t> nodes directly.
    """
    try:
        root = etree.fromstring(xml_bytes)
    except Exception:
        return ""

    paragraphs: list[str] = []
    for p in root.xpath(".//w:p", namespaces=_NS):
        chunks: list[str] = []
        for node in p.xpath(".//w:t | .//w:tab | .//w:br", namespaces=_NS):
            tag = node.tag
            if tag.endswith("}t"):
                if node.text:
                    chunks.append(node.text)
            elif tag.endswith("}tab"):
                chunks.append("\t")
            elif tag.endswith("}br"):
                chunks.append("\n")

        txt = "".join(chunks)
        txt = "\n".join([ln.strip() for ln in txt.splitlines() if ln.strip()])
        if txt:
            paragraphs.append(txt)

    return "\n".join(paragraphs).strip()


def _extract_text_from_docx_parts(docx_path: Path) -> tuple[str, str, str]:
    """Extract header/body/footer text by directly parsing XML parts."""
    try:
        with zipfile.ZipFile(docx_path) as zf:
            body = ""
            try:
                body = _extract_text_from_word_xml(zf.read("word/document.xml"))
            except Exception:
                body = ""

            headers: list[str] = []
            footers: list[str] = []
            for name in sorted(zf.namelist()):
                if name.startswith("word/header") and name.endswith(".xml"):
                    try:
                        txt = _extract_text_from_word_xml(zf.read(name))
                        if txt:
                            headers.append(txt)
                    except Exception:
                        continue
                elif name.startswith("word/footer") and name.endswith(".xml"):
                    try:
                        txt = _extract_text_from_word_xml(zf.read(name))
                        if txt:
                            footers.append(txt)
                    except Exception:
                        continue

            header = "\n\n".join(headers).strip()
            footer = "\n\n".join(footers).strip()
            return header, body, footer
    except Exception:
        return "", "", ""


def extract_doc_parts(docx_path: Path) -> DocParts:
    """Extract header/body/footer from a .docx using python-docx.

    This avoids COM automation and works even if Word is not installed.
    """
    header_docx = ""
    body_docx = ""
    footer_docx = ""

    try:
        document = Document(str(docx_path))

        header_lines: list[str] = []
        footer_lines: list[str] = []

        def _append_table_text(tables, target: list[str]) -> None:
            for table in tables:
                for row in table.rows:
                    for cell in row.cells:
                        for p in cell.paragraphs:
                            target.append(p.text)

        # Many templates store header/footer in the first section.
        # If there are multiple sections, we aggregate lines across sections.
        for section in document.sections:
            for paragraph in section.header.paragraphs:
                header_lines.append(paragraph.text)
            _append_table_text(section.header.tables, header_lines)

            for paragraph in section.footer.paragraphs:
                footer_lines.append(paragraph.text)
            _append_table_text(section.footer.tables, footer_lines)

        body_lines = [p.text for p in document.paragraphs]
        _append_table_text(document.tables, body_lines)

        header_docx = _join_lines(header_lines)
        body_docx = _join_lines(body_lines)
        footer_docx = _join_lines(footer_lines)
    except Exception:
        # We'll fall back to raw XML extraction.
        pass

    header_xml, body_xml, footer_xml = _extract_text_from_docx_parts(docx_path)

    # Prefer whichever extraction yields more text; this helps for textboxes/shapes.
    header_text = header_docx if len(header_docx) >= len(header_xml) else header_xml
    body_text = body_docx if len(body_docx) >= len(body_xml) else body_xml
    footer_text = footer_docx if len(footer_docx) >= len(footer_xml) else footer_xml

    return DocParts(header_text=header_text, body_text=body_text, footer_text=footer_text)
