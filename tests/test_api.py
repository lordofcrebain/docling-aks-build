import pytest
from fastapi.testclient import TestClient

from doc2json.api import create_app
from doc2json.config import Settings
from doc2json.schema import Doc2JsonResult
from doc2json.worker import Worker

from .fakes import FakeStorage

KEY = {"X-API-Key": "geheim"}


@pytest.fixture
def client(converter):
    s = Settings(warmup=False, api_keys="geheim,zweiter", max_file_mb=5, blob_account_url="", queue_account_url="")
    with TestClient(create_app(s, converter)) as c:
        yield c


def test_health_and_ready(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200


def test_requires_api_key(client, fixture_bytes):
    files = {"file": ("angebot.docx", fixture_bytes("angebot.docx"))}
    assert client.post("/v1/convert", files=files).status_code == 401
    assert client.post("/v1/convert", files=files, headers={"X-API-Key": "falsch"}).status_code == 401


def test_convert_detects_format_without_extension(client, fixture_bytes):
    files = {"file": ("upload", fixture_bytes("projektstatus.pptx"))}
    r = client.post("/v1/convert", files=files, headers={"X-API-Key": "zweiter"}, params={"chunks": "false"})
    assert r.status_code == 200, r.text
    body = r.json()
    Doc2JsonResult.model_validate(body)
    assert body["source"]["format"] == "pptx" and "chunks" not in body


def test_unsupported_and_too_large(client):
    r = client.post("/v1/convert", files={"file": ("x.bin", bytes(range(256)) * 4)}, headers=KEY)
    assert r.status_code == 415 and r.json()["error"] == "unsupported_format"
    r = client.post("/v1/convert", files={"file": ("big.pdf", b"%PDF-1.7" + b"0" * (6 * 1024 * 1024))}, headers=KEY)
    assert r.status_code == 413


def test_schema_and_formats(client):
    assert client.get("/v1/schema").json()["title"] == "doc2json result"
    fmts = {f["format"] for f in client.get("/v1/formats", headers=KEY).json()}
    assert {"pdf", "docx", "xlsx", "pptx", "doc", "xls", "ppt", "eml", "png"} <= fmts


def test_jobs_need_storage(client, fixture_bytes):
    r = client.post("/v1/jobs", files={"file": ("a.docx", fixture_bytes("angebot.docx"))}, headers=KEY)
    assert r.status_code == 501


def test_job_roundtrip_with_worker(client, fixture_bytes, service):
    store = FakeStorage()
    client.app.state.storage = store
    s = client.app.state.settings

    r = client.post("/v1/jobs", files={"file": ("Angebot 2026.docx", fixture_bytes("angebot.docx"))}, headers=KEY, params={"ocr": "off", "chunks": "false"})
    assert r.status_code == 202, r.text
    job = r.json()
    assert client.get(job["status_url"], headers=KEY).json()["status"] == "queued"

    # Event Grid would now put a BlobCreated event into the queue; simulate that and run the worker
    (name,) = store.list_names(s.input_container, f"api/{job['job_id']}/")
    store.queue.put('{"eventType":"Microsoft.Storage.BlobCreated","subject":"/blobServices/default/containers/%s/blobs/%s"}' % (s.input_container, name))
    assert Worker(s, service, store).run() == 1

    done = client.get(job["status_url"], headers=KEY, params={"result": "true"}).json()
    assert done["status"] == "succeeded"
    assert done["result"]["source"]["filename"] == "Angebot 2026.docx"
    assert "chunks" not in done["result"]
    assert client.get("/v1/jobs/" + "0" * 32, headers=KEY).status_code == 404
