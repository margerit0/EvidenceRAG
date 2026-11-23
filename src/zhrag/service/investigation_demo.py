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
SNAPSHOT = fingerprint({"contract": "synthetic-starbridge-v1", "documents": DOCUMENTS})


class DemoRetriever:
    settings = OnlineSettings(
        "synthetic-starbridge-v1", "none", "none", 2, 2, 2, 10, 2, 2, 2, rerank_enabled=False
    )

    def retrieve(self, query: str) -> OnlineRetrievalResult:
        index = 1 if "回退" in query else 0
        title, text = DOCUMENTS[index]
        passage = Passage(
            f"synthetic-{index}",
            text,
            f"synthetic-{index}",
            hashlib.sha256(text.encode("utf-8")).hexdigest(),
            index,
            {"heading_path": title},
        )
        return OnlineRetrievalResult(
            query,
            self.settings.profile_name,
            "none",
            "none",
            (),
            (),
            (),
            (),
            (RankedPassage(1, 1, 1.0, passage),),
            StageTimings(0, 0, 0, 0, 0, 0, 0, 0),
        )


class DemoGenerator:
    def __init__(self, delay: float = 2.0):
        self.delay = delay
        self.profile_fingerprint = fingerprint({"contract": "starbridge-model-v1", "delay": delay})

    def generate(self, _system: str, user: str) -> str:
        time.sleep(self.delay)
        prompt = json.loads(user)
        action: dict[str, object]
        evidence, candidates = prompt["evidence"], prompt["candidates"]
        if not candidates:
            action = {"action": "search_docs", "query": "星桥 版本准备"}
        elif not evidence:
            action = {"action": "read_passage", "evidence_id": 1}
        elif "用户补充：" not in prompt["question"]:
            action = {
                "action": "clarify",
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
