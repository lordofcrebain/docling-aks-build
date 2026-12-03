"""Document properties (title, author, dates). Docling does not export these, so we read them directly."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

import olefile

_NS = {
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "dcterms": "http://purl.org/dc/terms/",
}


def extract_metadata(data: bytes, fmt: str) -> dict:
    try:
        if fmt in ("docx", "xlsx", "pptx"):
            return _ooxml(data)
        if fmt in ("doc", "xls", "ppt"):
            return _ole(data)
        if fmt == "pdf":
            return _pdf(data)
    except Exception:  # metadata is best effort and must never fail a conversion
        return {}
    return {}


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v not in (None, "", [])}


def _ooxml(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        if "docProps/core.xml" not in zf.namelist():
            return {}
        root = ET.fromstring(zf.read("docProps/core.xml"))

    def text(tag: str) -> str | None:
        el = root.find(tag, _NS)
        return el.text.strip() if el is not None and el.text else None

    return _clean(
        {
            "title": text("dc:title"),
            "subject": text("dc:subject"),
            "author": text("dc:creator"),
            "keywords": text("cp:keywords"),
            "last_modified_by": text("cp:lastModifiedBy"),
            "created": text("dcterms:created"),
            "modified": text("dcterms:modified"),
            "language": text("dc:language"),
        }
    )


def _ole(data: bytes) -> dict:
    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        m = ole.get_metadata()
    finally:
        ole.close()

    def s(v):
        if isinstance(v, bytes):
            for enc in ("utf-8", "cp1252"):
                try:
                    return v.decode(enc).strip("\x00 ").strip()
                except UnicodeDecodeError:
                    continue
        return v

    def dt(v):
        return v.replace(tzinfo=timezone.utc).isoformat() if isinstance(v, datetime) else None

    return _clean(
        {
            "title": s(m.title),
            "subject": s(m.subject),
            "author": s(m.author),
            "keywords": s(m.keywords),
            "last_modified_by": s(m.last_saved_by),
            "created": dt(m.create_time),
            "modified": dt(m.last_saved_time),
        }
    )


def _pdf(data: bytes) -> dict:
    import pypdfium2 as pdfium  # installed with docling

    pdf = pdfium.PdfDocument(data)
    try:
        info = pdf.get_metadata_dict(skip_empty=True)
        pages = len(pdf)
    finally:
        pdf.close()
    return _clean(
        {
            "title": info.get("Title"),
            "subject": info.get("Subject"),
            "author": info.get("Author"),
            "keywords": info.get("Keywords"),
            "created": _pdf_date(info.get("CreationDate")),
            "modified": _pdf_date(info.get("ModDate")),
            "producer": info.get("Producer"),
            "page_count": pages,
        }
    )


def _pdf_date(v: str | None) -> str | None:
    """PDF dates look like D:20261112093000+01'00'."""
    if not v:
        return None
    raw = v[2:] if v.startswith("D:") else v
    try:
        base = datetime.strptime(raw[:14], "%Y%m%d%H%M%S")
    except ValueError:
        return v
    tz = raw[14:].replace("'", "")
    if tz in ("", "Z"):
        return base.replace(tzinfo=timezone.utc).isoformat()
    try:
        sign = 1 if tz[0] == "+" else -1
        hh, mm = int(tz[1:3]), int(tz[3:5] or 0)
        from datetime import timedelta

        return base.replace(tzinfo=timezone(sign * timedelta(hours=hh, minutes=mm))).isoformat()
    except (ValueError, IndexError):
        return base.isoformat()


def pdf_page_count(data: bytes) -> int | None:
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(data)
        try:
            return len(pdf)
        finally:
            pdf.close()
    except Exception:
        return None
