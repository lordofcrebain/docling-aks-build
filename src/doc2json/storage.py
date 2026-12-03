"""Azure Blob and Queue access via managed identity (DefaultAzureCredential).

In Azure Container Apps the user-assigned identity is selected through the
AZURE_CLIENT_ID environment variable, which the Bicep template sets.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from .config import Settings

OPTION_PREFIX = "doc2json_"  # blob metadata keys like doc2json_ocr=force


@dataclass
class BlobRef:
    container: str
    name: str


def parse_queue_message(content: str, blob_account_url: str = "") -> BlobRef | None:
    """Accepts Event Grid schema, CloudEvents schema (base64 or plain) and a simple {"container","blob"} message.

    Returns None for events that are not about a newly created blob.
    """
    payload = _decode(content)
    if payload is None:
        return None
    if isinstance(payload, list):  # Event Grid batches
        payload = payload[0] if payload else {}
    if "container" in payload and ("blob" in payload or "name" in payload):
        return BlobRef(payload["container"], payload.get("blob") or payload["name"])
    etype = payload.get("eventType") or payload.get("type") or ""
    if etype and etype != "Microsoft.Storage.BlobCreated":
        return None
    url = (payload.get("data") or {}).get("url") or payload.get("url")
    if url:
        path = unquote(urlparse(url).path).lstrip("/")
        container, _, name = path.partition("/")
        if container and name:
            return BlobRef(container, name)
    subject = payload.get("subject") or ""
    if "/containers/" in subject and "/blobs/" in subject:
        container = subject.split("/containers/", 1)[1].split("/", 1)[0]
        name = subject.split("/blobs/", 1)[1]
        return BlobRef(container, unquote(name))
    return None


def _decode(content: str):
    for candidate in (content, None):
        try:
            text = candidate if candidate is not None else base64.b64decode(content, validate=True).decode("utf-8")
            return json.loads(text)
        except (ValueError, UnicodeDecodeError):
            continue
    return None


class Storage:
    def __init__(self, settings: Settings):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient
        from azure.storage.queue import QueueClient

        if not settings.blob_account_url:
            raise RuntimeError("DOC2JSON_BLOB_ACCOUNT_URL ist nicht gesetzt.")
        self.settings = settings
        cred = DefaultAzureCredential(exclude_interactive_browser_credential=True)
        self.blob = BlobServiceClient(settings.blob_account_url, credential=cred)
        self.queue = (
            QueueClient(settings.queue_account_url, settings.queue_name, credential=cred)
            if settings.queue_account_url
            else None
        )

    def download(self, ref: BlobRef) -> tuple[bytes, dict[str, str], str]:
        bc = self.blob.get_blob_client(ref.container, ref.name)
        stream = bc.download_blob()
        return stream.readall(), dict(stream.properties.metadata or {}), bc.url

    def upload_json(self, container: str, name: str, payload: dict, metadata: dict | None = None) -> str:
        from azure.storage.blob import ContentSettings

        bc = self.blob.get_blob_client(container, name)
        bc.upload_blob(
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            overwrite=True,
            content_settings=ContentSettings(content_type="application/json; charset=utf-8"),
            metadata=metadata or None,
        )
        return bc.url

    def upload_bytes(self, container: str, name: str, data: bytes, metadata: dict | None = None) -> str:
        bc = self.blob.get_blob_client(container, name)
        bc.upload_blob(data, overwrite=True, metadata=metadata or None)
        return bc.url

    def list_names(self, container: str, prefix: str) -> list[str]:
        return [b.name for b in self.blob.get_container_client(container).list_blobs(name_starts_with=prefix)]

    def read_json(self, container: str, name: str) -> dict:
        return json.loads(self.blob.get_blob_client(container, name).download_blob().readall())

    def delete_blob_if_exists(self, container: str, name: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            self.blob.get_blob_client(container, name).delete_blob()
        except ResourceNotFoundError:
            pass
