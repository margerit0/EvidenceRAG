"""Local parsers and evidence positions for directory uploads."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import cache
from importlib import import_module
from importlib.metadata import version
from io import BytesIO
from itertools import groupby
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from zhrag.library_imports import ImportErrorResponse

TEXT_SUFFIXES = {".md", ".txt"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
SUPPORTED_SUFFIXES = TEXT_SUFFIXES | IMAGE_SUFFIXES | {".pdf", ".docx", ".xlsx"}


@dataclass(frozen=True, slots=True)
class Block:
    label: str
    text: str
    pages: tuple[int, ...] = ()
    regions: tuple[dict[str, Any], ...] = ()
    indexed: bool = True


@dataclass(frozen=True, slots=True)
class ParsedFile:
    parser: str
    blocks: tuple[Block, ...]
    warnings: tuple[str, ...] = ()


def _check_office(raw: bytes) -> None:
    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > 4000 or sum(member.file_size for member in members) > 64 * 1024**2:
                raise ImportErrorResponse("office_expansion_limit")
    except BadZipFile:
        raise ImportErrorResponse("invalid_document") from None


def validate_image(suffix: str, raw: bytes) -> None:
    image = import_module("PIL.Image")
    expected = "PNG" if suffix == ".png" else "JPEG"
    with image.open(BytesIO(raw), formats=[expected]) as picture:
        if picture.width * picture.height > 16_000_000:
            raise ImportErrorResponse("image_pixel_limit")
        picture.verify()


def parse_local(suffix: str, raw: bytes) -> ParsedFile:
    if suffix in {".docx", ".xlsx"}:
        _check_office(raw)
    try:
        return _spreadsheet(raw) if suffix == ".xlsx" else _docling(suffix, raw)
    except (ImportErrorResponse, ModuleNotFoundError):
        raise
    except Exception:
        raise ImportErrorResponse("parser_failed") from None


@cache
def _converter(artifacts: Path | None) -> Any:
    types = import_module("docling.datamodel.base_models")
    options = import_module("docling.datamodel.pipeline_options")
    api = import_module("docling.document_converter")
    backend = import_module("docling.backend.pypdfium2_backend")
    accelerator = import_module("docling.datamodel.accelerator_options")
    pdf = options.PdfPipelineOptions(
        artifacts_path=artifacts,
        document_timeout=180,
        enable_remote_services=False,
        accelerator_options=accelerator.AcceleratorOptions(num_threads=2, device="cpu"),
        ocr_batch_size=1,
        layout_batch_size=1,
        table_batch_size=1,
        ocr_options=options.RapidOcrOptions(lang=["ch"], backend="onnxruntime"),
    )
    return api.DocumentConverter(
        allowed_formats=[types.InputFormat.PDF, types.InputFormat.DOCX],
        format_options={
            types.InputFormat.PDF: api.PdfFormatOption(
                pipeline_options=pdf, backend=backend.PyPdfiumDocumentBackend
            )
        },
    )


def _docling(suffix: str, raw: bytes) -> ParsedFile:
    types = import_module("docling.datamodel.base_models")
    models = os.environ.get("ZHRAG_DOCLING_MODELS")
    pages = 0
    if suffix == ".pdf":
        if not models:
            raise ImportErrorResponse("docling_models_missing")
        pages = _pdf_pages(raw)
    result = _converter(Path(models) if models else None).convert(
        types.DocumentStream(name=f"original{suffix}", stream=BytesIO(raw)),
        max_num_pages=100,
        max_file_size=16 * 1024**2,
        raises_on_error=False,
    )
    if result.status.value not in {"success", "partial_success"}:
        raise ImportErrorResponse("docling_conversion_failed")
    document = result.document
    blocks, covered = _docling_blocks(document, pdf=suffix == ".pdf")
    warnings = [
        f"第 {page} 页没有提取到可用文字，需复核"
        for page in sorted(set(range(1, pages + 1)) - covered)
    ]
    if result.status.value == "partial_success":
        warnings.append("Docling 部分解析失败，请对照原件复核")
    rapid = f"/pdfium/rapidocr-{version('rapidocr')}-ch" if suffix == ".pdf" else ""
    return ParsedFile(f"docling-{version('docling')}{rapid}", tuple(blocks), tuple(warnings))


def _pdf_pages(raw: bytes) -> int:
    pdfium = import_module("pypdfium2")
    with pdfium.PdfDocument(raw) as document:
        count = len(document)
        if not 1 <= count <= 100:
            raise ImportErrorResponse("pdf_page_limit")
        for index in range(count):
            width, height = document.get_page_size(index)
            if not (0 < width <= 2500 and 0 < height <= 2500):
                raise ImportErrorResponse("pdf_page_dimensions")
        return count


def _docling_blocks(document: Any, *, pdf: bool) -> tuple[list[Block], set[int]]:
    headings: list[tuple[int, str]] = []
    blocks = []
    covered: set[int] = set()
    paragraph = table = 0
    for item, _ in document.iterate_items():
        kind = item.label.value
        if kind == "table":
            table += 1
            text = item.export_to_markdown(doc=document).strip()
            section = f"表格 {table}"
        else:
            text = str(getattr(item, "text", "")).strip()
            if not text:
                continue
            if kind in {"title", "section_header"}:
                level = getattr(item, "level", 0)
                headings = [(n, value) for n, value in headings if n < level]
                headings.append((level, text))
            paragraph += 1
            section = f"段落 {paragraph}"
        if not text:
            continue
        regions = tuple({"page": p.page_no, **p.bbox.model_dump(mode="json")} for p in item.prov)
        pages = tuple(sorted({p.page_no for p in item.prov}))
        covered.update(pages)
        label = " / ".join([*(heading for _, heading in headings), section])
        if pdf:
            label = "第 " + "、".join(map(str, pages)) + " 页" if pages else "页码待复核"
            if kind == "table":
                label += f" · 表格 {table}"
        blocks.append(Block(label, text, pages, regions))
    return blocks, covered


def _cell_text(cell: Any, cached: Any) -> str:
    value = cell.value
    if cell.data_type == "f":
        value = cached.value
        if value is None:
            return "公式结果未知（无缓存）"
    if value is None:
        return ""
    if cell.is_date and hasattr(value, "isoformat"):
        if hasattr(value, "date") and not re.search(r"h|s", cell.number_format, re.I):
            return str(value.date().isoformat())
        return str(value.isoformat())
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and "%" in cell.number_format
    ):
        places = re.search(r"\.(0+)%", cell.number_format)
        return f"{value:.{len(places[1]) if places else 0}%}"
    return str(value)


def _spreadsheet(raw: bytes) -> ParsedFile:
    api = import_module("openpyxl")
    blocks = []
    warnings = []
    with BytesIO(raw) as workbook, BytesIO(raw) as values:
        formulas = api.load_workbook(workbook, keep_links=False)
        cached = api.load_workbook(values, data_only=True, keep_links=False)
        try:
            for sheet in formulas.worksheets:
                if sheet.sheet_state != "visible":
                    warnings.append(f"跳过隐藏工作表 {sheet.title}")
                    continue
                rows, skipped = _sheet_rows(sheet, cached[sheet.title])
                if skipped:
                    warnings.append(f"{sheet.title} 跳过隐藏行或列")
                for occupied, region in groupby(rows, key=lambda row: bool(row[1])):
                    if occupied:
                        blocks.extend(_sheet_blocks(sheet.title, list(region)))
        finally:
            formulas.close()
            cached.close()
    return ParsedFile(f"openpyxl-{version('openpyxl')}", tuple(blocks), tuple(warnings))


type SheetRow = tuple[int, dict[int, tuple[Any, str]]]


def _sheet_blocks(name: str, rows: list[SheetRow]) -> list[Block]:
    get_letter = import_module("openpyxl.utils").get_column_letter
    blocks = []
    headers: dict[int, list[str]] = {}
    data_start = next(
        (
            index
            for index, (_, cells) in enumerate(rows)
            if any(cell.data_type != "s" for cell, _ in cells.values())
        ),
        0,
    )
    for index, (row, cells) in enumerate(rows):
        header = index < data_start
        values = []
        for column, (_, value) in cells.items():
            labels = headers.setdefault(column, [])
            if header and value not in labels:
                labels.append(value)
            context = "" if header else " / ".join(labels)
            coordinate = f"{get_letter(column)}{row}"
            values.append(" ".join(part for part in (coordinate, context, value) if part))
        first, last = get_letter(min(cells)), get_letter(max(cells))
        blocks.append(
            Block(f"{name}!{first}{row}:{last}{row}", " | ".join(values), indexed=not header)
        )
    return blocks


def _sheet_rows(sheet: Any, cached: Any) -> tuple[list[SheetRow], bool]:
    if sheet.max_row * sheet.max_column > 100_000:
        raise ImportErrorResponse("spreadsheet_cell_limit")
    visible = set(range(1, sheet.max_column + 1))
    for dimension in sheet.column_dimensions.values():
        if dimension.hidden:
            visible.difference_update(range(dimension.min, dimension.max + 1))
    merged = {}
    for area in sheet.merged_cells.ranges:
        cell = sheet.cell(area.min_row, area.min_col)
        if area.min_col in visible and not sheet.row_dimensions[area.min_row].hidden:
            for coordinate in area.cells:
                merged[coordinate] = cell
    rows = []
    for row in range(1, sheet.max_row + 1):
        if sheet.row_dimensions[row].hidden:
            continue
        cells = {}
        for column in sorted(visible):
            cell = merged.get((row, column)) or sheet.cell(row, column)
            text = _cell_text(cell, cached.cell(cell.row, cell.column))
            if text.strip():
                cells[column] = cell, text
        rows.append((row, cells))
    return rows, len(visible) != sheet.max_column or len(rows) != sheet.max_row
