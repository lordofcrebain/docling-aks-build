"""REST API (FastAPI).

Synchronous conversion for documents that finish within the Container Apps
ingress limit of 240 seconds, plus an asynchronous job API that hands larger
documents to the queue worker via Blob Storage.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
import threading
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Security, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from . import __version__
from .config import Settings, get_settings
from .converter import ConversionFailed, Converter
from .detect import UnsupportedFormat, detect, supported_formats
from .schema import json_schema
from .service import Doc2Json, DocumentTooLarge, Options
from .storage import OPTION_PREFIX
from .worker import output_names

log = logging.getLogger("doc2json.api")
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def create_app(settings: Settings | None = None, converter: Converter | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.service = Doc2Json(settings, converter)
        app.state.slots = asyncio.Semaphore(settings.max_concurrent)
        app.state.storage = None
        if settings.storage_enabled:
            from .storage import Storage

            app.state.storage = Storage(settings)
        conv = app.state.service.converter
        if settings.warmup:
            threading.Thread(target=_warmup, args=(conv,), daemon=True, name="docling-warmup").start()
        else:
            conv.ready = True
        if not settings.api_key_set:
            log.warning("DOC2JSON_API_KEYS ist leer: die API ist ohne Authentifizierung erreichbar.")
        yield

    app = FastAPI(
        title="doc2json",
        version=__version__,
        description="Kundendokumente (PDF, Office, Scans, E-Mails) in KI-freundliches JSON umwandeln.",
        lifespan=lifespan,
    )

    def require_key(key: Annotated[str | None, Security(_api_key_header)]) -> None:
        keys = settings.api_key_set
        if not keys:
            return
        if not key or not any(hmac.compare_digest(key, k) for k in keys):
            raise HTTPException(401, "Fehlender oder ungültiger API-Schlüssel (Header X-API-Key).")

    auth = [Depends(require_key)]

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz(request: Request):
        if not request.app.state.service.converter.ready:
            return JSONResponse({"status": "loading models"}, status_code=503)
        return {"status": "ready"}

    @app.get("/v1/formats", dependencies=auth, summary="Unterstützte Eingabeformate")
    def formats():
        return supported_formats()

    @app.get("/v1/schema", summary="JSON Schema der Ausgabe")
    def schema():
        return json_schema()

    @app.post("/v1/convert", dependencies=auth, summary="Dokument synchron konvertieren")
    async def convert(
        request: Request,
        file: Annotated[UploadFile, File(description="Beliebiges unterstütztes Dokument; das Format wird am Inhalt erkannt.")],
        markdown: bool = Query(True, description="Markdown-Fassung mitliefern"),
        chunks: bool = Query(True, description="Retrieval-Chunks mitliefern"),
        chunk_max_tokens: int | None = Query(None, ge=64, le=8192),
        ocr: Literal["auto", "force", "off"] = Query("auto", description="force = jede Seite per OCR lesen"),
        include_docling: bool = Query(False, description="Vollständiges DoclingDocument anhängen"),
    ):
        st = request.app.state
        data = await _read_limited(file, settings.max_file_mb)
        opts = Options(markdown=markdown, chunks=chunks, chunk_max_tokens=chunk_max_tokens, ocr=ocr, include_docling=include_docling)
        try:
            await asyncio.wait_for(st.slots.acquire(), timeout=settings.queue_wait_seconds)
        except asyncio.TimeoutError:
            raise HTTPException(503, "Alle Konvertierungsplätze belegt, bitte erneut versuchen.", headers={"Retry-After": "30"})
        try:
            return await run_in_threadpool(st.service.convert, data, file.filename, opts)
        finally:
            st.slots.release()

    @app.post("/v1/jobs", dependencies=auth, status_code=202, summary="Dokument asynchron konvertieren (große Dateien)")
    async def create_job(
        request: Request,
        file: Annotated[UploadFile, File()],
        markdown: bool = Query(True),
        chunks: bool = Query(True),
        chunk_max_tokens: int | None = Query(None, ge=64, le=8192),
        ocr: Literal["auto", "force", "off"] = Query("auto"),
        include_docling: bool = Query(False),
    ):
        store = _storage(request)
        data = await _read_limited(file, settings.max_file_mb)
        detect(data, file.filename)  # reject unsupported files immediately
        job_id = uuid.uuid4().hex
        name = f"api/{job_id}/{_safe_name(file.filename)}"
        meta = {
            f"{OPTION_PREFIX}markdown": str(markdown).lower(),
            f"{OPTION_PREFIX}chunks": str(chunks).lower(),
            f"{OPTION_PREFIX}ocr": ocr,
            f"{OPTION_PREFIX}include_docling": str(include_docling).lower(),
        }
        if chunk_max_tokens:
            meta[f"{OPTION_PREFIX}chunk_max_tokens"] = str(chunk_max_tokens)
        await run_in_threadpool(store.upload_bytes, settings.input_container, name, data, meta)
        return {"job_id": job_id, "status": "queued", "status_url": f"/v1/jobs/{job_id}"}

    @app.get("/v1/jobs/{job_id}", dependencies=auth, summary="Status bzw. Ergebnis eines Jobs")
    async def get_job(request: Request, job_id: str, result: bool = Query(False, description="Ergebnis-JSON direkt zurückgeben")):
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise HTTPException(404, "Unbekannter Job.")
        store = _storage(request)
        prefix = f"api/{job_id}/"
        inputs = await run_in_threadpool(store.list_names, settings.input_container, prefix)
        if not inputs:
            raise HTTPException(404, "Unbekannter Job.")
        ok_name, err_name = output_names(inputs[0])
        outputs = set(await run_in_threadpool(store.list_names, settings.output_container, prefix))
        if ok_name in outputs:
            body = {"job_id": job_id, "status": "succeeded", "output": f"{settings.output_container}/{ok_name}"}
            if result:
                body["result"] = await run_in_threadpool(store.read_json, settings.output_container, ok_name)
            return body
        if err_name in outputs:
            err = await run_in_threadpool(store.read_json, settings.output_container, err_name)
            return {"job_id": job_id, "status": "failed", "error": err.get("error"), "message": err.get("message")}
        return {"job_id": job_id, "status": "queued"}

    @app.exception_handler(UnsupportedFormat)
    async def _unsupported(_, exc):
        return JSONResponse({"error": "unsupported_format", "message": str(exc)}, status_code=415)

    @app.exception_handler(DocumentTooLarge)
    async def _too_large(_, exc):
        return JSONResponse({"error": "too_large", "message": str(exc)}, status_code=413)

    @app.exception_handler(ConversionFailed)
    async def _failed(_, exc):
        return JSONResponse({"error": "conversion_failed", "message": str(exc)}, status_code=422)

    return app


def _warmup(conv: Converter) -> None:
    try:
        conv.warmup()
    except Exception:
        log.exception("Docling warmup failed; PDF conversion will retry on first request")
        conv.ready = True  # Office formats still work; do not keep the replica out of rotation forever


async def _read_limited(file: UploadFile, max_mb: int) -> bytes:
    limit = max_mb * 1024 * 1024
    buf = bytearray()
    while chunk := await file.read(1024 * 1024):
        buf.extend(chunk)
        if len(buf) > limit:
            raise DocumentTooLarge(f"Datei größer als {max_mb} MB.")
    return bytes(buf)


def _storage(request: Request):
    store = request.app.state.storage
    if store is None:
        raise HTTPException(501, "Asynchrone Jobs brauchen Blob Storage (DOC2JSON_BLOB_ACCOUNT_URL).")
    return store


def _safe_name(name: str | None) -> str:
    base = (name or "document").replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r"[^\w.\- ]", "_", base).strip(" .") or "document"
    return base[:200]

