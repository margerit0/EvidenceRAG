"""Feishu native snapshots and normalized evidence locations."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from zhrag.directory_parsers import SUPPORTED_SUFFIXES, Block, ParsedFile
from zhrag.feishu_app import FeishuApp, FeishuError, FeishuScope, identifier, mapping, page, records

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

_NATIVE_LIMIT = 8 * 1024**2
_MEDIA_LIMIT = 16 * 1024**2
_DOC_LIMIT = 4000
_CELL_LIMIT = 200_000
_TEXT_TYPES = {
    "page",
    "text",
    "bullet",
    "ordered",
    "code",
    "quote",
    "todo",
    *(f"heading{level}" for level in range(1, 10)),
}


@dataclass(frozen=True, slots=True)
class FeishuOriginal:
    raw: bytes
    format: str | None = None


def _native(data: dict[str, Any], format: str) -> FeishuOriginal:
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > _NATIVE_LIMIT:
        raise FeishuError("feishu_response_limit")
    return FeishuOriginal(raw, format)


def document_revision(app: FeishuApp, scope: FeishuScope, token: str) -> int:
    data = app.get(scope, f"/docx/v1/documents/{token}")
    doc = mapping(data.get("document"))
    revision = doc.get("revision_id")
    if doc.get("document_id") != token or type(revision) is not int or revision < 1:
        raise ValueError("invalid_feishu_revision")
    return revision


def docx(
    app: FeishuApp, scope: FeishuScope, token: str, heartbeat: Callable[[], None]
) -> tuple[int, list[dict[str, Any]]]:
    revision = document_revision(app, scope, token)
    path = f"/docx/v1/documents/{token}/blocks"
    cursors: set[str] = set()
    cursor: str | None = None
    blocks = []
    while True:
        heartbeat()
        data = app.get(
            scope,
            path,
            # Latest is the representation Feishu serves with document read permission.
            document_revision_id=-1,
            page_size=100,
            **({"page_token": cursor} if cursor else {}),
        )
        items, cursor = page(data, "items")
        blocks.extend(items)
        if len(blocks) > _DOC_LIMIT or len(cursors) >= 100:
            raise FeishuError("feishu_response_limit")
        if cursor is None:
            return revision, blocks
        if cursor in cursors:
            raise FeishuError("feishu_cursor_invalid")
        cursors.add(cursor)


def native_document(token: str, revision: int, blocks: list[dict[str, Any]]) -> FeishuOriginal:
    return _native({"document_id": token, "revision": revision, "blocks": blocks}, "feishu_docx")


def attachments(blocks: list[dict[str, Any]]) -> Iterator[tuple[str, str, str, bool]]:
    for block in blocks:
        for kind in ("image", "file"):
            if kind not in block:
                continue
            media = mapping(block[kind])
            token = identifier(media.get("token"))
            name = media.get("name") or f"图片-{identifier(block.get('block_id'))}"
            if not isinstance(name, str):
                raise ValueError("invalid_feishu_media")
            yield identifier(block.get("block_id")), token, name, kind == "image"


def media(
    app: FeishuApp,
    scope: FeishuScope,
    parent: str,
    token: str,
    name: str,
    *,
    image: bool,
) -> tuple[str, FeishuOriginal | None]:
    if not image and PurePosixPath(name).suffix.lower() not in SUPPORTED_SUFFIXES:
        return name, None
    raw = app.download(scope, token, parent=parent, limit=_MEDIA_LIMIT)
    if image:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            name += ".png"
        elif raw.startswith(b"\xff\xd8\xff"):
            name += ".jpg"
        else:
            return name, None
    return name, FeishuOriginal(raw)


def _column(index: int) -> str:
    letters = []
    while index:
        index, offset = divmod(index - 1, 26)
        letters.append(chr(65 + offset))
    return "".join(reversed(letters))


def sheet(
    app: FeishuApp, scope: FeishuScope, token: str, heartbeat: Callable[[], None]
) -> FeishuOriginal:
    path = f"/sheets/v3/spreadsheets/{token}/sheets/query"
    sheets = records(app.get(scope, path).get("sheets"))
    captures = []
    ids = set()
    total_cells = 0
    revision = None
    for tab in sheets:
        sheet_id = identifier(tab.get("sheet_id"))
        title = tab.get("title")
        grid = mapping(tab.get("grid_properties"))
        rows, columns = grid.get("row_count"), grid.get("column_count")
        if (
            sheet_id in ids
            or not isinstance(title, str)
            or type(rows) is not int
            or type(columns) is not int
            or not rows > 0
            or not 0 < columns <= 256
        ):
            raise ValueError("invalid_feishu_sheet")
        total_cells += rows * columns
        if total_cells > _CELL_LIMIT:
            raise FeishuError("spreadsheet_cell_limit")
        ids.add(sheet_id)
        ranges = []
        for start in range(1, rows + 1, 200):
            heartbeat()
            selected = f"{sheet_id}!A{start}:{_column(columns)}{min(rows, start + 199)}"
            data = app.get(
                scope,
                f"/sheets/v2/spreadsheets/{token}/values/{quote(selected, safe='!:')}",
                valueRenderOption="FormattedValue",
                dateTimeRenderOption="FormattedString",
            )
            values = mapping(data.get("valueRange"))
            read_revision = values.get("revision", data.get("revision"))
            if type(read_revision) is not int or read_revision < 0:
                raise ValueError("invalid_feishu_revision")
            if revision is not None and revision != read_revision:
                raise FeishuError("feishu_inventory_changed")
            revision = read_revision
            if values.get("range") not in {None, "", selected}:
                raise ValueError("invalid_feishu_range")
            cells = values.get("values") or []
            if not isinstance(cells, list) or len(cells) > min(200, rows - start + 1):
                raise ValueError("invalid_feishu_cells")
            if any(
                not isinstance(cells_row, list) or len(cells_row) > columns for cells_row in cells
            ):
                raise ValueError("invalid_feishu_cells")
            ranges.append({"range": selected, "start": start, "values": cells})
        captures.append({"sheet_id": sheet_id, "title": title, "ranges": ranges})
    heartbeat()
    if records(app.get(scope, path).get("sheets")) != sheets:
        raise FeishuError("feishu_inventory_changed")
    return _native(
        {"spreadsheet_id": token, "revision": revision, "sheets": captures}, "feishu_sheet"
    )


def _rich(value: Any) -> str:
    parts = []
    for element in records(mapping(value).get("elements", [])):
        for kind in ("text_run", "equation", "mention_doc", "mention_user"):
            if kind in element:
                part = mapping(element[kind])
                content = part.get("content") or part.get("title") or part.get("name")
                if isinstance(content, str):
                    parts.append(content)
    return "".join(parts).strip()


def _body(data: dict[str, Any]) -> ParsedFile:
    items = records(data.get("blocks"))
    by_id = {identifier(item.get("block_id")): item for item in items}
    if len(by_id) != len(items):
        raise ValueError("duplicate_feishu_block")
    visited: set[str] = set()
    output: list[Block] = []
    headings: list[tuple[int, str]] = []
    warnings: list[str] = []

    def visit(block_id: str, depth: int, *, show: bool = True) -> str:
        if block_id in visited or block_id not in by_id or depth > 64:
            raise ValueError("invalid_feishu_block_tree")
        visited.add(block_id)
        block = by_id[block_id]
        children = [identifier(child) for child in (block.get("children") or [])]
        kind = next((kind for kind in _TEXT_TYPES if kind in block), "")
        text = _rich(block[kind]) if kind else ""
        label = f"飞书块 {block_id}"
        if kind == "page" or kind.startswith("heading"):
            level = 0 if kind == "page" else int(kind.removeprefix("heading"))
            if text and show:
                headings[:] = [(n, title) for n, title in headings if n < level]
                headings.append((level, text))
        if "table" in block:
            table = mapping(block["table"])
            props = mapping(table.get("property"))
            width, height = props.get("column_size"), props.get("row_size")
            cells = [identifier(cell) for cell in (table.get("cells") or children)]
            if (
                type(width) is not int
                or type(height) is not int
                or width < 1
                or height < 1
                or len(cells) != width * height
            ):
                raise ValueError("invalid_feishu_table")
            values = [visit(cell, depth + 1, show=False).replace("\n", " ") for cell in cells]
            for offset in range(0, len(cells), width):
                row = " | ".join(values[offset : offset + width])
                if show and any(values[offset : offset + width]):
                    output.append(Block(f"飞书表格 {block_id} · 第 {offset // width + 1} 行", row))
            return "\n".join(values)
        if show and text:
            output.append(Block(" / ".join([*(title for _, title in headings), label]), text))
        if (
            not kind
            and not children
            and not any(name in block for name in ("table_cell", "image", "file", "divider"))
        ):
            warnings.append(f"块 {block_id} 的类型 {block.get('block_type', '?')} 未解析")
        nested = [visit(child, depth + 1, show=show) for child in children]
        return "\n".join(value for value in (text, *nested) if value)

    visit(identifier(data.get("document_id")), 0)
    if visited != by_id.keys():
        raise ValueError("incomplete_feishu_blocks")
    if not output:
        output.append(Block("飞书正文", "此文档没有可索引的正文。"))
    return ParsedFile("feishu-docx-blocks-v1", tuple(output), tuple(warnings))


def _cell(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _grid(data: dict[str, Any]) -> ParsedFile:
    output = []
    for tab in records(data.get("sheets")):
        for area in records(tab.get("ranges")):
            for row_num, row in enumerate(area["values"], area["start"]):
                if not isinstance(row, list):
                    raise ValueError("invalid_feishu_cells")
                cells = [
                    f"{_column(col)}{row_num}={_cell(value)}"
                    for col, value in enumerate(row, 1)
                    if value is not None and value != ""
                ]
                if cells:
                    output.append(
                        Block(
                            f"{tab['title']} · {tab['sheet_id']}!"
                            f"A{row_num}:{_column(len(row))}{row_num}",
                            " | ".join(cells),
                        )
                    )
    if not output:
        output.append(Block("飞书工作表", "此电子表格没有可索引的单元格。"))
    return ParsedFile("feishu-sheet-ranges-v1", tuple(output))


def parse_feishu(format: str, raw: bytes) -> ParsedFile:
    data = mapping(json.loads(raw))
    return _body(data) if format == "feishu_docx" else _grid(data)
