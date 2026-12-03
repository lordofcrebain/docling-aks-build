"""Turns a DoclingDocument into the compact doc2json format.

Design goals for the output:
* one flat list of blocks in reading order, each with its heading path, so a
  pipeline can filter or chunk without walking a tree
* tables as plain rows (merged cells repeated) plus a column list, ready for
  pandas, SQL or an LLM prompt
* locations that make sense per format: page and bounding box for PDFs and
  scans, slide for presentations, sheet and cell range for spreadsheets
"""

from __future__ import annotations

from typing import Any

from docling_core.types.doc import (
    ContentLayer,
    DocItemLabel,
    DoclingDocument,
    GroupItem,
    GroupLabel,
    ListItem,
    PictureItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
)

from .detect import Detected

_ALL_LAYERS = {ContentLayer.BODY, ContentLayer.FURNITURE, ContentLayer.NOTES}

_LABEL_TO_TYPE = {
    DocItemLabel.TITLE: "title",
    DocItemLabel.SECTION_HEADER: "heading",
    DocItemLabel.PARAGRAPH: "paragraph",
    DocItemLabel.TEXT: "paragraph",
    DocItemLabel.LIST_ITEM: "list_item",
    DocItemLabel.CAPTION: "caption",
    DocItemLabel.FOOTNOTE: "footnote",
    DocItemLabel.PAGE_HEADER: "page_header",
    DocItemLabel.PAGE_FOOTER: "page_footer",
    DocItemLabel.CODE: "code",
    DocItemLabel.FORMULA: "formula",
    DocItemLabel.CHECKBOX_SELECTED: "checkbox",
    DocItemLabel.CHECKBOX_UNSELECTED: "checkbox",
    DocItemLabel.DOCUMENT_INDEX: "toc",
    DocItemLabel.REFERENCE: "reference",
    DocItemLabel.TABLE: "table",
    DocItemLabel.PICTURE: "picture",
    DocItemLabel.CHART: "picture",
}

_LIST_GROUPS = {GroupLabel.LIST, GroupLabel.ORDERED_LIST}


def normalize(doc: DoclingDocument, detected: Detected) -> dict[str, Any]:
    """Returns blocks, tables, pictures, outline and the self_ref -> block id map."""
    with_bbox = detected.family in ("pdf", "image")
    is_sheet = detected.family == "spreadsheet"
    is_slides = detected.family == "presentation"

    blocks: list[dict] = []
    tables: list[dict] = []
    pictures: list[dict] = []
    outline: list[dict] = []
    ref_to_block: dict[str, str] = {}
    caption_refs: set[str] = set()

    # captions are emitted with their table/picture, not as loose blocks
    for it in list(doc.tables) + list(doc.pictures):
        caption_refs.update(c.cref for c in it.captions)

    path: list[tuple[int, str]] = []  # (level, heading text)

    for item, _ in doc.iterate_items(included_content_layers=_ALL_LAYERS, with_groups=False):
        if item.self_ref in caption_refs:
            continue
        btype = _LABEL_TO_TYPE.get(item.label)
        if btype is None:
            continue
        layer = item.content_layer

        block: dict[str, Any] = {"id": f"b{len(blocks) + 1}", "type": btype}

        if layer == ContentLayer.NOTES:
            block["type"] = "note"
        elif layer == ContentLayer.FURNITURE and btype not in ("page_header", "page_footer"):
            block["type"] = "page_header" if _looks_like_header(item, doc) else "page_footer"

        if isinstance(item, TextItem):
            text = item.text.strip()
            if not text:
                continue
            block["text"] = text

        # heading path: only body headings change it; headings carry the path of their parents
        if layer == ContentLayer.BODY and btype in ("title", "heading"):
            level = 0 if btype == "title" else int(getattr(item, "level", 1) or 1)
            block["level"] = level
            path = [] if btype == "title" else [(lv, t) for lv, t in path if lv < level]
            if path:
                block["section_path"] = [t for _, t in path]
            path.append((level, block["text"]))
            outline.append({"block_id": block["id"], "text": block["text"], "level": level})
        elif layer == ContentLayer.BODY and path:
            block["section_path"] = [t for _, t in path]

        if isinstance(item, ListItem):
            block["list"] = {"ordered": bool(item.enumerated), "marker": item.marker or None, "depth": _list_depth(item, doc)}

        _add_location(block, item, doc, with_bbox, is_sheet, is_slides)

        if isinstance(item, TableItem):
            tab = _table(item, doc, len(tables) + 1, block)
            tables.append(tab)
            block["table_id"] = tab["id"]
            block["text"] = tab["caption"] or f"Tabelle {tab['id']} ({tab['num_rows']}x{tab['num_cols']})"
        elif isinstance(item, PictureItem):
            pic = _picture(item, doc, len(pictures) + 1, block)
            pictures.append(pic)
            block["picture_id"] = pic["id"]
            block["text"] = pic.get("caption") or ""

        if "page" in block and outline and outline[-1]["block_id"] == block["id"]:
            outline[-1]["page"] = block["page"]

        blocks.append(block)
        ref_to_block[item.self_ref] = block["id"]

    return {"blocks": blocks, "tables": tables, "pictures": pictures, "outline": outline, "ref_to_block": ref_to_block}


# ---------------------------------------------------------------- helpers
def _ancestors(item, doc):
    node = item
    while getattr(node, "parent", None) is not None:
        node = node.parent.resolve(doc)
        yield node


def _list_depth(item, doc) -> int:
    return max(0, sum(1 for a in _ancestors(item, doc) if isinstance(a, GroupItem) and a.label in _LIST_GROUPS) - 1)


def _group_name(item, doc, label: GroupLabel) -> str | None:
    for a in _ancestors(item, doc):
        if isinstance(a, GroupItem) and a.label == label:
            return a.name
    return None


def _looks_like_header(item, doc) -> bool:
    if item.label == DocItemLabel.PAGE_HEADER:
        return True
    if item.label == DocItemLabel.PAGE_FOOTER:
        return False
    # Word header/footer text: docling keeps them as furniture in document order (headers first)
    furniture = [t for t in doc.texts if t.content_layer == ContentLayer.FURNITURE]
    return bool(furniture) and furniture[0].self_ref == item.self_ref


def _add_location(block, item, doc, with_bbox, is_sheet, is_slides) -> None:
    prov = getattr(item, "prov", None) or []
    if is_sheet:
        sheet = _group_name(item, doc, GroupLabel.SHEET)
        if sheet:
            block["sheet"] = sheet
        if prov and isinstance(item, TableItem):
            b = prov[0].bbox
            block["cell_range"] = f"{_col(int(b.l))}{int(b.t) + 1}:{_col(int(b.r) - 1)}{int(b.b)}"
        return
    if not prov:
        return
    page = prov[0].page_no
    if is_slides:
        block["slide"] = page
        return
    block["page"] = page
    if with_bbox:
        pg = doc.pages.get(page)
        bb = prov[0].bbox
        if pg is not None and pg.size is not None:
            bb = bb.to_top_left_origin(pg.size.height)
        block["bbox"] = [round(bb.l, 1), round(bb.t, 1), round(bb.r, 1), round(bb.b, 1)]
        if len({p.page_no for p in prov}) > 1:
            block["pages"] = sorted({p.page_no for p in prov})


def _col(idx: int) -> str:
    idx = max(idx, 0)
    s = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def _table(item: TableItem, doc: DoclingDocument, n: int, block: dict) -> dict:
    data = item.data
    grid = [[(c.text or "").strip() for c in row] for row in data.grid]
    header_rows = 0
    for row in data.grid:
        cells = [c for c in row if (c.text or "").strip()]
        if cells and all(c.column_header for c in cells):
            header_rows += 1
        else:
            break
    header_source = "document" if header_rows else "none"
    if not header_rows and len(grid) > 1 and _plausible_header(grid[0]):
        header_rows, header_source = 1, "heuristic"

    if header_rows:
        columns = [" / ".join(dict.fromkeys(grid[r][c] for r in range(header_rows) if grid[r][c])) for c in range(data.num_cols)]
    else:
        columns = []
    merged = [
        {"row": c.start_row_offset_idx, "col": c.start_col_offset_idx, "row_span": c.row_span, "col_span": c.col_span, "text": (c.text or "").strip()}
        for c in data.table_cells
        if (c.row_span or 1) > 1 or (c.col_span or 1) > 1
    ]
    tab = {
        "id": f"t{n}",
        "block_id": block["id"],
        "caption": item.caption_text(doc) or None,
        "num_rows": data.num_rows,
        "num_cols": data.num_cols,
        "header_rows": header_rows,
        "header_source": header_source,
        "columns": columns,
        "rows": grid[header_rows:],
        "merged_cells": merged,
        "markdown": item.export_to_markdown(doc=doc),
    }
    for k in ("page", "slide", "sheet", "cell_range", "bbox"):
        if k in block:
            tab[k] = block[k]
    return tab


def _plausible_header(row: list[str]) -> bool:
    """First row counts as header if every cell is filled, short and mostly non-numeric."""
    if not row or any(not c for c in row):
        return False
    numeric = sum(1 for c in row if c.replace(".", "").replace(",", "").replace("-", "").strip().isdigit())
    return numeric <= len(row) // 3 and all(len(c) <= 60 for c in row) and len(set(row)) == len(row)


def _picture(item: PictureItem, doc: DoclingDocument, n: int, block: dict) -> dict:
    pic: dict[str, Any] = {"id": f"p{n}", "block_id": block["id"]}
    cap = item.caption_text(doc)
    if cap:
        pic["caption"] = cap
    meta = item.model_dump(mode="json").get("meta") or {}
    preds = ((meta.get("classification") or {}).get("predictions")) or []
    if preds:
        pic["classification"] = preds[0].get("class_name")
    desc = (meta.get("description") or {}).get("text") if isinstance(meta.get("description"), dict) else None
    if desc:
        pic["description"] = desc
    chart = (meta.get("tabular_chart") or {}).get("chart_data")
    if chart and chart.get("grid"):
        g = [[(c.get("text") or "").strip() for c in row] for row in chart["grid"]]
        pic["chart_data"] = {"columns": g[0], "rows": g[1:]}
    for k in ("page", "slide", "bbox"):
        if k in block:
            pic[k] = block[k]
    return pic
