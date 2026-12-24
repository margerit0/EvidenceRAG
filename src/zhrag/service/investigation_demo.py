"""Deterministic original synthetic backend for the complete restart demo.

No environment file, credentials, provider, network client or real corpus.
The model chooses from the persisted prompt, so process restarts need no hidden
script cursor. This is an interaction demonstration, not a quality evaluation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import cast

from fastapi import FastAPI
from psycopg import connect, sql

from zhrag.agent import AgentSettings, DocumentAgent
from zhrag.identity import IdentityStore
from zhrag.investigation_store import fingerprint
from zhrag.postgres import Postgres
from zhrag.retrieval.online import (
    OnlineRetrievalResult,
    OnlineRetriever,
    OnlineSettings,
    RankedPassage,
    StageTimings,
)
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import create_app
from zhrag.store.base import Passage

DOCUMENTS = (
    (
        "版本准备",
        "【原创合成文档】星桥是虚构系统。升级前须确认当前版本与目标版本。甲版到乙版须先在隔离环境验证兼容性，不能直接操作生产环境。",
    ),
    (
        "回退演练",
        "【原创合成文档】星桥从甲版升级到乙版时，应保存配置快照并演练回退。兼容性检查或回退演练失败时，应暂停升级并补齐验证。本示例不承诺无停机。",
    ),
)
PASSWORDS = (
    ("登录口令", "星桥演示账户用固定口令登录。"),
    ("动态口令", "星桥演示令牌提供一次性动态口令。"),
)
SNAPSHOT = fingerprint({"contract": "synthetic-starbridge-v2", "documents": DOCUMENTS + PASSWORDS})


class DemoRetriever:
    settings = OnlineSettings(
        "synthetic-starbridge-v1", "none", "none", 2, 2, 2, 10, 2, 2, 2, rerank_enabled=False
    )

    def retrieve(self, query: str) -> OnlineRetrievalResult:
        documents = PASSWORDS if query == "星桥 口令" else (DOCUMENTS[int("回退" in query)],)
        rows = []
        for rank, (title, text) in enumerate(documents, 1):
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            passage = Passage(
                f"synthetic-{digest}",
                text,
                f"synthetic-{digest}",
                digest,
                rank - 1,
                {"heading_path": title},
            )
            rows.append(RankedPassage(rank, rank, 1.0, passage))
        return OnlineRetrievalResult(
            query,
            self.settings.profile_name,
            "none",
            "none",
            (),
            (),
            (),
            (),
            tuple(rows),
            StageTimings(0, 0, 0, 0, 0, 0, 0, 0),
        )


class DemoGenerator:
    def __init__(self, delay: float = 2.0):
        self.delay = delay
        self.profile_fingerprint = fingerprint({"contract": "starbridge-model-v2", "delay": delay})

    def generate(self, _system: str, user: str) -> str:
        time.sleep(self.delay)
        prompt = json.loads(user)
        action: dict[str, object]
        evidence, candidates = prompt["evidence"], prompt["candidates"]
        # Two fixed scripts for browser regression, with no external model.
        if prompt["question"] in {"你能做什么", "帮我搜索口令相关内容"}:
            return self._password_demo(prompt)
        if not candidates:
            action = {"action": "search_docs", "query": "星桥 版本准备"}
        elif not evidence:
            action = {"action": "read_passage", "evidence_id": 1}
        elif not prompt.get("supplements"):
            action = {
                "action": "clarify",
                "clarification_preview": [
                    {
                        "label": "版本准备",
                        "summary": "升级取决于当前版本与目标版本。",
                        "candidate_ids": [1],
                    }
                ],
                "question": "请补充星桥集群的当前版本与目标版本（演示可填：甲版升级到乙版）。",
            }
        elif len(candidates) < 2:
            action = {"action": "search_docs", "query": "星桥 回退演练"}
        elif len(evidence) < 2:
            action = {"action": "read_passage", "evidence_id": 2}
        else:
            action = {
                "action": "answer",
                "answer": {
                    "answerable": True,
                    "blocks": [
                        {
                            "text": "星桥从甲版升级到乙版前，应先在隔离环境验证兼容性。",
                            "citations": [1],
                        },
                        {
                            "text": "保存配置快照并演练回退；"
                            "兼容性检查或回退演练失败时暂停升级并补齐验证。示例文档不承诺无停机。",
                            "citations": [2],
                        },
                    ],
                },
            }
        if "intent" not in prompt:
            action["intent"] = "open"
        return json.dumps(action, ensure_ascii=False)

    @staticmethod
    def _password_demo(prompt: dict[str, object]) -> str:
        action: dict[str, object]
        direct = prompt["question"] == "你能做什么"
        if direct and not prompt.get("supplements"):
            action = {
                "intent": "missing_topic",
                "action": "clarify",
                "question": "我可以检索文档、阅读段落并引用证据作答。希望调查什么？",
            }
        elif not prompt["candidates"]:
            action = {
                "intent": "proceed" if direct else "open",
                "action": "search_docs",
                "query": "星桥 口令",
            }
        elif not prompt.get("supplements"):
            action = {
                "action": "clarify",
                "question": "想了解哪种口令？",
                "clarification_preview": [
                    {"label": title, "summary": text, "candidate_ids": [i]}
                    for i, (title, text) in enumerate(PASSWORDS, 1)
                ],
            }
        elif len(cast(list[object], prompt["evidence"])) < len(PASSWORDS):
            action = {
                "action": "read_passage",
                "evidence_id": len(cast(list[object], prompt["evidence"])) + 1,
            }
            if "intent" not in prompt:
                action["intent"] = "proceed"
        else:
            action = {
                "action": "answer",
                "answer": {
                    "answerable": True,
                    "blocks": [
                        {"text": text, "citations": [i]} for i, (_, text) in enumerate(PASSWORDS, 1)
                    ],
                },
            }
        return json.dumps(action, ensure_ascii=False)


DEMO_USERNAME = "demo"
DEMO_PASSWORD = "synthetic-demo-password"
DEMO_LIBRARY = "starbridge"


def demo_database(schema: str) -> Postgres:
    dsn = os.environ.get("ZHRAG_TEST_DATABASE_URL")
    if not dsn or not re.fullmatch(r"zhrag_demo_[a-z0-9_]{1,50}", schema):
        raise ValueError("set ZHRAG_TEST_DATABASE_URL and use a zhrag_demo_ schema")
    with connect(dsn, connect_timeout=3) as db:
        db.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
    database = Postgres(dsn, schema=schema)
    database.migrate()
    return database


def create_demo_app(
    database: Postgres,
    *,
    delay: float = 2.0,
    origin: str = "http://127.0.0.1:8011",
) -> FastAPI:
    identity = IdentityStore(database)
    with database.transaction() as db:
        user = db.execute("SELECT 1 FROM users WHERE username=%s", (DEMO_USERNAME,)).fetchone()
        library = db.execute("SELECT 1 FROM libraries WHERE id=%s", (DEMO_LIBRARY,)).fetchone()
    if user is None:
        identity.create_account(DEMO_USERNAME, DEMO_PASSWORD)
    if library is None:
        identity.create_library(DEMO_LIBRARY, "星桥合成文档", all_users=True)
    retriever = DemoRetriever()
    agent = DocumentAgent(retriever, DemoGenerator(delay), SNAPSHOT, AgentSettings(max_seconds=180))
    return create_app(
        cast(OnlineRetriever, retriever),
        shared=SharedService(
            identity,
            {
                DEMO_LIBRARY: LibraryRuntime(
                    cast(OnlineRetriever, retriever),
                    SNAPSHOT,
                    {
                        "synthetic-demo": agent,
                    },
                )
            },
            origin,
        ),
    )
