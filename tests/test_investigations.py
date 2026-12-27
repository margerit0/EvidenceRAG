"""Original synthetic evidence only. No provider calls or evaluation datasets."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from conftest import LOOPBACK_ORIGIN, TEST_LIBRARY, TEST_PASSWORD, TEST_USER, PgCase
from test_agent import (
    ANSWER,
    ASK_TYPE,
    DIRECTIONS,
    GUIDE,
    PREVIEW,
    READ,
    SEARCH,
    InvestigationRetriever,
    PasswordRetriever,
    make_agent,
)
from test_agent_answer_review import feedback
from test_agent_output import FLAT_ANSWER
from test_service import FakeRetriever
from zhrag.agent import AgentSettings
from zhrag.agent_checkpoint import new_checkpoint, unpack
from zhrag.generation_progress import GenerationRetry, emit_generation_retry
from zhrag.identity import IdentityStore
from zhrag.investigation_executor import (
    BoundaryExecution,
    GenerationProvider,
    InvestigationExecutor,
    InvestigationProfile,
)
from zhrag.investigation_store import InvestigationStore, LeaseLost, RunConflict
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import _AdmissionGate, create_app
from zhrag.service.investigations import public_run

CLARIFY = {
    "action": "clarify",
    "clarification_preview": PREVIEW,
    "question": "合成环境使用哪个版本？",
}


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Crash(BaseException):
    """Simulate process death: skip every normal exception handler."""


def setup(pg_case: PgCase, *actions: object, settings: AgentSettings | None = None):
    clock = Clock()
    store = InvestigationStore(pg_case.database, clock=clock)
    agent, generator = make_agent(*actions, settings=settings)
    agent = replace(agent, clock=clock)
    executor = InvestigationExecutor(
        store,
        {TEST_LIBRARY: InvestigationProfile("synthetic-snapshot-v1", {"fake": agent})},
        _AdmissionGate(1),
    )
    run_id = executor.create(
        "create-key", "合成问题", "fake", created_by=pg_case.user_id, library_id=TEST_LIBRARY
    )
    return store, agent, generator, executor, run_id, clock


def run(store, agent, run_id, *, fault=lambda _: None, owner="worker"):
    epoch = store.claim(run_id, owner, agent.profile_fingerprint, "synthetic-snapshot-v1")
    assert epoch is not None
    execution = BoundaryExecution(
        store, agent, run_id, owner=owner, epoch=epoch, shutdown=threading.Event(), fault=fault
    )
    execution.execute()
    return epoch


def command(store, run_id, action, key="command-key", **kwargs):
    store.command(run_id, key, action, version=store.get(run_id)["version"], **kwargs)


def test_retry_observations_are_saved_before_model_returns(pg_case):
    store, agent, generator, executor, run_id, _ = setup(pg_case, SEARCH, READ, ANSWER)
    generate = generator.generate

    def retry_once(system, user):
        if not generator.calls:
            emit_generation_retry(GenerationRetry(1, 5, "waiting", 5, "timeout"))
            view = public_run(executor, run_id)
            assert view["status"] == "running"
            assert view["boundary"] == "model_call"
            assert view["progress"][-1]["phase"] == "retrying"
            assert view["progress"][-1]["retry"]["stage"] == "waiting"
            assert view["response"]["usage"]["model_calls"] == 1
            assert [a["status"] for a in view["attempts"]] == ["started"]
            assert store.get(run_id)["checkpoint"]["phase"] == "model_call"
            emit_generation_retry(GenerationRetry(1, 5, "attempt", 0, "timeout"))
            assert public_run(executor, run_id)["progress"][-1]["retry"]["stage"] == "attempt"
        return generate(system, user)

    generator.generate = retry_once
    run(store, agent, run_id)
    view = public_run(executor, run_id)
    assert view["status"] == "completed"
    assert view["response"]["usage"]["model_calls"] == 3
    assert len(view["attempts"]) == 5
    retries = [e for e in view["progress"] if e["phase"] == "retrying"]
    assert len(retries) == 2 and retries[0]["invocation_id"] == retries[1]["invocation_id"]
    reopened = InvestigationStore(store.database, clock=store.clock)
    assert (
        public_run(InvestigationExecutor(reopened, executor.profiles, _AdmissionGate(1)), run_id)[
            "progress"
        ]
        == view["progress"]
    )


def test_retry_observation_does_not_make_unknown_call_recoverable(pg_case):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH)

    def crash_during_retry(system, user):
        emit_generation_retry(GenerationRetry(1, 5, "waiting", 5, "timeout"))
        raise Crash()

    generator.generate = crash_during_retry
    with pytest.raises(Crash):
        run(store, agent, run_id)
    assert store.get(run_id)["checkpoint"]["phase"] == "model_call"
    clock.now += 20
    store.recover()
    assert store.get(run_id)["status"] == "unrecoverable"
    assert store.get(run_id)["reason"] == "call_outcome_unknown"
    assert not generator.calls


def test_normal_result_and_attempts_are_durable(pg_case):
    store, agent, generator, executor, run_id, _ = setup(pg_case, SEARCH, READ, ANSWER)
    run(store, agent, run_id)
    view = public_run(executor, run_id)
    assert view["status"] == "completed"
    assert view["response"]["blocks"][0]["citations"] == [1]
    assert view["response"]["sources"][0]["text"] == "合成证据 first"
    assert len(generator.calls) == 3
    assert [a["status"] for a in view["attempts"]] == ["completed"] * 5
    assert view["response"]["usage"]["model_calls"] == 3
    assert view["progress"][1]["decision"]["action"] == "search_docs"
    assert (
        InvestigationStore(store.database).get(run_id)["response"] == store.get(run_id)["response"]
    )


def test_provider_is_pinned_across_executor_restart(pg_case):
    store = InvestigationStore(pg_case.database)
    agent, _ = make_agent(SEARCH, READ, CLARIFY, ANSWER)
    selected = InvestigationRetriever()

    def configure(current):
        return replace(current, retriever=selected, retrieval_identity="siliconflow")

    profiles = {TEST_LIBRARY: InvestigationProfile("synthetic-snapshot-v1", {"fake": agent})}
    providers = {"siliconflow": configure}
    executor = InvestigationExecutor(
        store, profiles, _AdmissionGate(1), retrieval_providers=providers
    )
    args = ("provider-key", "合成问题", "fake")
    owner = {"created_by": pg_case.user_id, "library_id": TEST_LIBRARY}
    with pytest.raises(RunConflict, match="invalid_retrieval_provider"):
        executor.create(*args, **owner, retrieval_provider="unavailable")
    run_id = executor.create(*args, **owner, retrieval_provider="siliconflow")
    assert executor.create(*args, **owner, retrieval_provider="siliconflow") == run_id
    with pytest.raises(RunConflict, match="idempotency_conflict"):
        executor.create(*args, **owner)
    run(store, configure(agent), run_id)
    before = store.get(run_id)
    assert before["status"] == "waiting_input"
    command(store, run_id, "supplement", wait_id=before["wait_id"], text="合成版本甲")
    restarted = InvestigationExecutor(
        store, profiles, _AdmissionGate(1), retrieval_providers=providers
    )
    started = []
    restarted._start_worker = lambda chosen, key, epoch: started.append((chosen, key, epoch))
    restarted.tick()
    [(chosen, key, epoch)] = started
    assert chosen.retriever is selected and key == run_id
    BoundaryExecution(
        store, chosen, key, owner=restarted.owner, epoch=epoch, shutdown=threading.Event()
    ).execute()
    assert store.get(run_id)["status"] == "completed"
    assert selected.queries and not agent.retriever.queries


def test_generation_provider_survives_supplement_and_restart(pg_case):
    store = InvestigationStore(pg_case.database)
    agent, default = make_agent()
    _, selected = make_agent(SEARCH, READ, CLARIFY, ANSWER)
    selected.profile_fingerprint = "b" * 64

    def configure(current):
        return replace(current, generator=selected)

    profiles = {TEST_LIBRARY: InvestigationProfile("synthetic-snapshot-v1", {"deepseek": agent})}
    providers = {
        "deepseek": {"siliconflow": GenerationProvider("硅基流动", "DeepSeek Flash", configure)}
    }
    executor = InvestigationExecutor(
        store, profiles, _AdmissionGate(1), generation_providers=providers
    )
    args = ("generation-provider-key", "合成问题", "deepseek")
    owner = {"created_by": pg_case.user_id, "library_id": TEST_LIBRARY}
    with pytest.raises(RunConflict, match="invalid_generation_provider"):
        executor.create(*args, **owner, generation_provider="unavailable")
    run_id = executor.create(*args, **owner, generation_provider="siliconflow")
    assert executor.create(*args, **owner, generation_provider="siliconflow") == run_id
    with pytest.raises(RunConflict, match="idempotency_conflict"):
        executor.create(*args, **owner)
    run(store, configure(agent), run_id)
    before = public_run(executor, run_id)
    assert before["status"] == "waiting_input"
    assert before["generation_model_name"] == "DeepSeek Flash · 硅基流动"
    command(store, run_id, "supplement", wait_id=before["wait_id"], text="合成版本甲")
    restarted = InvestigationExecutor(
        store, profiles, _AdmissionGate(1), generation_providers=providers
    )
    started = []
    restarted._start_worker = lambda chosen, key, epoch: started.append((chosen, key, epoch))
    restarted.tick()
    [(chosen, key, epoch)] = started
    assert chosen.generator is selected and chosen.retriever is agent.retriever and key == run_id
    BoundaryExecution(
        store, chosen, key, owner=restarted.owner, epoch=epoch, shutdown=threading.Event()
    ).execute()
    assert store.get(run_id)["status"] == "completed"
    assert len(selected.calls) == 4 and not default.calls


def test_clarify_supplement_preserves_evidence_ids_and_budget(pg_case):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH, READ, CLARIFY, ANSWER)
    run(store, agent, run_id)
    before = store.get(run_id)
    assert before["status"] == "waiting_input"
    clock.now += 10_000  # waiting is free, including across a process restart
    command(store, run_id, "supplement", wait_id=before["wait_id"], text="合成版本甲")
    run(store, agent, run_id)
    after = store.get(run_id)
    assert after["status"] == "completed"
    assert after["response"]["usage"]["model_calls"] == 4
    assert after["response"]["usage"]["search_calls"] == 1
    assert after["response"]["usage"]["read_calls"] == 1
    assert generator.calls[-1]["evidence"][0]["id"] == 1
    assert generator.calls[-1]["question"] == "合成问题"
    assert generator.calls[-1]["supplements"] == [
        {"question": CLARIFY["question"], "reply": "合成版本甲", "clarification_preview": PREVIEW}
    ]
    assert after["active_seconds"] == 0


def test_repeated_clarification_is_corrected_before_publication(pg_case):
    goal = {"action": "clarify", "question": "希望调查什么？"}
    detail = {
        "action": "clarify",
        "clarification_preview": PREVIEW,
        "question": "天气资料要覆盖哪个时段？",
    }
    store, agent, generator, executor, run_id, _ = setup(
        pg_case, GUIDE, goal, SEARCH, detail, goal, READ, ANSWER
    )
    run(store, agent, run_id)
    first = store.get(run_id)
    command(store, run_id, "supplement", wait_id=first["wait_id"], text="天气")
    run(store, agent, run_id)
    second = public_run(executor, run_id)
    assert second["status"] == "waiting_input" and second["clarification"] == detail["question"]
    assert second["wait_id"] != first["wait_id"]
    assert generator.calls[2]["repeated_clarification"] is True
    assert generator.calls[2]["supplements"] == [{"question": goal["question"], "reply": "天气"}]
    assert [
        event["decision"]["question"]
        for event in second["progress"]
        if event.get("decision") and event["decision"]["action"] == "clarify"
    ] == [goal["question"], detail["question"]]
    command(store, run_id, "supplement", key="time-key", wait_id=second["wait_id"], text="去年")
    run(store, agent, run_id)
    assert "repeated_clarification" not in generator.calls[4]
    assert generator.calls[5]["repeated_clarification"] is True
    assert generator.calls[5]["supplements"] == [
        {"question": goal["question"], "reply": "天气"},
        {"question": detail["question"], "reply": "去年", "clarification_preview": PREVIEW},
    ]
    assert "repeated_clarification" not in generator.calls[6]
    assert store.get(run_id)["status"] == "completed"


def test_review_gets_full_question_after_supplement(pg_case):
    store, agent, generator, _, run_id, _ = setup(
        pg_case,
        GUIDE,
        SEARCH,
        READ,
        ANSWER,
        feedback(),
        settings=AgentSettings(review_answers=True),
    )
    run(store, agent, run_id)
    command(store, run_id, "supplement", wait_id=store.get(run_id)["wait_id"], text="甲版")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "completed"
    assert generator.calls[-1]["question"] == (
        f"合成问题\n补充问题：{GUIDE['question']}\n用户补充：甲版"
    )


@pytest.mark.parametrize(("steps", "reason"), [(2, "budget_exhausted"), (5, "invalid_action")])
def test_repeated_clarification_retry_is_bounded(pg_case, steps, reason):
    first = {"action": "clarify", "question": "TiDB 版本？"}
    repeat = {"action": "clarify", "question": "ＴｉＤＢ版本?"}
    store, agent, generator, _, run_id, _ = setup(
        pg_case,
        {**first, "intent": "missing_topic"},
        repeat,
        first,
        SEARCH,
        settings=AgentSettings(max_steps=steps),
    )
    run(store, agent, run_id)
    command(store, run_id, "supplement", wait_id=store.get(run_id)["wait_id"], text="8.1")
    run(store, agent, run_id)
    result = store.get(run_id)
    assert result["reason"] == reason
    if reason == "invalid_action":
        assert "连续重复" in result["response"]["message"]
    assert not result["wait_id"] and not result["clarification"]
    assert result["response"]["usage"]["model_calls"] == len(generator.calls) == min(steps, 3)


def test_pause_saves_returned_model_result_then_resumes_without_repeating(pg_case):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH, READ, ANSWER)
    original = generator.generate

    def pause_in_call(system, user):
        result = original(system, user)
        command(store, run_id, "pause")
        return result

    generator.generate = pause_in_call
    run(store, agent, run_id)
    row = store.get(run_id)
    assert row["status"] == "paused" and row["checkpoint"]["phase"] == "model_result"
    assert len(generator.calls) == 1
    clock.now += 10000
    generator.generate = original
    command(store, run_id, "resume", key="resume-key")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "completed" and len(generator.calls) == 3


@pytest.mark.parametrize(
    "boundary", ["before_model_result", "before_dispatch", "before_search_result"]
)
def test_crash_after_result_commit_new_executor_reuses_saved_result(pg_case, boundary):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH, READ, ANSWER)

    def crash(point):
        if point == boundary:
            raise Crash()

    with pytest.raises(Crash):
        run(store, agent, run_id, fault=crash)
    assert len(generator.calls) == 1
    clock.now += 16
    new_store = InvestigationStore(store.database, clock=clock)
    new_store.recover()
    assert new_store.get(run_id)["status"] == "interrupted"
    agent2, generator2 = make_agent(READ, ANSWER)
    agent2 = replace(agent2, clock=clock)
    command(new_store, run_id, "resume")
    run(new_store, agent2, run_id, owner="replacement")
    assert new_store.get(run_id)["status"] == "completed"
    assert len(generator2.calls) == 2
    assert new_store.get(run_id)["response"]["usage"]["model_calls"] == 3


@pytest.mark.parametrize("point", ["model_returned_before_commit", "search_returned_before_commit"])
def test_unknown_external_result_is_not_retried_after_restart(pg_case, point):
    store, agent, _, _, run_id, clock = setup(pg_case, SEARCH, READ, ANSWER)

    def crash(value):
        if value == point:
            raise Crash()

    with pytest.raises(Crash):
        run(store, agent, run_id, fault=crash)
    clock.now += 16
    replacement = InvestigationStore(store.database, clock=clock)
    replacement.recover()
    assert replacement.get(run_id)["reason"] == "call_outcome_unknown"
    assert replacement.get(run_id)["status"] == "unrecoverable"
    assert "unknown" in [a["status"] for a in replacement.attempts(run_id)]
    with pytest.raises(RunConflict, match="run_is_terminal"):
        command(replacement, run_id, "resume")


def test_create_and_command_idempotency_and_parallel_claim(pg_case):
    store, agent, _, executor, run_id, _ = setup(pg_case, SEARCH)
    with ThreadPoolExecutor(8) as pool:
        ids = list(
            pool.map(
                lambda _: executor.create(
                    "create-key",
                    "合成问题",
                    "fake",
                    created_by=pg_case.user_id,
                    library_id=TEST_LIBRARY,
                ),
                range(16),
            )
        )
    assert set(ids) == {run_id}
    with pytest.raises(RunConflict, match="idempotency_conflict"):
        executor.create(
            "create-key", "不同的问题", "fake", created_by=pg_case.user_id, library_id=TEST_LIBRARY
        )
    command(store, run_id, "pause")
    version = store.get(run_id)["version"]
    with ThreadPoolExecutor(8) as pool:
        list(
            pool.map(
                lambda _: store.command(run_id, "resume-key", "resume", version=version), range(16)
            )
        )
    with ThreadPoolExecutor(8) as pool:
        claims = list(
            pool.map(
                lambda n: store.claim(
                    run_id, str(n), agent.profile_fingerprint, "synthetic-snapshot-v1"
                ),
                range(16),
            )
        )
    assert len([c for c in claims if c is not None]) == 1
    with pytest.raises(RunConflict, match="stale_run_version"):
        store.command(run_id, "different-key", "resume", version=version)


def test_outdated_supplement_cannot_answer_later_question(pg_case):
    target = {
        "action": "clarify",
        "reuse_candidate_ids": [1],
        "clarification_preview": PREVIEW,
        "question": "合成环境要升级到哪个版本？",
    }
    store, agent, _, _, run_id, _ = setup(pg_case, SEARCH, CLARIFY, target, ANSWER)
    run(store, agent, run_id)
    first = store.get(run_id)
    command(store, run_id, "supplement", key="answer-1", wait_id=first["wait_id"], text="甲")
    run(store, agent, run_id)
    second = store.get(run_id)
    assert second["wait_id"] != first["wait_id"]
    with pytest.raises(RunConflict, match="stale_clarification"):
        command(store, run_id, "supplement", key="answer-2", wait_id=first["wait_id"], text="乙")
    store.command(
        run_id,
        "answer-1",
        "supplement",
        version=first["version"],
        wait_id=first["wait_id"],
        text="甲",
    )
    assert store.get(run_id)["status"] == "waiting_input"
    assert store.get(run_id)["response"] == second["response"]
    assert store.get(run_id)["wait_id"] == second["wait_id"]
    assert len(second["supplements"]) == 1


def test_cancel_while_blocking_retains_gate_and_discards_answer(pg_case):
    store, _agent, generator, executor, run_id, _ = setup(pg_case, GUIDE)
    entered, release = threading.Event(), threading.Event()
    original = generator.generate

    def block(system, user):
        entered.set()
        assert release.wait(5)
        return original(system, user)

    generator.generate = block
    executor.tick()
    assert entered.wait(5)
    command(store, run_id, "cancel")
    assert store.get(run_id)["status"] == "cancelling"
    assert not executor.admission.try_acquire()
    release.set()
    for _ in range(100):
        if store.get(run_id)["status"] == "cancelled":
            break
        time.sleep(0.02)
    assert store.get(run_id)["status"] == "cancelled"
    assert not store.get(run_id)["response"]


def test_expired_owner_late_result_is_fenced(pg_case):
    store, agent, _, _, run_id, clock = setup(pg_case, SEARCH)
    epoch = store.claim(run_id, "old", agent.profile_fingerprint, "synthetic-snapshot-v1")
    cp = store.get(run_id)["checkpoint"]
    attempt = store.save(run_id, "old", epoch, cp, [], begin="decide")
    clock.now += 16
    InvestigationStore(store.database, clock=clock).recover()
    with pytest.raises(LeaseLost):
        store.save(run_id, "old", epoch, cp, [], complete=attempt, result="late")
    assert store.get(run_id)["reason"] == "call_outcome_unknown"


@pytest.mark.parametrize("changed", ["model", "snapshot"])
def test_mismatching_model_or_snapshot_blocks_resume(pg_case, changed):
    store, agent, _, _, run_id, _ = setup(pg_case, SEARCH)
    command(store, run_id, "pause")
    command(store, run_id, "resume", key="resume-key")
    assert (
        store.claim(
            run_id,
            "new",
            "other" if changed == "model" else agent.profile_fingerprint,
            "other" if changed == "snapshot" else "synthetic-snapshot-v1",
        )
        is None
    )
    assert store.get(run_id)["reason"] == "snapshot_or_model_mismatch"


def test_total_step_and_token_budget_cannot_be_reset_by_supplement(pg_case):
    store, agent, generator, _, run_id, _ = setup(
        pg_case, GUIDE, ANSWER, settings=AgentSettings(max_steps=1)
    )
    run(store, agent, run_id)
    before = store.get(run_id)
    command(store, run_id, "supplement", wait_id=before["wait_id"], text="甲")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "budget_exhausted"
    assert len(generator.calls) == 1
    assert store.get(run_id)["response"]["usage"] == before["response"]["usage"]


def test_active_time_is_cumulative_and_waiting_time_is_excluded(pg_case):
    store, agent, generator, _, run_id, clock = setup(
        pg_case, GUIDE, GUIDE, settings=AgentSettings(max_seconds=5)
    )
    original = generator.generate

    def takes_time(system, user):
        clock.now += 3
        return original(system, user)

    generator.generate = takes_time
    run(store, agent, run_id)
    first = store.get(run_id)
    assert first["active_seconds"] == 3
    clock.now += 10000
    command(store, run_id, "supplement", wait_id=first["wait_id"], text="甲")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "budget_exhausted"
    assert store.get(run_id)["active_seconds"] == 6


def make_app(pg_case: PgCase, *actions: object, fake: FakeRetriever | None = None):
    agent, generator = make_agent(*actions, fake=fake)
    retriever = cast(Any, agent.retriever)
    app = create_app(
        retriever,
        shared=SharedService(
            IdentityStore(pg_case.database),
            {TEST_LIBRARY: LibraryRuntime(retriever, "synthetic-snapshot-v1", {"fake": agent})},
            LOOPBACK_ORIGIN,
        ),
    )
    return app, generator


def login(client: TestClient) -> None:
    assert (
        client.post(
            "/api/session/login",
            json={
                "username": TEST_USER,
                "password": TEST_PASSWORD,
            },
        ).status_code
        == 200
    )


def wait_status(client, run_id, status):
    for _ in range(200):
        row = client.get(f"/api/investigations/{run_id}").json()
        if row["status"] == status:
            return row
        time.sleep(0.02)
    pytest.fail(f"run did not reach {status}: {row}")


def test_real_app_recreation_restore_history_supplement_and_sse_cursor(pg_case):
    app1, first_model = make_app(pg_case, SEARCH, READ, CLARIFY)
    with TestClient(app1) as client:
        login(client)
        assert client.get("/api/capabilities").json()["agent_persistence"]
        payload = {
            "request_id": "create-key",
            "query": "合成问题",
            "model": "fake",
            "library_id": TEST_LIBRARY,
        }
        row = client.post("/api/investigations", json=payload).json()
        run_id = row["run_id"]
        first = wait_status(client, run_id, "waiting_input")
        assert client.post("/api/investigations", json=payload).json()["run_id"] == run_id
        assert len(first_model.calls) == 3
    # New app, executor, generator and connections, using the same PostgreSQL schema.
    app2, second_model = make_app(pg_case, ANSWER)
    with TestClient(app2) as client:
        login(client)
        restored = client.get(f"/api/investigations/{run_id}").json()
        assert restored["wait_id"] == first["wait_id"]
        assert restored["response"]["clarification_preview"] == PREVIEW
        assert restored["response"]["usage"] == first["response"]["usage"]
        assert restored["progress"] == first["progress"]
        assert restored["response"]["sources"] == first["response"]["sources"]
        command_payload = {
            "request_id": "supplement-key",
            "version": restored["version"],
            "wait_id": restored["wait_id"],
            "text": "  甲  ",
        }
        assert (
            client.post(
                f"/api/investigations/{run_id}/supplement", json=command_payload
            ).status_code
            == 200
        )
        final = wait_status(client, run_id, "completed")
        assert len(second_model.calls) == 1
        assert final["supplements"][0]["text"] == "  甲  "
        events = client.get(f"/api/investigations/{run_id}/events").json()["events"]
        assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        stream = client.get(f"/api/investigations/{run_id}/stream?after={first['cursor']}")
        frames = [
            json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")
        ]
        assert [e["seq"] for e in frames] == list(range(first["cursor"] + 1, final["cursor"] + 1))
        repeated = client.get(
            f"/api/investigations/{run_id}/stream", headers={"Last-Event-ID": str(first["cursor"])}
        )
        assert repeated.text == stream.text
        assert len(second_model.calls) == 1
        assert client.get(f"/api/investigations/{run_id}/events?after=9999").status_code == 422
        assert (
            client.post(
                f"/api/investigations/{run_id}/resume",
                json={"request_id": "resume-key", "version": final["version"]},
            ).status_code
            == 409
        )
        assert client.delete(f"/api/investigations/{run_id}").status_code == 200
        assert client.get(f"/api/investigations/{run_id}").status_code == 404


def test_requested_source_is_local_and_survives_app_restart(pg_case):
    app, generator = make_app(pg_case, SEARCH, READ, CLARIFY, fake=FakeRetriever())
    scoped = {
        "request_id": "source-check",
        "query": "合成问题",
        "library_id": TEST_LIBRARY,
        "source_key": "source:doc-b",
    }
    with TestClient(app) as client:
        login(client)
        response = client.post("/api/investigations", json=scoped)
        assert response.status_code == 201
        run_id = response.json()["run_id"]
        row = wait_status(client, run_id, "waiting_input")
        assert row["source_key"] == "source:doc-b"
        assert row["response"]["sources"][0]["text"] == "second passage"
        assert generator.calls[1]["candidates"] == [
            {"id": 1, "title": "", "preview": "second passage"}
        ]
        assert "source:doc-b" not in repr(generator.calls)
        assert client.post("/api/investigations", json=scoped).json()["run_id"] == run_id
        different = client.post(
            "/api/investigations", json={**scoped, "source_key": "source:doc-a"}
        )
        assert different.status_code == 409
    restored, _ = make_app(pg_case, ANSWER, fake=FakeRetriever())
    with TestClient(restored) as client:
        login(client)
        row = client.get(f"/api/investigations/{run_id}").json()
        assert row["source_key"] == "source:doc-b"
        assert (
            client.post(
                f"/api/investigations/{run_id}/supplement",
                json={
                    "request_id": "scope-supplement",
                    "version": row["version"],
                    "wait_id": row["wait_id"],
                    "text": "合成补充",
                },
            ).status_code
            == 200
        )
        row = wait_status(client, run_id, "completed")
        assert row["response"]["blocks"][0]["citations"] == [1]
        assert [item["text"] for item in row["response"]["sources"]] == ["second passage"]


def test_pre_call_pause_wins_transaction_without_charging_unstarted_call(pg_case):
    store, agent, generator, _, run_id, _ = setup(pg_case, SEARCH)
    epoch = store.claim(run_id, "worker", agent.profile_fingerprint, "synthetic-snapshot-v1")
    execution = BoundaryExecution(
        store, agent, run_id, owner="worker", epoch=epoch, shutdown=threading.Event()
    )
    command(store, run_id, "pause")
    execution.model_call()
    saved = store.get(run_id)
    assert saved["status"] == "paused"
    assert unpack(saved["checkpoint"]["state"]).model_calls == 0
    assert not generator.calls and not store.attempts(run_id)


def test_checkpoint_is_json_not_opaque_execution_memory():
    cp = new_checkpoint("合成问题")
    restored = unpack(json.loads(json.dumps(cp))["state"])
    assert restored.question == "合成问题" and not restored.evidence


def test_actual_process_exit_after_model_commit_recovers_from_postgres(pg_case):
    script = """
import os, sys, threading
sys.path.insert(0, "tests")
from conftest import TEST_LIBRARY
from test_agent import SEARCH, make_agent
from zhrag.investigation_store import InvestigationStore
from zhrag.investigation_executor import (
    BoundaryExecution, InvestigationExecutor, InvestigationProfile,
)
from zhrag.postgres import Postgres
from zhrag.service.app import _AdmissionGate
database = Postgres(os.environ["ZHRAG_TEST_DATABASE_URL"], schema=sys.argv[1])
store = InvestigationStore(database, lease=0.5)
agent, _ = make_agent(SEARCH)
profile = InvestigationProfile("synthetic-snapshot-v1", {"fake": agent})
executor = InvestigationExecutor(store, {TEST_LIBRARY: profile}, _AdmissionGate(1))
run_id = executor.create(
    "process-create", "合成问题", "fake", created_by=sys.argv[2], library_id=TEST_LIBRARY,
)
epoch = store.claim(run_id, "dead-process", agent.profile_fingerprint, "synthetic-snapshot-v1")
def crash(point):
    if point == "before_model_result":
        os._exit(17)
BoundaryExecution(store, agent, run_id, owner="dead-process", epoch=epoch,
                  shutdown=threading.Event(), fault=crash).execute()
"""
    result = subprocess.run(
        [sys.executable, "-c", script, pg_case.database.schema, pg_case.user_id],
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 17, result.stderr
    time.sleep(0.6)
    store = InvestigationStore(pg_case.database)
    store.recover()
    with pg_case.database.transaction() as db:
        run_id = db.execute("SELECT id FROM runs").fetchone()["id"]
    assert store.get(run_id)["status"] == "interrupted"
    agent, generator = make_agent(READ, ANSWER)
    command(store, run_id, "resume")
    run(store, agent, run_id, owner="new-process")
    assert len(generator.calls) == 2
    assert store.get(run_id)["status"] == "completed"


def test_completed_search_result_survives_pause_without_duplicate_retrieval(pg_case):
    store, agent, _, _, run_id, _ = setup(pg_case, SEARCH, READ, ANSWER)
    retriever = agent.retriever
    original = retriever.retrieve

    def pause_search(query):
        result = original(query)
        command(store, run_id, "pause")
        return result

    retriever.retrieve = pause_search
    run(store, agent, run_id)
    assert store.get(run_id)["checkpoint"]["phase"] == "search_result"
    command(store, run_id, "resume", key="resume-key")
    run(store, agent, run_id)
    assert retriever.queries == ["first"]
    assert store.get(run_id)["status"] == "completed"


def test_pause_during_review_keeps_draft_and_saved_review_result(pg_case):
    review = {
        "coverage": [{"requirement": "合成问题", "covered": True, "evidence_ids": [1]}],
        "blocks": [
            {
                "block": 1,
                "supported": True,
                "condition_scope_supported": True,
                "evidence_ids": [1],
                "finding": "",
            }
        ],
        "suggested_queries": [],
    }
    store, agent, generator, _, run_id, _ = setup(
        pg_case, SEARCH, READ, ANSWER, review, settings=AgentSettings(review_answers=True)
    )
    original = generator.generate

    def pause_review(system, user):
        result = original(system, user)
        if len(generator.calls) == 4:
            command(store, run_id, "pause")
        return result

    generator.generate = pause_review
    run(store, agent, run_id)
    cp = store.get(run_id)["checkpoint"]
    assert cp["stage"] == "review_answer" and unpack(cp["state"]).pending_answer
    command(store, run_id, "resume", key="resume-key")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "completed" and len(generator.calls) == 4


def test_total_prompt_budget_stays_spent_across_wait(pg_case):
    # Two calls each fit the per-call budget but not this cumulative budget.
    store, agent, generator, _, run_id, _ = setup(
        pg_case, GUIDE, GUIDE, settings=AgentSettings(max_total_prompt_tokens=1100)
    )
    run(store, agent, run_id)
    row = store.get(run_id)
    assert row["status"] == "waiting_input"
    command(store, run_id, "supplement", wait_id=row["wait_id"], text="甲版到乙版" * 200)
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "budget_exhausted"
    assert len(generator.calls) == 1


def test_planning_state_round_trips_and_resume_does_not_replan_without_new_facts(pg_case):
    plan = {
        "requirements": [
            {"id": 1, "kind": "fact", "question_quote": "合成问题", "description": "合成问题"}
        ],
        "facts": [],
    }

    def decision(action, covered=False):
        return {
            "coverage": [
                {
                    "requirement_id": 1,
                    "covered": covered,
                    "evidence": [{"evidence_id": 1, "quote": "合成证据 first"}] if covered else [],
                    "blocks": [1] if covered else [],
                }
            ],
            "dependencies": [],
            "action": action,
        }

    store, agent, generator, _, run_id, _ = setup(
        pg_case,
        plan,
        decision(SEARCH),
        decision(READ),
        decision(ANSWER, True),
        settings=AgentSettings(plan_investigation=True),
    )

    def pause_after_plan(point):
        if point == "before_decision" and len(generator.calls) == 1:
            command(store, run_id, "pause")

    run(store, agent, run_id, fault=pause_after_plan)
    saved = unpack(store.get(run_id)["checkpoint"]["state"])
    assert saved.plan.requirements[0].description == "合成问题"
    command(store, run_id, "resume", key="resume-key")
    run(store, agent, run_id)
    assert store.get(run_id)["status"] == "completed"
    assert len(generator.calls) == 4


def test_late_old_worker_cannot_overwrite_new_executor_after_safe_takeover(pg_case):
    store, agent, _, _, run_id, clock = setup(pg_case, SEARCH, READ, ANSWER)
    epoch = store.claim(run_id, "old", agent.profile_fingerprint, "synthetic-snapshot-v1")
    old_checkpoint = store.get(run_id)["checkpoint"]
    clock.now += 16
    replacement = InvestigationStore(store.database, clock=clock)
    replacement.recover()
    command(replacement, run_id, "resume")
    run(replacement, agent, run_id, owner="new")
    with pytest.raises(LeaseLost):
        store.save(run_id, "old", epoch, old_checkpoint, [], status="paused")
    assert store.get(run_id)["status"] == "completed"


def test_old_worker_cleanup_does_not_remove_new_epoch_heartbeat(pg_case):
    store, agent, _, executor, run_id, _ = setup(pg_case, SEARCH)
    # The replacement is registered between the old worker's final commit and
    # its finally block (possible with admission > 1 and immediate resume).
    executor.active[run_id] = (2, threading.current_thread())
    assert executor.admission.try_acquire()
    executor.admitted.add((run_id, 1))
    executor._work(agent, run_id, 1)
    assert executor.active[run_id][0] == 2
    assert store.get(run_id)["status"] == "queued"


def test_cancelling_waiting_run_keeps_evidence_but_removes_stale_question(pg_case):
    store, agent, _, executor, run_id, _ = setup(pg_case, SEARCH, READ, CLARIFY)
    run(store, agent, run_id)
    command(store, run_id, "cancel")
    view = public_run(executor, run_id)
    assert view["status"] == "cancelled" and view["wait_id"] is None
    assert view["response"]["status"] == "cancelled"
    assert not view["response"]["clarification"]
    assert view["response"]["sources"][0]["citation_id"] == 1


@pytest.mark.parametrize("failure", ["construct", "start", "cancel_during_start"])
def test_worker_start_failure_releases_slot_and_preserves_checkpoint(pg_case, monkeypatch, failure):
    store, _, generator, executor, run_id, clock = setup(pg_case, GUIDE)
    checkpoint = store.get(run_id)["checkpoint"]

    def fail(*args, **kwargs):
        if failure == "cancel_during_start":
            command(store, run_id, "cancel", key="cancel-key")
        raise RuntimeError("cannot start new thread")

    with monkeypatch.context() as patch:
        if failure == "construct":
            patch.setattr(threading, "Thread", fail)
        else:
            patch.setattr(threading.Thread, "start", fail)
        with pytest.raises(RuntimeError, match="cannot start"):
            executor.tick()
    row = store.get(run_id)
    assert row["status"] == ("cancelled" if failure == "cancel_during_start" else "interrupted")
    assert row["owner"] is None and row["lease_until"] is None
    assert row["checkpoint"] == checkpoint and not store.attempts(run_id)
    assert not executor.active and not executor.admitted and executor.admission._active == 0
    clock.now += 100
    executor.tick()
    assert not generator.calls and store.get(run_id)["active_seconds"] == 0
    # A later task can acquire the sole slot and complete normally.
    next_id = executor.create(
        "next-create", "另一合成问题", "fake", created_by=pg_case.user_id, library_id=TEST_LIBRARY
    )
    executor.tick()
    with executor.lock:
        workers = list(executor.active.values())
    for _, worker in workers:
        worker.join(timeout=2)
        assert not worker.is_alive()
    assert store.get(next_id)["status"] == "waiting_input"
    assert executor.admission._active == 0
    if failure != "cancel_during_start":
        command(store, run_id, "cancel", key="later-cancel")
        assert store.get(run_id)["status"] == "cancelled"


def test_dead_worker_is_not_renewed_and_unknown_call_is_not_retried(pg_case):
    store, agent, generator, executor, run_id, clock = setup(pg_case, GUIDE)
    epoch = store.claim(
        run_id, executor.owner, agent.profile_fingerprint, executor.profiles[TEST_LIBRARY].snapshot
    )
    cp = store.get(run_id)["checkpoint"]
    cp["phase"] = "model_call"
    store.save(run_id, executor.owner, epoch, cp, [], begin="decide")
    executor.active[run_id] = (epoch, threading.Thread())
    executor.admitted.add((run_id, epoch))
    assert executor.admission.try_acquire()
    lease = store.get(run_id)["lease_until"]
    clock.now += 10
    executor.tick()
    assert store.get(run_id)["lease_until"] == lease
    assert executor.admission._active == 0 and not executor.active
    clock.now += 6
    executor.tick()
    assert store.get(run_id)["reason"] == "call_outcome_unknown"
    assert not generator.calls


def test_start_failure_cleanup_cannot_overwrite_replacement_epoch(pg_case, monkeypatch):
    store, agent, _, executor, run_id, clock = setup(pg_case, GUIDE)

    def fail_after_takeover(_thread):
        clock.now += 16
        store.recover()
        command(store, run_id, "resume", key="replacement-resume")
        store.claim(
            run_id,
            "replacement",
            agent.profile_fingerprint,
            executor.profiles[TEST_LIBRARY].snapshot,
        )
        raise RuntimeError("cannot start new thread")

    monkeypatch.setattr(threading.Thread, "start", fail_after_takeover)
    with pytest.raises(RuntimeError):
        executor.tick()
    assert store.get(run_id)["owner"] == "replacement"
    assert store.get(run_id)["status"] == "running"
    assert not executor.active and executor.admission._active == 0


@pytest.mark.parametrize("finish_before_close", [True, False])
def test_shutdown_preserves_returned_result_and_bounds_blocking_worker(
    pg_case, finish_before_close
):
    store, _, generator, executor, run_id, _ = setup(pg_case, GUIDE)
    entered, release = threading.Event(), threading.Event()
    original = generator.generate

    def block(system, user):
        entered.set()
        assert release.wait(5)
        return original(system, user)

    generator.generate = block
    executor.tick()
    assert entered.wait(2)
    worker = executor.active[run_id][1]
    try:
        executor.begin_shutdown()
        if finish_before_close:
            release.set()
        executor.close(timeout=2 if finish_before_close else 0)
        if not finish_before_close:
            assert worker.is_alive() and executor.admission._active == 1
        # No dispatch or lease extension after shutdown starts.
        lease = store.get(run_id)["lease_until"]
        executor.tick()
        assert store.get(run_id)["lease_until"] == lease
    finally:
        release.set()
        worker.join(timeout=2)
    assert not worker.is_alive() and executor.admission._active == 0
    row = store.get(run_id)
    assert row["status"] == "paused" and row["reason"] == "service_shutdown"
    assert row["checkpoint"]["phase"] == "model_result" and len(generator.calls) == 1


def test_old_checkpoint_can_be_read_without_adaptive_fields():
    cp = new_checkpoint("合成问题")
    for key in (
        "intent",
        "intent_turn",
        "current_candidates",
        "current_successes",
        "current_searches",
        "correction_pending",
        "output_retries",
        "output_feedback",
    ):
        del cp["state"]["fields"][key]
    state = unpack(cp["state"])
    assert state.intent is None and not state.current_candidates
    assert state.output_retries == 0 and state.output_feedback is None
    state.supplements = ({"question": "查什么？", "reply": "天气"},)
    assert state.full_question == "合成问题\n补充问题：查什么？\n用户补充：天气"


def test_paused_invalid_model_result_is_reused_before_output_correction(pg_case):
    store, agent, generator, executor, run_id, _ = setup(pg_case, SEARCH, READ, FLAT_ANSWER, ANSWER)
    original = generator.generate

    def pause_after_invalid_output(system, user):
        result = original(system, user)
        if len(generator.calls) == 3:
            command(store, run_id, "pause")
        return result

    generator.generate = pause_after_invalid_output
    run(store, agent, run_id)
    row = store.get(run_id)
    assert row["status"] == "paused" and row["checkpoint"]["phase"] == "model_result"
    assert len(generator.calls) == 3
    command(store, run_id, "resume", key="resume-output")
    run(store, agent, run_id)
    view = public_run(executor, run_id)
    assert view["status"] == "completed" and len(generator.calls) == 4
    assert view["response"]["usage"]["model_calls"] == 4
    assert view["response"]["usage"]["search_calls"] == 1
    assert view["response"]["usage"]["read_calls"] == 1
    assert generator.calls[-1]["output_validation"]["reason"] == "answer_wrapper"
    assert "PRIVATE_REJECTED" not in json.dumps(view, ensure_ascii=False)


def test_saved_output_correction_survives_new_executor_without_reset(pg_case):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH, READ, FLAT_ANSWER, ANSWER)

    def crash_after_correction(point):
        if point == "before_decision":
            state = unpack(store.get(run_id)["checkpoint"]["state"])
            if state.output_retries:
                raise Crash()

    with pytest.raises(Crash):
        run(store, agent, run_id, fault=crash_after_correction)
    saved = unpack(store.get(run_id)["checkpoint"]["state"])
    assert saved.output_retries == 1 and saved.output_feedback["reason"] == "answer_wrapper"
    assert len(generator.calls) == 3
    clock.now += 16
    replacement = InvestigationStore(store.database, clock=clock)
    replacement.recover()
    agent2, generator2 = make_agent(FLAT_ANSWER, FLAT_ANSWER, ANSWER)
    agent2 = replace(agent2, clock=clock)
    command(replacement, run_id, "resume")
    run(replacement, agent2, run_id, owner="output-replacement")
    row = replacement.get(run_id)
    assert row["reason"] == "invalid_action" and len(generator2.calls) == 2
    assert generator2.calls[0]["output_validation"]["retry"] == 1
    assert generator2.calls[1]["output_validation"]["retry"] == 2
    assert row["response"]["usage"]["model_calls"] == 5
    assert row["response"]["usage"]["search_calls"] == 1


def test_supplement_preserves_cumulative_output_retry_allowance(pg_case):
    store, agent, generator, _, run_id, _ = setup(
        pg_case,
        SEARCH,
        "{}",
        CLARIFY,
        {**READ, "intent": "proceed"},
        FLAT_ANSWER,
        FLAT_ANSWER,
        ANSWER,
    )
    run(store, agent, run_id)
    row = store.get(run_id)
    state = unpack(row["checkpoint"]["state"])
    assert row["status"] == "waiting_input" and state.output_retries == 1
    assert state.output_feedback is None
    command(store, run_id, "supplement", wait_id=row["wait_id"], text="所有")
    run(store, agent, run_id)
    row = store.get(run_id)
    assert row["reason"] == "invalid_action" and len(generator.calls) == 6
    assert "output_validation" not in generator.calls[3]
    assert generator.calls[-1]["output_validation"]["retry"] == 2


def test_unknown_output_correction_result_is_not_reissued(pg_case):
    store, agent, generator, _, run_id, clock = setup(pg_case, SEARCH, READ, FLAT_ANSWER, ANSWER)

    def crash_on_correction_return(point):
        if point == "model_returned_before_commit" and len(generator.calls) == 4:
            raise Crash()

    with pytest.raises(Crash):
        run(store, agent, run_id, fault=crash_on_correction_return)
    clock.now += 16
    replacement = InvestigationStore(store.database, clock=clock)
    replacement.recover()
    row = replacement.get(run_id)
    assert row["status"] == "unrecoverable" and row["reason"] == "call_outcome_unknown"
    assert len(generator.calls) == 4


@pytest.mark.parametrize("reply", ["第二个", "所有", "我也不知道"])
def test_preview_order_survives_wait_and_binds_review_without_new_search(pg_case, reply):
    ids = (2,) if reply == "第二个" else (1, 2)
    reads = [{"action": "read_passage", "evidence_id": i} for i in ids]
    reads[0]["intent"] = "open" if reply == "第二个" else "proceed"
    answer = {
        "action": "answer",
        "answer": {"answerable": True, "blocks": [{"text": "合成结论", "citations": list(ids)}]},
    }
    store, agent, generator, executor, run_id, clock = setup(
        pg_case,
        SEARCH,
        ASK_TYPE,
        *reads,
        answer,
        feedback(ids=ids),
        settings=AgentSettings(review_answers=True),
    )
    retriever = PasswordRetriever()
    agent = replace(agent, retriever=retriever)
    run(store, agent, run_id)
    waiting = public_run(executor, run_id)
    assert waiting["response"]["clarification_preview"] == DIRECTIONS
    assert waiting["response"]["sources"] == waiting["response"]["blocks"] == []
    restored = InvestigationStore(store.database, clock=clock)
    pending = restored.get(run_id)
    assert pending["wait_id"] == waiting["wait_id"]
    assert pending["response"]["clarification_preview"] == DIRECTIONS
    assert len(generator.calls) == 2
    for _ in range(2):
        restored.command(
            run_id,
            "answer-key",
            "supplement",
            version=pending["version"],
            wait_id=pending["wait_id"],
            text=reply,
        )
    row = restored.get(run_id)
    assert row["response"] is None and row["wait_id"] is None
    assert row["supplements"] == [
        {
            "text": reply,
            "question": ASK_TYPE["question"],
            "wait_id": pending["wait_id"],
            "clarification_preview": DIRECTIONS,
        }
    ]
    run(restored, agent, run_id)
    done = restored.get(run_id)
    assert done["status"] == "completed"
    assert "clarification_preview" not in done["response"]
    assert done["response"]["blocks"][0]["citations"] == list(ids)
    assert retriever.queries == ["first"]
    assert done["response"]["usage"]["model_calls"] == 4 + len(ids)
    assert (
        done["response"]["usage"]["prompt_estimated_tokens"]
        > waiting["response"]["usage"]["prompt_estimated_tokens"]
    )
    assert generator.calls[2]["supplements"][0]["clarification_preview"] == DIRECTIONS
    assert "intent" not in generator.calls[2]
    question = generator.calls[-1]["question"]
    assert (
        question.index("1. 登录口令")
        < question.index("2. 动态口令")
        < question.index("用户补充：" + reply)
    )


@pytest.mark.parametrize("id_to_show", [1, 2])
def test_new_scope_cannot_relabel_old_results_as_new_matches(pg_case, id_to_show):
    next_question = {
        "action": "clarify",
        "question": "实际报错是什么？",
        "clarification_preview": [{**PREVIEW[0], "candidate_ids": [id_to_show]}],
    }
    store, agent, generator, _, run_id, _ = setup(
        pg_case, SEARCH, READ, CLARIFY, {"action": "search_docs", "query": "新系统"}, next_question
    )
    run(store, agent, run_id)
    first = store.get(run_id)
    command(store, run_id, "supplement", wait_id=first["wait_id"], text="新系统")
    run(store, agent, run_id)
    result = store.get(run_id)
    assert result["response"]["usage"]["search_calls"] == 2
    assert generator.calls[-1]["evidence"][0]["id"] == 1
    if id_to_show == 1:
        assert result["reason"] == "invalid_action" and not result["wait_id"]
        assert next_question["question"] not in repr(result["response"])
    else:
        assert result["status"] == "waiting_input"
        assert result["response"]["clarification_preview"] == next_question["clarification_preview"]


def test_reordered_preview_does_not_make_an_answered_question_new(pg_case):
    repeat = {**ASK_TYPE, "reuse_candidate_ids": [1, 2], "clarification_preview": DIRECTIONS[::-1]}
    store, agent, generator, _, run_id, _ = setup(pg_case, SEARCH, ASK_TYPE, repeat, READ, ANSWER)
    agent = replace(agent, retriever=PasswordRetriever())
    run(store, agent, run_id)
    command(store, run_id, "supplement", wait_id=store.get(run_id)["wait_id"], text="登录口令")
    run(store, agent, run_id)
    assert generator.calls[3]["repeated_clarification"]
    assert store.get(run_id)["status"] == "completed"


def test_replay_preserves_proceed_after_a_blocked_question(pg_case):
    store, agent, generator, executor, run_id, clock = setup(
        pg_case, {**SEARCH, "intent": "proceed"}, CLARIFY, READ, ANSWER
    )

    def crash(point):
        if point == "before_decision" and len(generator.calls) == 2:
            raise Crash()

    with pytest.raises(Crash):
        run(store, agent, run_id, fault=crash)
    clock.now += 16
    store.recover()
    command(store, run_id, "resume")
    run(store, agent, run_id, owner="replacement")
    final = public_run(executor, run_id)
    assert generator.calls[2]["intent"] == "proceed"
    assert final["status"] == "completed" and not final["wait_id"]
    assert final["response"]["usage"]["search_calls"] == 1
    assert CLARIFY["question"] not in repr(final)


def test_incompatible_deployment_does_not_consume_wait(pg_case):
    app, _ = make_app(pg_case, SEARCH, CLARIFY)
    with TestClient(app) as client:
        login(client)
        run_id = client.post(
            "/api/investigations",
            json={"request_id": "initial-request", "query": "合成问题", "library_id": TEST_LIBRARY},
        ).json()["run_id"]
        waiting = wait_status(client, run_id, "waiting_input")
    newer, generator = make_app(pg_case, ANSWER)
    generator.profile_fingerprint = "b" * 64
    with TestClient(newer) as client:
        login(client)
        url = f"/api/investigations/{run_id}"
        result = client.post(
            url + "/supplement",
            json={
                "request_id": "incompatible",
                "version": waiting["version"],
                "wait_id": waiting["wait_id"],
                "text": "所有",
            },
        )
        assert result.status_code == 409 and result.json()["code"] == "snapshot_or_model_mismatch"
        restored = client.get(url).json()
        assert restored["wait_id"] == waiting["wait_id"]
        assert restored["response"] == waiting["response"]
        assert restored["supplements"] == [] and not generator.calls
