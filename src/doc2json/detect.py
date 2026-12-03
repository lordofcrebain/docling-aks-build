"""Content-based file format detection.

The file name is only used as a tie-breaker for plain-text formats. Everything
else is decided from the bytes, so a Word file named ``scan.pdf`` or a file
without an extension is still handled correctly.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from pathlib import PurePath

import filetype
import olefile


@dataclass(frozen=True)
class Detected:
    format: str  # stable format id used in the output, e.g. "docx"
    extension: str  # extension handed to Docling so it picks the right backend
    mime_type: str
    family: str  # pdf | word | spreadsheet | presentation | image | email | web | text | ebook


class UnsupportedFormat(ValueError):
    """The bytes are not a format we can convert."""


FORMATS: dict[str, Detected] = {
    d.format: d
    for d in [
        Detected("pdf", "pdf", "application/pdf", "pdf"),
        Detected("docx", "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "word"),
        Detected("doc", "doc", "application/msword", "word"),
        Detected("rtf", "rtf", "application/rtf", "word"),
        Detected("odt", "odt", "application/vnd.oasis.opendocument.text", "word"),
        Detected("xlsx", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "spreadsheet"),
        Detected("xls", "xls", "application/vnd.ms-excel", "spreadsheet"),
        Detected("ods", "ods", "application/vnd.oasis.opendocument.spreadsheet", "spreadsheet"),
        Detected("csv", "csv", "text/csv", "spreadsheet"),
        Detected("pptx", "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", "presentation"),
        Detected("ppt", "ppt", "application/vnd.ms-powerpoint", "presentation"),
        Detected("odp", "odp", "application/vnd.oasis.opendocument.presentation", "presentation"),
        Detected("png", "png", "image/png", "image"),
        Detected("jpeg", "jpg", "image/jpeg", "image"),
        Detected("tiff", "tiff", "image/tiff", "image"),
        Detected("bmp", "bmp", "image/bmp", "image"),
        Detected("webp", "webp", "image/webp", "image"),
        Detected("eml", "eml", "message/rfc822", "email"),
        Detected("msg", "msg", "application/vnd.ms-outlook", "email"),
        Detected("html", "html", "text/html", "web"),
        Detected("md", "md", "text/markdown", "text"),
        Detected("epub", "epub", "application/epub+zip", "ebook"),
    ]
}

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ODF = {
    "application/vnd.oasis.opendocument.text": "odt",
    "application/vnd.oasis.opendocument.spreadsheet": "ods",
    "application/vnd.oasis.opendocument.presentation": "odp",
    "application/epub+zip": "epub",
}
_IMAGE = {"png": "png", "jpg": "jpeg", "tif": "tiff", "bmp": "bmp", "webp": "webp"}
_EMAIL_HEADERS = ("from:", "to:", "subject:", "date:", "received:", "mime-version:", "message-id:", "return-path:")


def supported_formats() -> list[dict]:
    return [{"format": d.format, "mime_type": d.mime_type, "family": d.family} for d in FORMATS.values()]


def detect(data: bytes, filename: str | None = None) -> Detected:
    if not data:
        raise UnsupportedFormat("Die Datei ist leer.")
    head = data[:2048]
    suffix = PurePath(filename or "").suffix.lower().lstrip(".")

    if b"%PDF-" in head[:1024]:
        return FORMATS["pdf"]
    if data[:4] == b"PK\x03\x04":
        return _detect_zip(data)
    if data[:8] == _OLE_MAGIC:
        return _detect_ole(data)
    if head.lstrip()[:5] == b"{\\rtf":
        return FORMATS["rtf"]

    kind = filetype.guess(head)
    if kind is not None and kind.extension in _IMAGE:
        return FORMATS[_IMAGE[kind.extension]]
    if kind is not None and kind.mime.startswith(("video/", "audio/", "application/x-")):
        raise UnsupportedFormat(f"Nicht unterstütztes Format: {kind.mime}")

    text = _as_text(data)
    if text is None:
        raise UnsupportedFormat("Unbekanntes Binärformat.")
    return _detect_text(text, suffix)


def _detect_zip(data: bytes) -> Detected:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = set(zf.namelist())
            if "mimetype" in names:
                mt = zf.read("mimetype").decode("ascii", "ignore").strip()
                if mt in _ODF:
                    return FORMATS[_ODF[mt]]
            if "word/document.xml" in names:
                return FORMATS["docx"]
            if "xl/workbook.xml" in names:
                return FORMATS["xlsx"]
            if "ppt/presentation.xml" in names:
                return FORMATS["pptx"]
    except zipfile.BadZipFile as exc:
        raise UnsupportedFormat("Beschädigte ZIP- bzw. Office-Datei.") from exc
    raise UnsupportedFormat("ZIP-Archiv ohne unterstütztes Office-Dokument.")


def _detect_ole(data: bytes) -> Detected:
    try:
        ole = olefile.OleFileIO(io.BytesIO(data))
    except OSError as exc:
        raise UnsupportedFormat("Beschädigte Office-Datei (OLE).") from exc
    try:
        streams = {"/".join(p) for p in ole.listdir(streams=True, storages=True)}
    finally:
        ole.close()
    if "EncryptedPackage" in streams or "EncryptionInfo" in streams:
        raise UnsupportedFormat("Die Office-Datei ist passwortgeschützt.")
    if "WordDocument" in streams:
        return FORMATS["doc"]
    if "Workbook" in streams or "Book" in streams:
        return FORMATS["xls"]
    if "PowerPoint Document" in streams:
        return FORMATS["ppt"]
    if any(s.startswith("__substg1.0_") for s in streams) or "__properties_version1.0" in streams:
        return FORMATS["msg"]
    raise UnsupportedFormat("Unbekanntes OLE-Format.")


def _as_text(data: bytes) -> str | None:
    sample = data[:65536]
    if b"\x00" in sample:
        return None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return sample.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _detect_text(text: str, suffix: str) -> Detected:
    stripped = text.lstrip().lower()
    if stripped.startswith(("<!doctype html", "<html")) or ("<body" in stripped[:4096] and "</" in stripped[:8192]):
        return FORMATS["html"]
    first_lines = [ln.lower() for ln in text.splitlines()[:30]]
    header_hits = sum(1 for ln in first_lines if ln.startswith(_EMAIL_HEADERS))
    if header_hits >= 3 or (suffix == "eml" and header_hits >= 1):
        return FORMATS["eml"]
    if suffix == "csv" or _looks_like_csv(text):
        return FORMATS["csv"]
    return FORMATS["md"]


def _looks_like_csv(text: str) -> bool:
    lines = [ln for ln in text.splitlines()[:20] if ln.strip()]
    if len(lines) < 2:
        return False
    try:
        dialect = csv.Sniffer().sniff("\n".join(lines), delimiters=";,\t|")
    except csv.Error:
        return False
    counts = {ln.count(dialect.delimiter) for ln in lines}
    return len(counts) == 1 and counts.pop() >= 1
