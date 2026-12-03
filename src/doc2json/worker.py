"""Queue worker for the drop-folder pipeline.

Flow: a file lands in the input container -> Event Grid writes a BlobCreated
event into the storage queue -> KEDA starts a Container Apps job execution ->
this worker converts the file and writes <path>.json to the output container.
Failures that will not go away on retry (unsupported format, too large,
conversion error) or that exceeded the retry budget produce <path>.error.json.
"""

from __future__ import annotations

import logging
import posixpath
import time
from datetime import datetime, timezone

from .config import Settings
from .converter import ConversionFailed
from .detect import UnsupportedFormat
from .service import Doc2Json, DocumentTooLarge, Options
from .storage import OPTION_PREFIX, BlobRef, Storage, parse_queue_message

log = logging.getLogger(__name__)

PERMANENT_ERRORS = (UnsupportedFormat, DocumentTooLarge, ConversionFailed)


def options_from_metadata(meta: dict[str, str]) -> Options:
    m = {k.lower()[len(OPTION_PREFIX):]: v for k, v in meta.items() if k.lower().startswith(OPTION_PREFIX)}

    def flag(key: str, default: bool) -> bool:
        return default if key not in m else m[key].strip().lower() in ("1", "true", "yes", "ja")

    ocr = m.get("ocr", "auto").lower()
    return Options(
        markdown=flag("markdown", True),
        chunks=flag("chunks", True),
        chunk_max_tokens=int(m["chunk_max_tokens"]) if m.get("chunk_max_tokens", "").isdigit() else None,
        ocr=ocr if ocr in ("auto", "force", "off") else "auto",
        include_docling=flag("include_docling", False),
    )


def output_names(blob_name: str) -> tuple[str, str]:
    return f"{blob_name}.json", f"{blob_name}.error.json"


class Worker:
    def __init__(self, settings: Settings, service: Doc2Json, storage: Storage):
        self.s = settings
        self.svc = service
        self.store = storage

    def process_blob(self, ref: BlobRef) -> str:
        data, meta, url = self.store.download(ref)
        result = self.svc.convert(data, posixpath.basename(ref.name), options_from_metadata(meta))
        result["source"]["blob_url"] = url
        ok_name, err_name = output_names(ref.name)
        out_url = self.store.upload_json(self.s.output_container, ok_name, result)
        self.store.delete_blob_if_exists(self.s.output_container, err_name)
        return out_url

    def write_error(self, ref: BlobRef, exc: Exception, attempts: int) -> None:
        _, err_name = output_names(ref.name)
        self.store.upload_json(
            self.s.output_container,
            err_name,
            {
                "source": {"container": ref.container, "blob": ref.name},
                "error": type(exc).__name__,
                "message": str(exc),
                "attempts": attempts,
                "failed_at": datetime.now(timezone.utc).isoformat(),
            },
        )

    def run(self, max_messages: int | None = None) -> int:
        """Processes up to max_messages queue messages, then returns the number handled."""
        from azure.core.exceptions import ResourceNotFoundError

        q = self.store.queue
        if q is None:
            raise RuntimeError("DOC2JSON_QUEUE_ACCOUNT_URL ist nicht gesetzt.")
        limit = max_messages or self.s.worker_max_messages
        visibility = int(self.s.document_timeout) + 300
        handled = 0
        while handled < limit:
            msg = next(iter(q.receive_messages(messages_per_page=1, visibility_timeout=visibility)), None)
            if msg is None:
                break
            handled += 1
            ref = parse_queue_message(msg.content)
            if ref is None or ref.container != self.s.input_container:
                log.info("ignoring message %s (no BlobCreated in %s)", msg.id, self.s.input_container)
                q.delete_message(msg)
                continue
            t0 = time.perf_counter()
            try:
                out = self.process_blob(ref)
                q.delete_message(msg)
                log.info("ok %s -> %s (%.1fs)", ref.name, out, time.perf_counter() - t0)
            except ResourceNotFoundError:
                log.warning("blob %s/%s no longer exists, dropping message", ref.container, ref.name)
                q.delete_message(msg)
            except PERMANENT_ERRORS as exc:
                log.warning("permanent failure for %s: %s", ref.name, exc)
                self.write_error(ref, exc, msg.dequeue_count)
                q.delete_message(msg)
            except Exception as exc:  # transient: let the message become visible again
                log.exception("attempt %s failed for %s", msg.dequeue_count, ref.name)
                if msg.dequeue_count >= self.s.worker_max_attempts:
                    self.write_error(ref, exc, msg.dequeue_count)
                    q.delete_message(msg)
        return handled
