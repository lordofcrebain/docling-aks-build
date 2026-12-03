"""Retrieval-ready chunks without downloading a tokenizer.

Docling's HybridChunker normally uses a Hugging Face tokenizer. To keep the
container fully offline we plug in an approximate token counter (about 3.5
characters per token, a conservative value for German and English with
GPT-style tokenizers). Chunks respect section boundaries, repeat table headers
when a table is split and carry the heading path as context.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from docling_core.transforms.chunker.hierarchical_chunker import ChunkingDocSerializer, ChunkingSerializerProvider
from docling_core.transforms.chunker.hybrid_chunker import HybridChunker
from docling_core.transforms.chunker.tokenizer.base import BaseTokenizer
from docling_core.transforms.serializer.markdown import MarkdownTableSerializer
from docling_core.types.doc import DoclingDocument

CHARS_PER_TOKEN = 3.5


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN)) if text else 0


class ApproxTokenizer(BaseTokenizer):
    max_tokens: int = 512

    def count_tokens(self, text: str) -> int:
        return estimate_tokens(text)

    def get_max_tokens(self) -> int:
        return self.max_tokens

    def get_tokenizer(self) -> Callable[[str], int]:
        return estimate_tokens


class _MarkdownTables(ChunkingSerializerProvider):
    """Tables inside chunks as Markdown (header row kept), easier for LLMs than Docling's default triplets."""

    def get_serializer(self, doc: DoclingDocument) -> ChunkingDocSerializer:
        return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())


def make_chunks(doc: DoclingDocument, max_tokens: int, ref_to_block: dict[str, str]) -> list[dict[str, Any]]:
    chunker = HybridChunker(
        tokenizer=ApproxTokenizer(max_tokens=max_tokens),
        merge_peers=True,
        repeat_table_header=True,
        serializer_provider=_MarkdownTables(),
    )
    out: list[dict[str, Any]] = []
    for i, ch in enumerate(chunker.chunk(dl_doc=doc), start=1):
        text = chunker.contextualize(chunk=ch)
        items = getattr(ch.meta, "doc_items", []) or []
        pages = sorted({p.page_no for it in items for p in (getattr(it, "prov", None) or [])})
        block_ids = [ref_to_block[it.self_ref] for it in items if it.self_ref in ref_to_block]
        out.append(
            {
                "id": f"c{i}",
                "text": text,
                "headings": list(ch.meta.headings or []),
                "pages": pages,
                "block_ids": list(dict.fromkeys(block_ids)),
                "token_estimate": estimate_tokens(text),
            }
        )
    return out
