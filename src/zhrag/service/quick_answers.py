"""Private quick-answer turns, release-bound originals and answer feedback."""

from __future__ import annotations

import re
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from psycopg.types.json import Json, Jsonb
from pydantic import BaseModel, ConfigDict

from zhrag.identity import AuditEvent, Principal, require_library, require_session
from zhrag.postgres import DatabaseSession, Postgres
from zhrag.service.access import SharedService, correlation, principal
from zhrag.service.document_view import document_view, original_response

type Feedback = Literal["incorrect_answer", "unsupported_citation"]
type TurnHistory = tuple[tuple[str, str], ...]

# Discourse cues only. A short query or a shared topic word alone is not a
# reason to import previous answers into a new search.
_REFERENCE = re.compile(
    r"(?<!其)它|上述|上面提到|刚才|前者|后者|两者|这两|其中的"
    r"|[这那](?:个|些|种|样|一步|一项|部分|件事)|(?:上|前)一[条轮个步]"
    r"|^第[一二三四五六七八九\d]+(?:个(?!月)|种|项|条|步)"
    r"|\b(?:it|its|they|them|those|these)\b"
)
_QUESTION_START = r"(?:怎么|如何|为什么|有何|有什么|有哪些|需要|能否|可以|多久|多少|何时|谁来)"
_CONTINUATION = re.compile(
    rf"^(?:那么?|然后|接下来|再|还)[，, ]*{_QUESTION_START}"
    r"|^(?:请)?(?:再说|再解释|继续|详细说|展开说|举个例|说得|简单点|然后呢|还有呢)"
    r"|^换个.{0,6}(?:解释|说法|例子)"
    r"|也(?:可以|能|一样|适用|支持)[吗么]?$"
    r"|^(?:两个|几种).{0,6}(?:有什么区别|有何区别|哪个更好)$"
    r"|^(?i:what about|how about|and then|explain further)\b"
)
_ELLIPSIS = re.compile(rf"{_QUESTION_START}[\u4e00-\u9fff]{{0,3}}[呢吗]?|[\w.+-]{{1,5}}呢|(?i:why)")


def _needs_history(question: str) -> bool:
    text = question.strip().rstrip("。！？?!.")
    return bool(_REFERENCE.search(text) or _CONTINUATION.search(text) or _ELLIPSIS.fullmatch(text))


def relevant_history(query: str, history: TurnHistory) -> TurnHistory:
    """Keep the latest chain of follow-ups, including its initial question."""
    start = len(history)
    while start and _needs_history(query):
        start -= 1
        query = history[start][0]
    return history[start:]


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Feedback


def _authorize(db: DatabaseSession, actor: Principal, library_id: str) -> None:
    require_session(db, actor)
    require_library(db, actor.id, library_id)


def _owned_turn(db: DatabaseSession, turn_id: UUID, actor: Principal) -> dict[str, Any]:
    require_session(db, actor)
    row = db.execute(
        "SELECT library_id, result, document_refs FROM quick_answer_turns "
        "WHERE id=%s AND created_by=%s",
        (turn_id, actor.id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, detail={"code": "turn_not_found"})
    require_library(db, actor.id, row["library_id"])
    return row


def _citation_source(row: dict[str, Any], citation_id: int) -> dict[str, Any]:
    for source in row["result"]["sources"]:
        if source["citation_id"] == citation_id:
            return dict(source)
    raise HTTPException(404, detail={"code": "citation_not_found"})


class QuickAnswers:
    def __init__(self, database: Postgres) -> None:
        self.database = database

    def history(self, actor: Principal, library_id: str, previous_turn_id: UUID) -> TurnHistory:
        with self.database.transaction() as db:
            _authorize(db, actor, library_id)
            rows = db.execute(
                """WITH RECURSIVE recent AS (
                    SELECT previous_turn_id, question, result, 1 AS depth
                    FROM quick_answer_turns WHERE id=%s AND created_by=%s AND library_id=%s
                    UNION ALL
                    SELECT turn.previous_turn_id, turn.question, turn.result, depth + 1
                    FROM recent JOIN quick_answer_turns turn ON turn.id=recent.previous_turn_id
                    WHERE depth < 3 AND turn.created_by=%s AND turn.library_id=%s
                ) SELECT question, result FROM recent ORDER BY depth DESC""",
                (previous_turn_id, actor.id, library_id, actor.id, library_id),
            ).fetchall()
        if not rows:
            raise HTTPException(404, detail={"code": "turn_not_found"})
        return tuple(
            (
                row["question"][:600],
                "\n".join(block["text"] for block in row["result"]["blocks"])[:600],
            )
            for row in rows
        )

    def replay(
        self,
        actor: Principal,
        library_id: str,
        request_id: UUID,
        *,
        question: str,
        previous_turn_id: UUID | None,
        top_k: int | None,
    ) -> dict[str, Any] | None:
        with self.database.transaction() as db:
            _authorize(db, actor, library_id)
            row = db.execute(
                """SELECT library_id, question, previous_turn_id, top_k, result
                FROM quick_answer_turns WHERE created_by=%s AND request_id=%s""",
                (actor.id, request_id),
            ).fetchone()
        if row is None:
            return None
        if (row["library_id"], row["question"], row["previous_turn_id"], row["top_k"]) != (
            library_id,
            question,
            previous_turn_id,
            top_k,
        ):
            raise HTTPException(409, detail={"code": "quick_answer_request_conflict"})
        return dict(row["result"])

    def save(
        self,
        actor: Principal,
        library_id: str,
        *,
        question: str,
        previous_turn_id: UUID | None,
        turn_id: UUID,
        request_id: UUID | None,
        top_k: int | None,
        result: dict[str, Any],
        refs: dict[int, tuple[str, str]],
    ) -> None:
        with self.database.transaction() as db:
            _authorize(db, actor, library_id)
            db.execute(
                """INSERT INTO quick_answer_turns
                (id, created_by, library_id, previous_turn_id, question, result, document_refs,
                 request_id, top_k)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    turn_id,
                    actor.id,
                    library_id,
                    previous_turn_id,
                    question,
                    Json(result),
                    Jsonb(refs),
                    request_id,
                    top_k,
                ),
            )

    def feedback(self, actor: Principal, turn_id: UUID, reason: Feedback, request_id: str) -> None:
        with self.database.transaction() as db:
            row = _owned_turn(db, turn_id, actor)
            if row["result"]["status"] != "answered":
                raise HTTPException(409, detail={"code": "answer_required"})
            updated = db.execute(
                "UPDATE quick_answer_turns SET feedback=%s, feedback_at=clock_timestamp(), "
                "correction_version=NULL, correction_action=NULL, corrected_at=NULL "
                "WHERE id=%s AND feedback IS DISTINCT FROM %s",
                (reason, turn_id, reason),
            )
            if updated.rowcount:
                AuditEvent(
                    "quick_answer.feedback",
                    "quick_answer",
                    request_id,
                    str(turn_id),
                    actor.id,
                    library_id=row["library_id"],
                ).write(db)

    def citation(self, actor: Principal, turn_id: UUID, citation_id: int) -> dict[str, Any]:
        with self.database.transaction() as db:
            return _citation_source(_owned_turn(db, turn_id, actor), citation_id)

    def original_reference(
        self, actor: Principal, turn_id: UUID, citation_id: int
    ) -> tuple[str, str, str, str, str]:
        with self.database.transaction() as db:
            row = _owned_turn(db, turn_id, actor)
        ref = row["document_refs"].get(str(citation_id))
        release = row["result"]["library_release"]
        if ref is None or release is None or not ref[0].startswith("directory-"):
            raise HTTPException(404, detail={"code": "original_not_found"})
        source_key, doc_id = ref
        text = _citation_source(row, citation_id)["text"]
        return row["library_id"], release, source_key, doc_id, text


def install_quick_answer_details(app: FastAPI, shared: SharedService, turns: QuickAnswers) -> None:
    router = APIRouter(prefix="/api/quick-answers")

    @router.put("/{turn_id}/feedback", status_code=204)
    def feedback(turn_id: UUID, payload: FeedbackRequest, request: Request) -> Response:
        turns.feedback(principal(request), turn_id, payload.reason, correlation(request))
        return Response(status_code=204)

    @router.get("/{turn_id}/citations/{citation_id}")
    def citation(turn_id: UUID, citation_id: int, request: Request) -> dict[str, Any]:
        return turns.citation(principal(request), turn_id, citation_id)

    def cited_original(
        turn_id: UUID, citation_id: int, request: Request
    ) -> tuple[dict[str, Any], str, str, str, str]:
        actor = principal(request)
        library_id, release, source_key, doc_id, excerpt = turns.original_reference(
            actor, turn_id, citation_id
        )
        directories = shared.directory_ingestion
        row = (
            directories.cited_file(library_id, release, source_key, doc_id) if directories else None
        )
        if row is None:
            raise HTTPException(404, detail={"code": "original_not_found"})
        return row, library_id, release, doc_id, excerpt

    @router.get("/{turn_id}/citations/{citation_id}/document")
    def citation_document(turn_id: UUID, citation_id: int, request: Request) -> Response:
        row, library_id, release, doc_id, excerpt = cited_original(turn_id, citation_id, request)
        response = document_view(row, "./original", release=release, chunk=doc_id, excerpt=excerpt)
        shared.identity.authorize(principal(request), library_id)
        return response

    @router.get("/{turn_id}/citations/{citation_id}/original")
    def citation_original(
        turn_id: UUID, citation_id: int, request: Request, inline: bool = False
    ) -> Response:
        row, library_id, _, _, _ = cited_original(turn_id, citation_id, request)
        directories = shared.directory_ingestion
        assert directories is not None
        data = directories.read_original(row)
        shared.identity.authorize(principal(request), library_id)
        return original_response(row["path"], data, inline=inline)

    app.include_router(router)
