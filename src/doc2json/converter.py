"""Thin wrapper around the Docling DocumentConverter.

One converter is kept per OCR mode because Docling fixes the pipeline options
when the converter is built. The default mode ("auto") is created and warmed up
at startup; the others are created on first use.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Literal

from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.pipeline_options import (
    EasyOcrOptions,
    OcrMode,
    PdfPipelineOptions,
    RapidOcrOptions,
    TableFormerMode,
    TesseractCliOcrOptions,
)
from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
from docling_core.types.doc import DoclingDocument

from .config import Settings
from .detect import Detected

log = logging.getLogger(__name__)

OcrChoice = Literal["auto", "force", "off"]


class ConversionFailed(RuntimeError):
    pass


@dataclass
class Conversion:
    document: DoclingDocument
    status: str
    warnings: list[str] = field(default_factory=list)
    seconds: float = 0.0
    ocr: OcrChoice = "auto"


class Converter:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._converters: dict[OcrChoice, DocumentConverter] = {}
        self._lock = threading.Lock()
        self.ready = False

    # ---------- setup ----------
    def _ocr_options(self, mode: OcrChoice):
        s = self.settings
        ocr_mode = OcrMode.FULL_PAGE if mode == "force" else OcrMode.DEFAULT
        if s.ocr_engine == "tesseract":
            return TesseractCliOcrOptions(lang=s.ocr_lang_list, mode=ocr_mode, replace_broken_text_layer=True)
        if s.ocr_engine == "easyocr":
            return EasyOcrOptions(lang=[_iso2(x) for x in s.ocr_lang_list], mode=ocr_mode)
        return RapidOcrOptions(mode=ocr_mode)

    def _build(self, mode: OcrChoice) -> DocumentConverter:
        s = self.settings
        opts = PdfPipelineOptions()
        opts.do_ocr = mode != "off"
        if opts.do_ocr:
            opts.ocr_options = self._ocr_options(mode)
        opts.do_table_structure = True
        opts.table_structure_options.mode = TableFormerMode.ACCURATE if s.table_mode == "accurate" else TableFormerMode.FAST
        opts.table_structure_options.do_cell_matching = True
        opts.document_timeout = s.document_timeout
        opts.generate_page_images = False
        opts.generate_picture_images = False
        fo = {
            InputFormat.PDF: PdfFormatOption(pipeline_options=opts),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=opts),
        }
        return DocumentConverter(format_options=fo)

    def get(self, mode: OcrChoice = "auto") -> DocumentConverter:
        with self._lock:
            if mode not in self._converters:
                log.info("building Docling converter for ocr=%s", mode)
                self._converters[mode] = self._build(mode)
            return self._converters[mode]

    def warmup(self) -> None:
        """Load the PDF models (layout, tables, OCR) so the first request is fast."""
        t0 = time.perf_counter()
        self.get("auto").initialize_pipeline(InputFormat.PDF)
        self.ready = True
        log.info("Docling PDF pipeline ready after %.1f s", time.perf_counter() - t0)

    # ---------- conversion ----------
    def convert(self, data: bytes, detected: Detected, filename: str | None, ocr: OcrChoice = "auto") -> Conversion:
        stem = PurePath(filename or "document").stem or "document"
        source = DocumentStream(name=f"{stem}.{detected.extension}", stream=io.BytesIO(data))
        t0 = time.perf_counter()
        try:
            res = self.get(ocr).convert(source, raises_on_error=False, max_num_pages=self.settings.max_pages)
        except Exception as exc:  # docling raises for some backend errors even with raises_on_error=False
            raise ConversionFailed(f"{type(exc).__name__}: {exc}") from exc
        seconds = time.perf_counter() - t0
        warnings = [f"{e.component_type}: {e.error_message}" for e in (res.errors or [])]
        if res.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS) or res.document is None:
            raise ConversionFailed("; ".join(warnings) or f"Docling status {res.status.value}")
        if res.status == ConversionStatus.PARTIAL_SUCCESS:
            warnings.insert(0, "Teilweise konvertiert (z. B. Zeitlimit erreicht oder einzelne Seiten fehlerhaft).")
        return Conversion(document=res.document, status=res.status.value, warnings=warnings, seconds=seconds, ocr=ocr)


_TESS_TO_ISO = {"deu": "de", "eng": "en", "fra": "fr", "spa": "es", "ita": "it", "nld": "nl", "pol": "pl"}


def _iso2(code: str) -> str:
    return _TESS_TO_ISO.get(code, code)
