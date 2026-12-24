"""Original synthetic libraries for offline identity and access acceptance."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import cast

from fastapi import FastAPI

from zhrag.agent import DocumentAgent
from zhrag.answering import Answerer
from zhrag.identity import IdentityStore
from zhrag.investigation_store import InvestigationStore, fingerprint
from zhrag.postgres import Postgres
from zhrag.retrieval.online import OnlineRetriever, OnlineSettings
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import create_app
from zhrag.store.base import ArmHit, DenseVector, Passage, VectorStore

PUBLIC_LIBRARY = "all-staff"
TEAM_LIBRARY = "team-handbook"
PILOT_PASSWORD = "synthetic-pilot-password"
PILOT_QUESTION = "星桥的备份制度是什么？"
PILOT_CLAUSE = "琥珀-713"
PILOT_ADMIN = "pilot-admin"
PILOT_A = "pilot-a"
PILOT_B = "pilot-b"
PILOT_DOCUMENTS = (
    (PUBLIC_LIBRARY, "备份概览", "星桥公开资料说明各团队维护自己的备份制度。"),
    (
        TEAM_LIBRARY,
        "星桥团队备份制度",
        f"星桥须于每周三 03:17 将增量备份写入 {PILOT_CLAUSE} 保留槽。",
    ),
)


@dataclass
class CapturedInputs:
    vector_operations: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    rerank: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    model: list[str] = field(default_factory=list)


@dataclass
class _SyntheticIndex:
    collection_name: str
    passage: Passage
    captured: CapturedInputs

    dense_dimensions = 2

    def search_dense(self, _vector: DenseVector, *, limit: int) -> list[ArmHit]:
        self.captured.vector_operations.append((self.collection_name, "dense", ()))
        return [ArmHit(self.passage.doc_id, 1.0)]

    def search_sparse(self, _vector: Sequence[tuple[int, float]], *, limit: int) -> list[ArmHit]:
        self.captured.vector_operations.append((self.collection_name, "sparse", ()))
        return [ArmHit(self.passage.doc_id, 1.0)]

    def fetch(self, doc_ids: Sequence[str]) -> list[Passage]:
        self.captured.vector_operations.append((self.collection_name, "fetch", tuple(doc_ids)))
        assert tuple(doc_ids) == (self.passage.doc_id,)
        return [self.passage]


@dataclass
class _Encoders:
    def encode(self, _text: str) -> tuple[float, float]:
        return (1.0, 0.0)

    def encode_query(self, _text: str) -> tuple[tuple[int, float], ...]:
        return ((0, 1.0),)


@dataclass
class _Reranker:
    captured: CapturedInputs

    def score(self, query: str, documents: Sequence[str]) -> tuple[float, ...]:
        self.captured.rerank.append((query, tuple(documents)))
        return (1.0,) * len(documents)


@dataclass
class _Generator:
    captured: CapturedInputs

    profile_fingerprint = fingerprint("identity-pilot-model-1")

    def generate(self, _system: str, user: str) -> str:
        self.captured.model.append(user)
        prompt = json.loads(user)
        if "candidates" not in prompt:
            evidence = prompt["evidence"]
            if evidence and "library" in evidence[0]:
                action = {
                    "answerable": True,
                    "blocks": [{"text": row["text"], "citations": [row["id"]]} for row in evidence],
                }
            else:
                action = self._answer(evidence)
        elif not prompt["candidates"]:
            action = {"action": "search_docs", "query": PILOT_QUESTION}
        elif not prompt["evidence"]:
            action = {"action": "read_passage", "evidence_id": 1}
        elif "演练班组" in prompt["question"] and not prompt.get("supplements"):
            action = {
                "action": "clarify",
                "question": "请补充本次演练的班组。",
                "clarification_preview": [
                    {"label": "演练", "summary": "资料涉及本次演练。", "candidate_ids": [1]}
                ],
            }
        else:
            action = {"action": "answer", "answer": self._answer(prompt["evidence"])}
        if "candidates" in prompt and "intent" not in prompt:
            action["intent"] = "open"
        return json.dumps(action, ensure_ascii=False)

    @staticmethod
    def _answer(evidence: Sequence[dict[str, object]]) -> dict[str, object]:
        return {
            "answerable": bool(evidence),
            "blocks": [{"text": evidence[0]["text"], "citations": [1]}] if evidence else [],
        }


def seed_pilot(database: Postgres) -> dict[str, str]:
    """Initialize a disposable schema once, including a real authenticated grant."""
    identity = IdentityStore(database)
    with database.transaction() as db:
        ids = {row["username"]: row["id"] for row in db.execute("SELECT id, username FROM users")}
    if ids:
        if set(ids) != {PILOT_ADMIN, PILOT_A, PILOT_B}:
            raise ValueError("use the pilot's existing schema or a fresh test schema")
        return ids
    ids = {
        username: identity.create_account(username, PILOT_PASSWORD, admin=username == PILOT_ADMIN)
        for username in (PILOT_ADMIN, PILOT_A, PILOT_B)
    }
    identity.create_library(PUBLIC_LIBRARY, "全员资料库", all_users=True)
    identity.create_library(TEAM_LIBRARY, "团队手册库")
    admin = identity.authenticate(identity.sign_in(PILOT_ADMIN, PILOT_PASSWORD, "pilot-seed-login"))
    assert admin is not None
    identity.set_membership(
        admin,
        ids[PILOT_B],
        TEAM_LIBRARY,
        grant=True,
        request_id="pilot-seed",
        fence=InvestigationStore(database).fence_access,
    )
    identity.sign_out(admin, "pilot-seed-logout")
    return ids


def create_pilot_app(
    database: Postgres,
    origin: str,
    *,
    captured: CapturedInputs | None = None,
) -> FastAPI:
    capture = captured if captured is not None else CapturedInputs()
    generator = _Generator(capture)
    libraries = {}
    for library_id, title, text in PILOT_DOCUMENTS:
        doc_id = f"{library_id}-synthetic"
        passage = Passage(doc_id, text, doc_id, fingerprint(text), 0, {"heading_path": title})
        settings = OnlineSettings(library_id, "synthetic", "synthetic", 2, 1, 1, 10, 1, 1, 1)
        retriever = OnlineRetriever(
            settings,
            _Encoders(),
            _Encoders(),
            cast(VectorStore, _SyntheticIndex(library_id, passage, capture)),
            _Reranker(capture),
        )
        snapshot = fingerprint({"library": library_id, "document": text})
        agent = DocumentAgent(retriever, generator, snapshot)
        libraries[library_id] = LibraryRuntime(retriever, snapshot, {"synthetic-pilot": agent})
    return create_app(
        libraries[PUBLIC_LIBRARY].retriever,
        max_concurrency=4,
        answerer=Answerer(generator),
        shared=SharedService(IdentityStore(database), libraries, origin),
    )
