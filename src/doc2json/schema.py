"""Pydantic description of the doc2json output. Used for the published JSON Schema and in tests."""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(_M):
    filename: Optional[str] = None
    format: str = Field(description="Erkanntes Format, z. B. pdf, docx, xlsx, pptx, doc, eml, png")
    mime_type: str
    family: Literal["pdf", "word", "spreadsheet", "presentation", "image", "email", "web", "text", "ebook"]
    size_bytes: int
    sha256: str
    page_count: Optional[int] = None
    slide_count: Optional[int] = None
    sheets: Optional[list[str]] = None
    blob_url: Optional[str] = None


class Summary(_M):
    blocks: int
    headings: int
    tables: int
    pictures: int
    characters: int


class OutlineEntry(_M):
    block_id: str
    text: str
    level: int = Field(description="0 = Dokumenttitel bzw. Folientitel, 1.. = Überschriftenebene")
    page: Optional[int] = None


class ListInfo(_M):
    ordered: bool
    marker: Optional[str] = None
    depth: int = 0


BlockType = Literal[
    "title", "heading", "paragraph", "list_item", "table", "picture", "caption", "footnote",
    "page_header", "page_footer", "note", "code", "formula", "checkbox", "toc", "reference",
]


class Block(_M):
    id: str
    type: BlockType
    text: str = ""
    level: Optional[int] = None
    section_path: Optional[List[str]] = Field(None, description="Überschriften, unter denen der Block steht")
    list_info: Optional[ListInfo] = Field(None, alias="list")
    page: Optional[int] = None
    pages: Optional[List[int]] = None
    bbox: Optional[List[float]] = Field(None, description="[links, oben, rechts, unten] in PDF-Punkten, Ursprung oben links")
    slide: Optional[int] = None
    sheet: Optional[str] = None
    cell_range: Optional[str] = None
    table_id: Optional[str] = None
    picture_id: Optional[str] = None


class MergedCell(_M):
    row: int
    col: int
    row_span: int
    col_span: int
    text: str


class Table(_M):
    id: str
    block_id: str
    caption: Optional[str] = None
    num_rows: int
    num_cols: int
    header_rows: int
    header_source: Literal["document", "heuristic", "none"]
    columns: list[str]
    rows: list[list[str]] = Field(description="Datenzeilen ohne Kopfzeilen; verbundene Zellen sind wiederholt")
    merged_cells: list[MergedCell]
    markdown: str
    page: Optional[int] = None
    slide: Optional[int] = None
    sheet: Optional[str] = None
    cell_range: Optional[str] = None
    bbox: Optional[list[float]] = None


class ChartData(_M):
    columns: list[str]
    rows: list[list[str]]


class Picture(_M):
    id: str
    block_id: str
    caption: Optional[str] = None
    classification: Optional[str] = None
    description: Optional[str] = None
    chart_data: Optional[ChartData] = None
    page: Optional[int] = None
    slide: Optional[int] = None
    bbox: Optional[list[float]] = None


class Chunk(_M):
    id: str
    text: str = Field(description="Chunk-Text mit vorangestelltem Überschriftenpfad, bereit fürs Embedding")
    headings: list[str]
    pages: list[int]
    block_ids: list[str]
    token_estimate: int


class Processing(_M):
    engine: str
    engine_version: str
    doc2json_version: str
    status: str
    ocr: Literal["auto", "force", "off"]
    ocr_engine: Optional[str] = None
    duration_ms: int
    warnings: list[str]


class Doc2JsonResult(_M):
    schema_version: str
    source: Source
    metadata: dict[str, str | int] = Field(description="Dokumenteigenschaften wie title, author, created, modified")
    summary: Summary
    outline: list[OutlineEntry]
    blocks: list[Block]
    tables: list[Table]
    pictures: list[Picture]
    markdown: Optional[str] = None
    chunks: Optional[list[Chunk]] = None
    docling: Optional[dict] = Field(None, description="Vollständiges DoclingDocument (nur mit include_docling=true)")
    processing: Processing


def json_schema() -> dict:
    s = Doc2JsonResult.model_json_schema()
    s["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    s["title"] = "doc2json result"
    return s
