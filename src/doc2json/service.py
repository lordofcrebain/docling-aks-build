"""High-level entry point shared by the API, the queue worker and the CLI."""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from typing import Any

from . import SCHEMA_VERSION, __version__
from .chunking import make_chunks
from .config import Settings
from .converter import Converter, OcrChoice
from .detect import Detected, detect
from .metadata import extract_metadata, pdf_page_count
from .normalize import normalize

log = logging.getLogger(__name__)


@dataclass
class Options:
    markdown: bool = True
    chunks: bool = True
    chunk_max_tokens: int | None = None
    ocr: OcrChoice = "auto"
    include_docling: bool = False


class DocumentTooLarge(ValueError):
    pass


def _engine_version() -> str:
    try:
        return version("docling")
    except PackageNotFoundError:
        return "unknown"


class Doc2Json:
    def __init__(self, settings: Settings, converter: Converter | None = None):
        self.settings = settings
        self.converter = converter or Converter(settings)

    def convert(self, data: bytes, filename: str | None = None, options: Options | None = None) -> dict[str, Any]:
        opts = options or Options()
        t0 = time.perf_counter()
        if len(data) > self.settings.max_file_mb * 1024 * 1024:
            raise DocumentTooLarge(f"Datei größer als {self.settings.max_file_mb} MB.")
        detected: Detected = detect(data, filename)
        if detected.format == "pdf":
            pages = pdf_page_count(data)
            if pages and pages > self.settings.max_pages:
                raise DocumentTooLarge(f"PDF hat {pages} Seiten, erlaubt sind {self.settings.max_pages}.")

        meta = extract_metadata(data, detected.format)
        conv = self.converter.convert(data, detected, filename, ocr=opts.ocr)
        doc = conv.document
        norm = normalize(doc, detected)

        page_count = meta.pop("page_count", None) or (len(doc.pages) if doc.pages else None)
        if detected.family in ("spreadsheet", "presentation"):
            page_count = None  # docling counts sheets/slides as pages; reported as sheets/slide_count instead
        sheets = list(dict.fromkeys(b["sheet"] for b in norm["blocks"] if "sheet" in b))

        result: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "source": {
                "filename": filename,
                "format": detected.format,
                "mime_type": detected.mime_type,
                "family": detected.family,
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                **({"page_count": page_count} if page_count else {}),
                **({"slide_count": len(doc.pages)} if detected.family == "presentation" and doc.pages else {}),
                **({"sheets": sheets} if sheets else {}),
            },
            "metadata": meta,
            "summary": {
                "blocks": len(norm["blocks"]),
                "headings": len(norm["outline"]),
                "tables": len(norm["tables"]),
                "pictures": len(norm["pictures"]),
                "characters": sum(len(b.get("text", "")) for b in norm["blocks"]),
            },
            "outline": norm["outline"],
            "blocks": norm["blocks"],
            "tables": norm["tables"],
            "pictures": norm["pictures"],
        }
        if opts.markdown:
            result["markdown"] = doc.export_to_markdown()
        if opts.chunks:
            result["chunks"] = make_chunks(doc, opts.chunk_max_tokens or self.settings.chunk_max_tokens, norm["ref_to_block"])
        if opts.include_docling:
            result["docling"] = doc.export_to_dict()
        result["processing"] = {
            "engine": "docling",
            "engine_version": _engine_version(),
            "doc2json_version": __version__,
            "status": conv.status,
            "ocr": conv.ocr,
            "ocr_engine": self.settings.ocr_engine if detected.family in ("pdf", "image") and conv.ocr != "off" else None,
            "duration_ms": round((time.perf_counter() - t0) * 1000),
            "warnings": conv.warnings,
        }
        if not norm["blocks"]:
            result["processing"]["warnings"].append(
                "Kein Inhalt erkannt. Bei gescannten Dokumenten ocr=force versuchen."
            )
        log.info("converted %s (%s) in %.2fs: %s blocks, %s tables", filename, detected.format, conv.seconds, len(norm["blocks"]), len(norm["tables"]))
        return result
