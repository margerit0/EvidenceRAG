"""M2 contracts using generated documents and an offline AI Studio response."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.request import Request

import pytest

from zhrag.directory_ingestion import DirectoryIngestion, UploadFile
from zhrag.directory_parsers import parse_local
from zhrag.identity import IdentityStore
from zhrag.io_utils import seal_binary, staged_binary
from zhrag.library_imports import ImportErrorResponse
from zhrag.library_releases import ReleaseRegistry
from zhrag.paddle_ocr import PaddleOCR

if TYPE_CHECKING:
    from zhrag.postgres import Postgres


def test_xlsx_preserves_references_and_cached_value_semantics() -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "差旅标准"
    sheet.merge_cells("B1:E1")
    sheet["B1"] = "华北差旅（元）"
    for col, title in zip("BCDE", ("城市", "报销限额", "比例", "生效日期"), strict=True):
        sheet[f"{col}2"] = title
    sheet["B3"], sheet["C3"], sheet["D3"], sheet["E3"] = "北岸", 528, 0.125, datetime(2026, 11, 25)
    sheet["D3"].number_format = "0.0%"
    sheet["C4"] = "=C3*2"
    sheet["B5"] = "隐藏行"
    sheet.row_dimensions[5].hidden = True
    sheet["H3"] = "隐藏列"
    sheet.column_dimensions["H"].hidden = True
    west = workbook.create_sheet("华西")
    west.append(["城市", "报销限额（元）"])
    west.append(["西岸", 619])
    workbook.create_sheet("隐藏表").sheet_state = "hidden"
    data = BytesIO()
    workbook.save(data)

    result = parse_local(".xlsx", data.getvalue())
    blocks = {block.label: block.text for block in result.blocks}
    assert "华北差旅（元） / 报销限额 528" in blocks["差旅标准!B3:E3"]
    assert "12.5%" in blocks["差旅标准!B3:E3"]
    assert "2026-11-25" in blocks["差旅标准!B3:E3"]
    assert "公式结果未知（无缓存）" in blocks["差旅标准!C4:C4"]
    assert "报销限额（元） 619" in blocks["华西!A2:B2"]
    assert all("隐藏" not in text for text in blocks.values())
    assert len(result.warnings) == 2


def test_docx_keeps_heading_order_and_table_location() -> None:
    docx = pytest.importorskip("docx")
    pytest.importorskip("docling")
    document = docx.Document()
    for region, amount in [("北岸", "528 元"), ("南岸", "619 元")]:
        document.add_heading(region, level=1)
        table = document.add_table(rows=2, cols=2)
        for cell, text in zip(table._cells, ["条目", "金额", "报销限额", amount], strict=True):
            cell.text = text
    data = BytesIO()
    document.save(data)
    result = parse_local(".docx", data.getvalue())
    tables = [block for block in result.blocks if "表格" in block.label]
    assert [block.label for block in tables] == ["北岸 / 表格 1", "南岸 / 表格 2"]
    assert "报销限额" in tables[1].text and "619 元" in tables[1].text


def _native_pdf(text: str, drawing: str = "") -> bytes:
    commands = f"BT /F1 20 Tf 60 720 Td ({text}) Tj ET\n{drawing}".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(commands), commands),
    ]
    body = BytesIO(b"%PDF-1.4\n")
    body.seek(0, 2)
    offsets = [0]
    for number, item in enumerate(objects, 1):
        offsets.append(body.tell())
        body.write(b"%d 0 obj\n%s\nendobj\n" % (number, item))
    xref = body.tell()
    body.write(b"xref\n0 %d\n0000000000 65535 f \n" % len(offsets))
    for offset in offsets[1:]:
        body.write(b"%010d 00000 n \n" % offset)
    footer = b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF"
    body.write(footer % (len(offsets), xref))
    return body.getvalue()


def test_local_pdf_native_scanned_and_mixed() -> None:
    if not os.environ.get("ZHRAG_DOCLING_MODELS"):
        pytest.skip("set ZHRAG_DOCLING_MODELS to local model assets")
    pdfium = pytest.importorskip("pypdfium2")
    image = pytest.importorskip("PIL.Image")
    draw = pytest.importorskip("PIL.ImageDraw")
    font = pytest.importorskip("PIL.ImageFont")
    font_path = os.environ.get("ZHRAG_TEST_CJK_FONT", "C:/Windows/Fonts/simsun.ttc")
    if not Path(font_path).is_file():
        pytest.skip("set ZHRAG_TEST_CJK_FONT to a local CJK font file")
    picture = image.new("RGB", (1000, 600), "white")
    draw.Draw(picture).text(
        (80, 130), "北岸报销限额：528元", fill="black", font=font.truetype(font_path, 64)
    )
    scan = BytesIO()
    picture.save(scan, format="PDF", resolution=110)
    native = _native_pdf("Synthetic Travel Policy: amber ceiling 619 CNY")
    native_result = parse_local(".pdf", native)
    assert any("619 CNY" in block.text and block.pages == (1,) for block in native_result.blocks)
    scan_result = parse_local(".pdf", scan.getvalue())
    assert any("528元" in block.text.replace(" ", "") for block in scan_result.blocks)
    with (
        pdfium.PdfDocument.new() as mixed,
        pdfium.PdfDocument(native) as text_pdf,
        pdfium.PdfDocument(scan.getvalue()) as scan_pdf,
    ):
        mixed.import_pages(text_pdf)
        mixed.import_pages(scan_pdf)
        output = BytesIO()
        mixed.save(output)
    parsed = parse_local(".pdf", output.getvalue())
    assert sum("619 CNY" in block.text for block in parsed.blocks) == 1
    assert any(
        "528元" in block.text.replace(" ", "") and block.pages == (2,) for block in parsed.blocks
    )
    assert all(block.regions for block in parsed.blocks if block.pages)
    assert not parsed.warnings


def _table_drawing(first: int) -> str:
    drawing = ["1 w"]
    for y in range(510, 691, 30):
        drawing.append(f"60 {y} m 500 {y} l S")
    for x in (60, 260, 500):
        drawing.append(f"{x} 510 m {x} 690 l S")
    rows = [("Region", "Limit CNY")] + [
        (f"District {number}", str(number * 11)) for number in range(first, first + 5)
    ]
    for index, (region, limit) in enumerate(rows):
        y = 670 - 30 * index
        drawing.extend(
            [f"BT /F1 12 Tf 74 {y} Td ({region}) Tj ET", f"BT /F1 12 Tf 274 {y} Td ({limit}) Tj ET"]
        )
    return "\n".join(drawing)


def test_pdf_table_rows_keep_page_and_repeated_header() -> None:
    if not os.environ.get("ZHRAG_DOCLING_MODELS"):
        pytest.skip("set ZHRAG_DOCLING_MODELS to local model assets")
    pdfium = pytest.importorskip("pypdfium2")
    with pdfium.PdfDocument.new() as combined:
        for offset in (10, 15):
            with pdfium.PdfDocument(
                _native_pdf("Synthetic travel allowances", _table_drawing(offset))
            ) as page:
                combined.import_pages(page)
        output = BytesIO()
        combined.save(output)
    parsed = parse_local(".pdf", output.getvalue())
    tables = [block for block in parsed.blocks if "表格" in block.label]
    assert any(
        "Limit CNY" in block.text and "District 10" in block.text and block.pages == (1,)
        for block in tables
    ), parsed.blocks
    assert any(
        "Limit CNY" in block.text and "District 15" in block.text and block.pages == (2,)
        for block in tables
    ), parsed.blocks


class _OfflinePaddle(PaddleOCR):
    def __init__(self, responses: list[object]):
        super().__init__("synthetic-token")
        self.requests: list[Request] = []
        self.responses = iter(responses)

    def _read(self, request: Request, *, submitting: bool = False) -> bytes:
        self.requests.append(request)
        return json.dumps(next(self.responses), ensure_ascii=False).encode()


def test_paddle_async_offline_contract() -> None:
    client = _OfflinePaddle(
        [
            {"data": {"jobId": "offline-job"}},
            {"data": {"state": "running"}},
            {
                "data": {
                    "state": "done",
                    "resultUrl": {"jsonUrl": "https://example.bcebos.com/result"},
                }
            },
            {
                "result": {
                    "layoutParsingResults": [
                        {
                            "markdown": {"text": "通知：11月25日不报销，限额528元。"},
                            "prunedResult": {
                                "parsing_res_list": [{"block_bbox": [10, 20, 60, 40]}]
                            },
                        },
                    ]
                }
            },
            {"data": {}},
        ]
    )
    job = client.submit(".jpeg", b"synthetic-image")
    assert job == "offline-job"
    assert client.poll(job) is None
    result = client.poll(job)
    assert result is not None
    assert "不报销" in result.blocks[0].text
    assert result.blocks[0].regions == ({"page": 1, "bbox": [10, 20, 60, 40]},)
    assert client.requests[0].get_method() == "POST"
    assert b'filename="original.jpeg"' in (client.requests[0].data or b"")
    assert client.requests[1].get_header("Authorization") == "bearer synthetic-token"
    assert client.requests[3].get_header("Authorization") is None
    with pytest.raises(ImportErrorResponse, match="paddle_submission_unknown"):
        client.submit(".png", b"synthetic-image")
    quota = _OfflinePaddle([{"errorCode": 429, "errorMsg": "synthetic rate limit"}])
    with pytest.raises(ImportErrorResponse, match="paddle_quota"):
        quota.submit(".png", b"synthetic-image")


def test_paddle_queue_preserves_job_and_budget_across_restart(
    pg_database: Postgres, tmp_path: Path
) -> None:
    image = pytest.importorskip("PIL.Image")
    identity = IdentityStore(pg_database)
    identity.create_library("synthetic", "合成图片", all_users=True)
    identity.create_account("ocr-admin", "synthetic-password", admin=True)
    token = identity.sign_in("ocr-admin", "synthetic-password", "offline-ocr")
    assert token
    actor = identity.authenticate(token)
    assert actor
    originals = tmp_path / "originals"
    registry = ReleaseRegistry(pg_database)
    provider = _OfflinePaddle([{"data": {"jobId": "resumable"}}])
    options = {"paddle_libraries": frozenset({"synthetic"}), "paddle_budget": 1}
    worker = DirectoryIngestion(registry, originals, paddle=provider, **options)
    library, source, batch = "synthetic", "a" * 32, "b" * 32
    worker.create_source(actor, library, source, "测试图片")
    files = []
    for suffix, fmt in [(".png", "PNG"), (".jpeg", "JPEG")]:
        stream = BytesIO()
        image.new("RGB", (8, 8), "white").save(stream, fmt)
        raw = stream.getvalue()
        files.append((UploadFile.normalize(f"通知{suffix}", len(raw)), raw))
    worker.create_batch(actor, library, batch, source, [item for item, _ in files])
    for index, (_, raw) in enumerate(files):
        with staged_binary(originals) as (path, out):
            out.write(raw)
            seal_binary(out)
            worker.accept_upload(
                actor, library, batch, index, staged=path, digest=hashlib.sha256(raw).hexdigest()
            )
    assert worker.process_next()
    assert provider.requests[0].get_method() == "POST"
    resumed = _OfflinePaddle(
        [
            {
                "data": {
                    "state": "done",
                    "resultUrl": {"jsonUrl": "https://example.bcebos.com/result"},
                }
            },
            {
                "result": {
                    "layoutParsingResults": [{"markdown": {"text": "上限 528 元，逾期不报销。"}}]
                }
            },
        ]
    )
    worker = DirectoryIngestion(registry, originals, paddle=resumed, **options)
    with pg_database.transaction() as db:
        db.execute("UPDATE directory_files SET next_attempt='epoch'")
    assert worker.process_next()
    assert resumed.requests[0].get_method() == "GET"
    assert "resumable" in resumed.requests[0].full_url
    assert worker.process_next()
    assert worker.status(actor, library, batch)["files"][1]["error"] == "paddle_daily_budget"
    assert "528 元" in worker.preview(actor, library, batch, 0)
    with pg_database.transaction() as db:
        db.execute("DELETE FROM directory_ocr_budget")
        db.execute("UPDATE directory_files SET next_attempt='epoch'")
    unknown = _OfflinePaddle([{"data": {}}])
    worker = DirectoryIngestion(registry, originals, paddle=unknown, **options)
    assert worker.process_next()
    assert worker.status(actor, library, batch)["files"][1]["error"] == "paddle_submission_unknown"
    worker.retry(actor, library, batch)
    assert not worker.process_next()
