"""Protected original and structured evidence views."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import Response
from fastapi.responses import HTMLResponse

from zhrag.store.base import MetadataValue

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_FAILURES = {
    "invalid_text": "原件不是有效的 UTF-8 文本",
    "invalid_document": "文件内容无效或与扩展名不符",
    "parser_failed": "解析器未能读取原件",
    "parser_dependency_missing": "worker 缺少格式解析依赖",
    "docling_models_missing": "worker 缺少本地 Docling 模型配置",
    "docling_conversion_failed": "Docling 转换失败，或原件超出页数限制",
    "pdf_page_limit": "PDF 页数超出限制",
    "pdf_page_dimensions": "PDF 页面尺寸超出限制",
    "office_expansion_limit": "Office 文件解包后超出限制",
    "image_pixel_limit": "图片像素数超出限制",
    "spreadsheet_cell_limit": "工作表行列范围超出限制",
    "paddle_library_disabled": "此知识库未允许向飞桨 AI Studio 发送图片",
    "paddle_credentials": "飞桨凭据缺失或不可用",
    "paddle_submission_unknown": "飞桨提交结果未知。请在账号中查看任务记录",
    "paddle_invalid_result": "飞桨返回的结果格式或地址无法使用",
    "paddle_rejected": "飞桨拒绝了图片",
    "paddle_job_failed": "飞桨任务失败",
    "paddle_daily_budget": "等待每日图片预算",
    "paddle_capacity": "等待图片处理名额",
    "paddle_quota": "等待飞桨额度恢复",
    "paddle_request_failed": "等待重试飞桨查询",
    "empty_document": "没有提取到可发布的内容",
    "parsed_text_too_large": "解析文本超出大小限制",
}


def safe_source_url(value: MetadataValue) -> str | None:
    if not isinstance(value, str) or len(value) > 4_000:
        return None
    if any(ord(char) < 33 for char in value) or "\\" in value:
        return None
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
        ):
            return value
    except ValueError:
        pass
    return None


def _media(path: str) -> str | None:
    return {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(PurePosixPath(path).suffix.lower())


def original_response(path: str, raw: bytes, *, inline: bool = False) -> Response:
    name = PurePosixPath(path).name
    media = _media(path) if inline else None
    mode = "inline" if media else "attachment"
    return Response(
        raw,
        media_type=media or "application/octet-stream",
        headers={
            **_HEADERS,
            "Content-Disposition": f"{mode}; filename*=UTF-8''{quote(name, safe='')}",
        },
    )


def _block(index: int, block: Mapping[str, Any], target: int | None) -> str:
    style = ' class="selected"' if index == target else ""
    return (
        f'<section id="block-{index}"{style}><h2>{escape(block["label"])}</h2>'
        f"<pre>{escape(block['text'])}</pre></section>"
    )


def document_view(
    row: Mapping[str, Any],
    original: str,
    *,
    release: str | None = None,
    chunk: str | None = None,
    excerpt: str = "",
) -> HTMLResponse:
    path = str(row["path"])
    name = escape(path)
    href = escape(original, quote=True)
    result = row.get("parsed_result") or {}
    blocks = result.get("blocks", [])
    target = result.get("positions", {}).get(chunk)
    pages = blocks[target].get("pages", []) if target is not None else []
    position = ""
    if target is not None:
        position = f'<p><a href="#block-{target}">{escape(blocks[target]["label"])}</a></p>'
    elif chunk:
        position = "<p>原件可供复核 · 该引用没有已记录的精确坐标</p>"
        if excerpt:
            position += f"<pre>{escape(excerpt)}</pre>"
    media = _media(path)
    inline_href = escape(
        original + ("&" if urlsplit(original).query else "?") + "inline=1", quote=True
    )
    visual = ""
    if media == "application/pdf":
        page = f"#page={pages[0]}" if pages else ""
        visual = (
            f'<p><a href="{inline_href}{page}">打开 PDF 原件</a></p>'
            f'<iframe title="PDF 原件" src="{inline_href}{page}"></iframe>'
        )
    elif media:
        visual = f'<img alt="原图" src="{inline_href}">'
    warnings = "".join(f"<li>{escape(message)}</li>" for message in result.get("warnings", []))
    error = row.get("error")
    if error:
        warnings += f"<li>{escape(_FAILURES.get(error, error))}</li>"
    remote = row.get("remote_url")
    link_label = "在飞书打开源资料" if row.get("remote_mounts") else "在 GitHub 打开此提交的文件"
    source = f'<p><a href="{escape(remote, quote=True)}">{link_label}</a></p>' if remote else ""
    sections = "".join(_block(index, block, target) for index, block in enumerate(blocks))
    if not sections and row.get("parsed_text"):
        sections = f"<h2>解析文本</h2><pre>{escape(row['parsed_text'])}</pre>"
    revision = str(row.get("revision_id") or row.get("original_sha256") or "")
    version = (
        f"<p>知识库版本 {escape(release)} · 文档修订 {escape(revision)}</p>" if release else ""
    )
    return HTMLResponse(
        f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name}</title><style>
body{{font:16px system-ui;max-width:90ch;margin:2rem auto;padding:0 1rem;color:#182223}}
h1{{overflow-wrap:anywhere}} h2{{font-size:1.15rem}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}}
section{{padding:.5rem 1rem;margin:.5rem 0;border-left:3px solid #d2dfdf}}
section.selected{{background:#e7f5ef;border-color:#197551}}
img,iframe{{max-width:100%}} iframe{{width:100%;height:65vh;border:1px solid #d2dfdf}}
</style><main><h1>{name}</h1>{version}<p><a href="{href}">下载原件</a></p>
{source}{position}{visual}<ul>{warnings}</ul>{sections}</main></html>""",
        headers={
            **_HEADERS,
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'none'; img-src 'self'; frame-src 'self'; "
                "style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
            ),
        },
    )
