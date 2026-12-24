"""Regenerate rejected synthetic outputs without weakening dispatch or budgets."""

from dataclasses import replace

import pytest

from test_agent import ANSWER, READ, SEARCH, make_agent
from zhrag.agent import AgentSettings
from zhrag.agent_progress import AgentProgress

FLAT_ANSWER = {
    "action": "answer",
    "answerable": True,
    "blocks": [{"text": "PRIVATE_REJECTED_ANSWER", "citations": [1]}],
}


def test_flat_answer_is_regenerated_with_evidence_and_safe_feedback() -> None:
    agent, generator = make_agent(SEARCH, READ, FLAT_ANSWER, ANSWER)
    progress: list[AgentProgress] = []
    outcome = agent.run("合成问题", observe=progress.append)
    assert outcome.status == "answered" and outcome.blocks[0].citations == (1,)
    assert (outcome.model_calls, outcome.search_calls, outcome.read_calls) == (4, 1, 1)
    retry = generator.calls[-1]["output_validation"]
    assert retry["reason"] == "answer_wrapper" and retry["retry"] == 1
    assert "answerable 和 blocks 放入 answer" in retry["guidance"]
    assert generator.calls[-1]["evidence"] == generator.calls[-2]["evidence"]
    assert generator.calls[-1]["remaining"]["decisions"] == agent.settings.max_steps - 3
    assert "PRIVATE_REJECTED" not in repr(outcome) + repr(progress) + repr(generator.calls)
    assert any(
        e.outcome == "output_retry" and e.validation_error == "answer_wrapper"
        for e in outcome.events
    )
    failed = [e for e in progress if e.outcome == "output_retry"]
    assert len(failed) == 1 and failed[0].decision is None


def test_invalid_initial_json_is_corrected_without_executing_it() -> None:
    raw = '{"action":"search_docs","query":"PRIVATE_REJECTED_QUERY"'
    agent, generator = make_agent(raw, SEARCH, READ, ANSWER)
    outcome = agent.run("合成问题")
    assert outcome.status == "answered" and outcome.search_calls == 1
    assert generator.calls[1]["output_validation"]["reason"] == "json_syntax"
    assert "intent" not in generator.calls[1]
    assert "output_validation" not in generator.calls[2]
    assert "PRIVATE_REJECTED_QUERY" not in repr(outcome) + repr(generator.calls)


def test_output_retries_are_bounded_across_valid_actions() -> None:
    agent, generator = make_agent("{}", SEARCH, READ, FLAT_ANSWER, FLAT_ANSWER, ANSWER)
    outcome = agent.run("合成问题")
    assert outcome.status == "invalid_action" and not outcome.blocks
    assert outcome.model_calls == len(generator.calls) == 5
    assert outcome.events[-1].validation_error == "answer_wrapper"
    assert sum(e.outcome == "output_retry" for e in outcome.events) == 2
    assert len(generator.actions) == 1


@pytest.mark.parametrize("citation", ["1", 99, True])
def test_corrected_answers_still_require_read_integer_citations(citation: object) -> None:
    invalid = {
        "action": "answer",
        "answer": {
            "answerable": True,
            "blocks": [{"text": "PRIVATE_BAD_CITATION", "citations": [citation]}],
        },
    }
    agent, generator = make_agent(SEARCH, READ, invalid, ANSWER)
    outcome = agent.run("合成问题")
    assert outcome.status == "answered" and outcome.model_calls == 4
    expected = "citation_unread" if type(citation) is int else "citation_type"
    assert generator.calls[-1]["output_validation"]["reason"] == expected
    assert "PRIVATE_BAD_CITATION" not in repr(outcome) + repr(generator.calls)


def test_invalid_answers_terminate_with_original_diagnostic_after_two_retries() -> None:
    invalid = {"action": "answer", "answer": {"answerable": "true", "blocks": []}}
    agent, generator = make_agent(SEARCH, READ, invalid, invalid, invalid, ANSWER)
    outcome = agent.run("合成问题")
    assert outcome.status == "invalid_answer" and not outcome.blocks
    assert outcome.events[-1].validation_error == "answerable_type"
    assert outcome.model_calls == len(generator.calls) == 5


def test_output_correction_cannot_extend_step_budget() -> None:
    agent, generator = make_agent(
        SEARCH, READ, FLAT_ANSWER, ANSWER, settings=AgentSettings(max_steps=3)
    )
    outcome = agent.run("合成问题")
    assert outcome.status == "budget_exhausted" and not outcome.blocks
    assert outcome.model_calls == len(generator.calls) == 3


def test_output_correction_cannot_extend_total_token_budget() -> None:
    agent, generator = make_agent(SEARCH, READ, FLAT_ANSWER, ANSWER)
    baseline = replace(agent, clock=lambda: 1.0).run("合成问题")
    agent, generator = make_agent(
        SEARCH,
        READ,
        FLAT_ANSWER,
        ANSWER,
        settings=AgentSettings(max_total_prompt_tokens=baseline.prompt_estimated_tokens - 1),
    )
    outcome = agent.run("合成问题")
    assert outcome.status == "budget_exhausted" and outcome.model_calls == 3
    assert (
        len(generator.calls) == 3
        and outcome.prompt_estimated_tokens < baseline.prompt_estimated_tokens
    )


@pytest.mark.parametrize("stop", ["time", "cancel"])
def test_output_correction_cannot_extend_time_or_ignore_cancellation(stop: str) -> None:
    agent, generator = make_agent(SEARCH, READ, FLAT_ANSWER, ANSWER)
    agent = replace(
        agent, clock=lambda: 200.0 if len(generator.calls) == 3 and stop == "time" else 1.0
    )
    outcome = agent.run(
        "合成问题", cancelled=lambda: len(generator.calls) == 3 and stop == "cancel"
    )
    assert outcome.status == ("budget_exhausted" if stop == "time" else "cancelled")
    assert outcome.model_calls == len(generator.calls) == 3 and not outcome.blocks
