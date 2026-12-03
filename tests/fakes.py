"""In-memory stand-ins for Azure Blob Storage and Storage Queues."""

import json
from dataclasses import dataclass, field

from azure.core.exceptions import ResourceNotFoundError


@dataclass
class FakeMessage:
    id: str
    content: str
    dequeue_count: int = 0


@dataclass
class FakeQueue:
    messages: list = field(default_factory=list)
    deleted: list = field(default_factory=list)

    def put(self, content: str) -> None:
        self.messages.append(FakeMessage(id=f"m{len(self.messages) + len(self.deleted) + 1}", content=content))

    def receive_messages(self, messages_per_page=1, visibility_timeout=30):
        # simplified: a received message stays "visible" for the next receive only if not deleted
        for m in self.messages:
            m.dequeue_count += 1
            return [m]
        return []

    def delete_message(self, msg) -> None:
        self.messages = [m for m in self.messages if m.id != msg.id]
        self.deleted.append(msg.id)


class FakeStorage:
    def __init__(self):
        self.blobs: dict[tuple[str, str], tuple[bytes, dict]] = {}
        self.queue = FakeQueue()

    def put(self, container, name, data: bytes, metadata=None):
        self.blobs[(container, name)] = (data, dict(metadata or {}))

    # --- interface used by the app ---
    def download(self, ref):
        if (ref.container, ref.name) not in self.blobs:
            raise ResourceNotFoundError("missing")
        data, meta = self.blobs[(ref.container, ref.name)]
        return data, meta, f"https://fake.blob.core.windows.net/{ref.container}/{ref.name}"

    def upload_json(self, container, name, payload, metadata=None):
        self.put(container, name, json.dumps(payload, ensure_ascii=False).encode(), metadata)
        return f"https://fake.blob.core.windows.net/{container}/{name}"

    def upload_bytes(self, container, name, data, metadata=None):
        self.put(container, name, data, metadata)
        return f"https://fake.blob.core.windows.net/{container}/{name}"

    def list_names(self, container, prefix):
        return sorted(n for c, n in self.blobs if c == container and n.startswith(prefix))

    def read_json(self, container, name):
        return json.loads(self.blobs[(container, name)][0])

    def delete_blob_if_exists(self, container, name):
        self.blobs.pop((container, name), None)
