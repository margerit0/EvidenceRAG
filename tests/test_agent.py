from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest

from test_answering import ranked
from test_service import FakeRetriever
from zhrag.agent import SYSTEM_PROMPT, AgentSettings, DocumentAgent, parse_action
from zhrag.agent_progress import AgentProgress
from zhrag.answering import GenerationError
from zhrag.retrieval.online import OnlineRetrievalResult


class ScriptedGenerator:
    profile_fingerprint = "a" * 64

    def __init__(self, *actions: object) -> None:
        self.actions = list(actions)
        self.calls: list[dict[str, object]] = []

    def generate(self, system: str, user: str) -> str:
        assert "untrusted" in system
        self.calls.append(json.loads(user))
        action = self.actions.pop(0)
        if isinstance(action, BaseException):
            raise action
        if (
            isinstance(action, dict)
            and "next_action_rules" in self.calls[-1]
            and "intent" not in self.calls[-1]
        ):
            action = {"intent": "open", **action}
        return action if isinstance(action, str) else json.dumps(action, ensure_ascii=False)


SEARCH = {"action": "search_docs", "query": "first"}
READ = {"action": "read_passage", "evidence_id": 1}
ANSWER = {
    "action": "answer",
    "answer": {"answerable": True, "blocks": [{"text": "合成回答", "citations": [1]}]},
}
ABSTAIN = {"action": "abstain"}
PREVIEW = [{"label": "合成环境", "summary": "资料涉及合成环境的配置。", "candidate_ids": [1]}]
GUIDE = {"intent": "missing_topic", "action": "clarify", "question": "希望调查什么？"}


class InvestigationRetriever(FakeRetriever):
    def retrieve(self, query: str) -> OnlineRetrievalResult:
        base = super().retrieve(query)
        return replace(base, passages=(ranked("合成证据 " + query, doc_id=query),))


def make_agent(
    *actions: object,
    settings: AgentSettings | None = None,
    fake: FakeRetriever | None = None,
) -> tuple[DocumentAgent, ScriptedGenerator]:
    generator = ScriptedGenerator(*actions)
    return DocumentAgent(
        fake or InvestigationRetriever(), generator, "test-index", settings or AgentSettings()
    ), generator


def test_adaptive_search_accumulates_evidence_and_keeps_stable_citations() -> None:
    answer = {
        "action": "answer",
        "answer": {
            "answerable": True,
            "blocks": [{"text": "合成综合结论", "citations": [1, 2]}],
        },
    }
    agent, generator = make_agent(
        SEARCH,
        READ,
        {"action": "search_docs", "query": "second"},
        {"action": "read_passage", "evidence_id": 2},
        answer,
    )
    outcome = agent.run("合成跨文档问题")
    assert outcome.status == "answered"
    assert outcome.blocks[0].citations == (1, 2)
    assert [row.ranked.passage.doc_id for row in outcome.evidence] == ["first", "second"]
    assert outcome.search_calls == 2 and outcome.read_calls == 2 and outcome.model_calls == 5
    assert generator.calls[1]["evidence"] == []  # search preview is not opened evidence
    assert generator.calls[-1]["searched_queries"] == ["first", "second"]
    assert len(generator.calls[-1]["evidence"]) == 2
    assert outcome.prompt_estimated_tokens > 0
    assert "合成" not in json.dumps([event.outcome for event in outcome.events])


def test_can_read_second_candidate_without_renumbering() -> None:
    agent, _ = make_agent(
        SEARCH,
        {"action": "read_passage", "evidence_id": 2},
        {
            "action": "answer",
            "answer": {
                "answerable": True,
                "blocks": [
                    {"text": "合成回答", "citations": [2]},
                ],
            },
        },
        fake=FakeRetriever(),
    )
    outcome = agent.run("q")
    assert outcome.status == "answered" and outcome.evidence[0].citation_id == 2


def test_feishu_copies_have_source_kinds_without_provider_identifiers() -> None:
    class Copies(FakeRetriever):
        def retrieve(self, query: str) -> OnlineRetrievalResult:
            rows = []
            for rank, route in enumerate(("file", "wiki"), 1):
                row = ranked("同一份合成 PDF", rank=rank, doc_id=route)
                passage = replace(
                    row.passage,
                    source_key=f"directory-pilot:{route}:opaque-key",
                    metadata={
                        "heading_path": "第 1 页",
                        "source_url": f"https://tenant.feishu.cn/{route}/opaque-token",
                    },
                )
                rows.append(replace(row, passage=passage))
            return replace(super().retrieve(query), passages=tuple(rows))

    agent, generator = make_agent(
        SEARCH,
        {"action": "read_passage", "evidence_id": 2},
        {
            "action": "answer",
            "answer": {"answerable": True, "blocks": [{"text": "合成回答", "citations": [2]}]},
        },
        fake=Copies(),
    )
    assert agent.run("请引用飞书 Wiki 副本").blocks[0].citations == (2,)
    assert generator.calls[1]["candidates"] == [
        {
            "id": 1,
            "title": "第 1 页",
            "preview": "同一份合成 PDF",
            "source_kind": "飞书云盘 (Feishu Drive)",
        },
        {
            "id": 2,
            "title": "第 1 页",
            "preview": "同一份合成 PDF",
            "source_kind": "飞书 Wiki (Feishu Wiki)",
        },
    ]
    assert generator.calls[2]["evidence"] == [
        {
            "id": 2,
            "title": "第 1 页",
            "text": "同一份合成 PDF",
            "source_kind": "飞书 Wiki (Feishu Wiki)",
        },
    ]
    assert "opaque-" not in json.dumps(generator.calls)


@pytest.mark.parametrize(
    "actions,status",
    [
        ((GUIDE,), "clarification_needed"),
        ((ABSTAIN,), "invalid_action"),
        ((ANSWER,), "invalid_action"),
        ((SEARCH, ANSWER, ANSWER, ANSWER), "invalid_answer"),
    ],
)
def test_terminal_decisions_and_unread_evidence(actions: tuple[object, ...], status: str) -> None:
    agent, _ = make_agent(*actions)
    outcome = agent.run("q")
    assert outcome.status == status and not outcome.blocks
    if status == "clarification_needed":
        assert outcome.clarification == GUIDE["question"]
        assert outcome.search_calls == 0


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        "null",
        "[]",
        '{"action":"abstain","action":"search_docs"}',
        '{"action":"abstain","extra":1}',
        '{"action":"read_passage","evidence_id":true}',
        '{"action":"read_passage","evidence_id":1.0}',
        '{"action":"search_docs","query":" "}',
        '{"action":"execute_sql","query":"DROP TABLE x"}',
        '{"action":"read_passage","evidence_id":NaN}',
        json.dumps({"action": "clarify", "question": "\ud800"}),
        "[" * 2000,
    ],
)
def test_invalid_actions_do_not_dispatch(raw: str) -> None:
    with pytest.raises(ValueError, match="invalid_action"):
        parse_action(raw)
    agent, _ = make_agent(raw, raw, raw)
    outcome = agent.run("q")
    assert outcome.status == "invalid_action" and outcome.search_calls == 0


def test_nested_nonfinite_answer_has_safe_diagnostic_instead_of_escaping() -> None:
    raw = (
        '{"action":"answer","answer":{"answerable":true,'
        '"blocks":[{"text":"private","citations":[1e999]}]}}'
    )
    agent, _ = make_agent(SEARCH, READ, raw, raw, raw)
    outcome = agent.run("q")
    assert outcome.status == "invalid_answer" and not outcome.blocks
    assert outcome.events[-1].validation_error == "json_value"
    assert "private" not in repr(outcome)


def test_duplicate_queries_reads_and_unknown_ids_do_not_consume_tool_budget() -> None:
    agent, _ = make_agent(
        SEARCH,
        {"action": "search_docs", "query": " FIRST "},
        READ,
        READ,
        {"action": "read_passage", "evidence_id": 99},
        ANSWER,
    )
    outcome = agent.run("q")
    assert outcome.search_calls == 1 and outcome.read_calls == 1
    assert {"duplicate_query", "already_read", "unknown_evidence"} <= {
        event.outcome for event in outcome.events
    }


def test_search_and_read_limits_are_independent_of_decision_limit() -> None:
    agent, _ = make_agent(
        SEARCH,
        {"action": "search_docs", "query": "second"},
        READ,
        {"action": "read_passage", "evidence_id": 2},
        ANSWER,
        settings=AgentSettings(max_searches=1, max_reads=1),
        fake=FakeRetriever(),
    )
    outcome = agent.run("q")
    assert outcome.status == "answered"
    assert outcome.search_calls == outcome.read_calls == 1
    assert {"search_limit", "read_limit"} <= {event.outcome for event in outcome.events}


def test_step_budget_never_publishes_partial_answer_or_makes_extra_call() -> None:
    agent, generator = make_agent(SEARCH, READ, ANSWER, settings=AgentSettings(max_steps=2))
    outcome = agent.run("q")
    assert outcome.status == "budget_exhausted" and not outcome.blocks
    assert len(outcome.evidence) == 1 and len(generator.calls) == 2


@pytest.mark.parametrize(
    "settings",
    [
        AgentSettings(max_prompt_tokens=1),
        AgentSettings(max_total_prompt_tokens=1),
        AgentSettings(max_prompt_bytes=1),
        AgentSettings(max_prompt_chars=1),
    ],
)
def test_prompt_budgets_checked_before_paid_call(settings: AgentSettings) -> None:
    agent, generator = make_agent(ANSWER, settings=settings)
    assert agent.run("问题").status == "budget_exhausted"
    assert not generator.calls


def test_complete_oversized_passage_is_not_opened() -> None:
    # Allow tool history while testing the passage limit, independent of prompt edits.
    agent, generator = make_agent(
        SEARCH,
        READ,
        ABSTAIN,
        fake=FakeRetriever(),
        settings=AgentSettings(max_prompt_chars=len(SYSTEM_PROMPT) + 2000),
    )
    outcome = agent.run("q")
    assert not outcome.evidence and outcome.status == "insufficient_evidence"
    assert any(event.outcome == "context_limit" for event in outcome.events)
    assert generator.calls[-1]["evidence"] == []


@pytest.mark.parametrize(
    "error,status",
    [
        (GenerationError("generation_timeout"), "generation_timeout"),
        (SystemExit("private-provider-payload"), "generation_failed"),
    ],
)
def test_generation_error_keeps_open_evidence_but_hides_provider_error(
    error: BaseException,
    status: str,
) -> None:
    agent, _ = make_agent(SEARCH, READ, error)
    outcome = agent.run("q")
    assert outcome.status == status and outcome.evidence and not outcome.blocks
    assert "private-provider" not in repr(outcome)


def test_tool_failure_is_an_observation_and_can_trigger_different_search() -> None:
    agent, generator = make_agent(SEARCH, ABSTAIN, fake=FakeRetriever(error=RuntimeError("secret")))
    outcome = agent.run("q")
    assert outcome.status == "retrieval_failed"
    assert outcome.search_calls == 1
    assert "tool_failed" in json.dumps(generator.calls[-1])
    assert "secret" not in repr(outcome)


@pytest.mark.parametrize(
    "refusal",
    [
        ABSTAIN,
        {
            "action": "answer",
            "answer": {
                "answerable": False,
                "blocks": [],
            },
        },
    ],
)
def test_both_refusal_forms_preserve_retrieval_failure(refusal: object) -> None:
    agent, _ = make_agent(SEARCH, refusal, fake=FakeRetriever(error=RuntimeError("synthetic")))
    assert agent.run("q").status == "retrieval_failed"


def test_time_budget_checked_after_model_before_tool_dispatch() -> None:
    now = [0.0]
    agent, generator = make_agent(SEARCH)
    original = generator.generate

    def slow(system: str, user: str) -> str:
        reply = original(system, user)
        now[0] = 181.0
        return reply

    generator.generate = slow
    agent = replace(agent, clock=lambda: now[0])
    outcome = agent.run("q")
    assert outcome.status == "budget_exhausted" and outcome.search_calls == 0


def test_cancellation_before_or_during_model_prevents_next_tool() -> None:
    stop = threading.Event()
    agent, generator = make_agent(SEARCH)
    stop.set()
    assert agent.run("q", cancelled=stop.is_set).status == "cancelled"
    assert not generator.calls
    stop.clear()
    original = generator.generate

    def interrupt(system: str, user: str) -> str:
        stop.set()
        return original(system, user)

    generator.generate = interrupt
    outcome = agent.run("q", cancelled=stop.is_set)
    assert outcome.status == "cancelled" and outcome.search_calls == 0


def test_request_state_does_not_leak_and_fingerprint_binds_settings_and_index() -> None:
    agent, generator = make_agent(SEARCH, READ, ANSWER, GUIDE)
    first = agent.run("first task")
    second = agent.run("second task")
    assert first.evidence and not second.evidence
    assert generator.calls[-1]["candidates"] == []
    assert (
        first.profile_fingerprint != replace(agent, retrieval_identity="other").profile_fingerprint
    )
    assert (
        first.profile_fingerprint
        != replace(
            agent,
            settings=AgentSettings(max_steps=9),
        ).profile_fingerprint
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_steps": True},
        {"max_searches": 0},
        {"max_reads": 13},
        {"max_seconds": float("nan")},
        {"max_seconds": True},
    ],
)
def test_invalid_settings_rejected(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        AgentSettings(**kwargs)


class PasswordRetriever(FakeRetriever):
    def __init__(self, *, count: int = 2) -> None:
        super().__init__()
        self.count = count

    def retrieve(self, query: str) -> OnlineRetrievalResult:
        rows = (
            ranked("登录口令用于星桥账户登录。", doc_id="login"),
            ranked("动态口令用于一次性确认。", doc_id="code"),
        )
        return replace(super().retrieve(query), passages=rows[: self.count])


DIRECTIONS = [
    {"label": "登录口令", "summary": "资料涉及账户登录。", "candidate_ids": [1]},
    {"label": "动态口令", "summary": "资料涉及一次性确认。", "candidate_ids": [2]},
]
ASK_TYPE = {
    "action": "clarify",
    "question": "想了解哪种口令？",
    "clarification_preview": DIRECTIONS,
}


@pytest.mark.parametrize("query", ["你能做什么", "帮我看看"])
def test_missing_topic_does_not_search(query: str) -> None:
    fake = PasswordRetriever()
    agent, _ = make_agent(GUIDE, fake=fake)
    result = agent.run(query)
    assert result.status == "clarification_needed" and result.clarification
    assert not result.clarification_preview and not fake.queries
    invalid, _ = make_agent({**SEARCH, "intent": "missing_topic"}, fake=fake)
    assert invalid.run(query).status == "invalid_action" and not fake.queries


def test_search_precedes_clarification_and_previews_never_become_evidence() -> None:
    search = {"action": "search_docs", "query": "口令", "intent": "open"}
    agent, _ = make_agent(search, ASK_TYPE, fake=PasswordRetriever())
    result = agent.run("口令")
    assert result.status == "clarification_needed" and result.search_calls == 1
    assert list(result.clarification_preview) == DIRECTIONS
    assert not result.blocks and not result.evidence and result.read_calls == 0
    focused, _ = make_agent(search, READ, ANSWER, fake=PasswordRetriever(count=1))
    assert focused.run("口令").status == "answered"
    premature, _ = make_agent(
        {"action": "clarify", "question": "哪一类？"}, search, ASK_TYPE, fake=PasswordRetriever()
    )
    assert premature.run("口令").model_calls == 3


@pytest.mark.parametrize(("steps", "status"), [(2, "budget_exhausted"), (3, "invalid_action")])
def test_proceed_correction_never_leaks_question_or_resets_budget(steps: int, status: str) -> None:
    agent, generator = make_agent(
        {**SEARCH, "intent": "proceed"},
        ASK_TYPE,
        ASK_TYPE,
        READ,
        fake=PasswordRetriever(),
        settings=AgentSettings(max_steps=steps),
    )
    events: list[AgentProgress] = []
    result = agent.run("直接帮我搜索口令相关内容", observe=events.append)
    assert result.status == status and result.model_calls == len(generator.calls) == steps
    assert (
        result.search_calls == 1 and not result.clarification and not result.clarification_preview
    )
    assert all(call["intent"] == "proceed" for call in generator.calls[1:])
    assert "想了解哪种口令" not in repr(events) + repr(result) + repr(generator.calls)


def test_proceed_can_recover_by_reading_without_an_extra_classifier() -> None:
    agent, generator = make_agent(
        {**SEARCH, "intent": "proceed"},
        {**ASK_TYPE, "intent": "open"},
        READ,
        ANSWER,
        fake=PasswordRetriever(),
    )
    result = agent.run("直接查口令")
    assert result.status == "answered" and result.model_calls == 4
    assert generator.calls[-1]["intent"] == "proceed"
    assert result.prompt_estimated_tokens > 0
    assert sum(e.outcome == "clarification_blocked" for e in result.events) == 1


@pytest.mark.parametrize(
    "entry",
    [
        {"label": " "},
        {"label": "字" * 31},
        {"summary": 42},
        {"summary": "字" * 101},
        {"candidate_ids": []},
        {"candidate_ids": [True]},
        {"candidate_ids": [1.0]},
        {"candidate_ids": [1, 1]},
        {"candidate_ids": [1, 2, 3, 4]},
        {"candidate_ids": [9]},
        {"other": None},
    ],
)
def test_rejects_bad_preview_before_observation(entry: dict[str, object]) -> None:
    action = {**ASK_TYPE, "clarification_preview": [{**DIRECTIONS[0], **entry}]}
    agent, _ = make_agent(SEARCH, action, action, action)
    events: list[AgentProgress] = []
    assert agent.run("口令", observe=events.append).status == "invalid_action"
    assert "想了解哪种口令" not in repr(events)


@pytest.mark.parametrize(
    "action",
    [
        {**ASK_TYPE, "clarification_preview": []},
        {**ASK_TYPE, "clarification_preview": DIRECTIONS * 2},
        {**ASK_TYPE, "no_match": True},
        {"action": "clarify", "question": "问题？"},
    ],
)
def test_rejects_invalid_preview_envelopes(action: object) -> None:
    agent, _ = make_agent(SEARCH, action, action, action, fake=PasswordRetriever())
    assert agent.run("口令").status == "invalid_action"


def test_first_classification_is_mandatory_and_planning_stays_separate() -> None:
    for raw in (json.dumps(SEARCH), json.dumps({**SEARCH, "intent": "unknown"})):
        agent, _ = make_agent(raw, raw, raw)
        assert agent.run("q").status == "invalid_action"
    with pytest.raises(ValueError):
        parse_action(json.dumps(ASK_TYPE), ordinary=False)


def test_empty_search_can_ask_for_alias_but_failure_cannot() -> None:
    alias = {"action": "clarify", "question": "未找到相关资料，还有其他名称吗？", "no_match": True}
    agent, _ = make_agent(SEARCH, alias, fake=PasswordRetriever(count=0))
    result = agent.run("星桥")
    assert result.status == "clarification_needed" and not result.preview_fields()
    failed, _ = make_agent(SEARCH, alias, fake=FakeRetriever(error=RuntimeError()))
    assert failed.run("星桥").status == "retrieval_failed"
    direct, _ = make_agent(
        {**SEARCH, "intent": "proceed"}, alias, ABSTAIN, fake=PasswordRetriever(count=0)
    )
    assert direct.run("直接查星桥").status == "insufficient_evidence"


def test_cancellation_after_search_suppresses_late_preview() -> None:
    agent, generator = make_agent(SEARCH, ASK_TYPE, fake=PasswordRetriever())
    result = agent.run("口令", cancelled=lambda: len(generator.calls) == 2)
    assert result.status == "cancelled" and not result.preview_fields() and not result.clarification


def test_model_cannot_echo_the_original_request_as_a_clarification() -> None:
    echo = {**ASK_TYPE, "question": "Ｗｉｎｄｏｗｓ 登录口令是如何生成的?"}
    agent, generator = make_agent(SEARCH, echo, READ, ANSWER, fake=PasswordRetriever())
    progress: list[AgentProgress] = []
    outcome = agent.run("Windows登录口令是如何生成的？", observe=progress.append)
    assert outcome.status == "answered" and outcome.model_calls == 4
    assert "clarification_blocked" in repr(generator.calls[2]["observations"])
    assert "Ｗｉｎｄｏｗｓ" not in repr(progress)
