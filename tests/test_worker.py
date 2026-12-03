import base64
import json

from doc2json.config import Settings
from doc2json.storage import BlobRef, parse_queue_message
from doc2json.worker import Worker, options_from_metadata

from .fakes import FakeStorage

URL = "https://acct.blob.core.windows.net/doc2json-in/kunde%20a/angebot.docx"


def event(url=URL, etype="Microsoft.Storage.BlobCreated"):
    return {"id": "1", "eventType": etype, "subject": "/blobServices/default/containers/doc2json-in/blobs/kunde a/angebot.docx", "data": {"api": "PutBlob", "url": url}}


def test_parse_event_grid_plain_and_base64():
    plain = json.dumps(event())
    b64 = base64.b64encode(plain.encode()).decode()
    for content in (plain, b64, json.dumps([event()])):
        assert parse_queue_message(content) == BlobRef("doc2json-in", "kunde a/angebot.docx")


def test_parse_cloudevents_and_simple():
    ce = {"specversion": "1.0", "type": "Microsoft.Storage.BlobCreated", "source": "x", "id": "1", "data": {"url": URL}}
    assert parse_queue_message(json.dumps(ce)) == BlobRef("doc2json-in", "kunde a/angebot.docx")
    assert parse_queue_message('{"container":"doc2json-in","blob":"x.pdf"}') == BlobRef("doc2json-in", "x.pdf")


def test_parse_ignores_other_events():
    assert parse_queue_message(json.dumps(event(etype="Microsoft.Storage.BlobDeleted"))) is None
    assert parse_queue_message("kein json") is None


def test_options_from_metadata():
    o = options_from_metadata({"doc2json_ocr": "force", "Doc2Json_Chunks": "false", "doc2json_chunk_max_tokens": "256", "other": "x"})
    assert (o.ocr, o.chunks, o.chunk_max_tokens, o.markdown) == ("force", False, 256, True)


def _worker(service, store, **kw):
    s = Settings(warmup=False, blob_account_url="x", queue_account_url="x", **kw)
    return Worker(s, service, store), s


def test_worker_converts_and_writes_json(service, fixture_bytes):
    store = FakeStorage()
    w, s = _worker(service, store)
    store.put("doc2json-in", "kunde a/angebot.docx", fixture_bytes("angebot.docx"), {"doc2json_chunks": "false"})
    store.queue.put(json.dumps(event()))
    assert w.run() == 1
    out = store.read_json("doc2json-out", "kunde a/angebot.docx.json")
    assert out["source"]["blob_url"].endswith("/doc2json-in/kunde a/angebot.docx")
    assert out["tables"][0]["columns"][0] == "Position" and "chunks" not in out
    assert not store.queue.messages


def test_worker_writes_error_for_unsupported(service):
    store = FakeStorage()
    w, _ = _worker(service, store)
    store.put("doc2json-in", "kaputt.bin", bytes(range(256)) * 4)
    store.queue.put('{"container":"doc2json-in","blob":"kaputt.bin"}')
    w.run()
    err = store.read_json("doc2json-out", "kaputt.bin.error.json")
    assert err["error"] == "UnsupportedFormat" and not store.queue.messages


def test_worker_retries_transient_errors_then_gives_up(service, fixture_bytes, monkeypatch):
    store = FakeStorage()
    w, _ = _worker(service, store, worker_max_attempts=2)
    store.put("doc2json-in", "a.docx", fixture_bytes("angebot.docx"))
    store.queue.put('{"container":"doc2json-in","blob":"a.docx"}')
    monkeypatch.setattr(w.svc, "convert", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("Netz weg")))
    w.run(max_messages=1)
    assert store.queue.messages, "first failure must leave the message for a retry"
    w.run(max_messages=1)
    assert not store.queue.messages
    assert store.read_json("doc2json-out", "a.docx.error.json")["attempts"] == 2


def test_worker_ignores_other_containers_and_missing_blobs(service):
    store = FakeStorage()
    w, _ = _worker(service, store)
    store.queue.put('{"container":"doc2json-out","blob":"x.json"}')
    store.queue.put('{"container":"doc2json-in","blob":"geloescht.pdf"}')
    assert w.run() == 2
    assert not store.queue.messages and not store.blobs
