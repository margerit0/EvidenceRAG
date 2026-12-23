"""Synthetic tests for library scope, immutable versions and authorization."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from conftest import LOOPBACK_ORIGIN, TEST_LIBRARY, TEST_PASSWORD, TEST_USER
from test_agent import ABSTAIN, READ, SEARCH, make_agent
from zhrag.access_control import access_control
from zhrag.identity import AccessDenied, IdentityStore
from zhrag.investigation_executor import InvestigationExecutor
from zhrag.investigation_store import InvestigationStore, RunConflict
from zhrag.service.access import LibraryRuntime, SharedService
from zhrag.service.app import _AdmissionGate, create_app
from zhrag.service.investigation_scope import all_library_profile, historical_profile, select_all
from zhrag.service.investigations import public_run


def runtime(*actions, version="v1"):
    agent, generator = make_agent(*actions)
    return LibraryRuntime(
        agent.retriever, "snapshot-" + version, {"fake": agent}, version
    ), generator


def test_all_library_retrieval_keeps_colliding_ids_and_both_libraries():
    first, _ = runtime()
    second, _ = runtime()
    profile = all_library_profile({"b": second, "a": first})
    rows = profile.models["fake"].retriever.retrieve("same-id").passages
    assert [row.passage.doc_id for row in rows] == ["a:same-id", "b:same-id"]
    assert [row.passage.metadata["investigation_library_id"] for row in rows] == ["a", "b"]
    assert all(row.passage.metadata["investigation_doc_id"] == "same-id" for row in rows)
    assert profile.libraries == {"a": ("snapshot-v1", "v1"), "b": ("snapshot-v1", "v1")}


def test_all_library_retrieval_rechecks_access_before_each_library():
    first, _ = runtime()
    second, _ = runtime()
    profile = all_library_profile({"a": first, "b": second})
    checks = []

    def authorize():
        checks.append(True)
        if len(checks) == 2:
            raise AccessDenied("library")

    with access_control(authorize), pytest.raises(AccessDenied):
        profile.models["fake"].retriever.retrieve("same-id")
    assert first.retriever.queries == ["same-id"]
    assert second.retriever.queries == []


def test_historical_all_library_profile_uses_each_original_version():
    first, _ = runtime()
    second, _ = runtime(version="v2")
    original = all_library_profile({"a": first, "b": second})
    calls = []

    def historical(key, version, snapshot):
        calls.append((key, version, snapshot))
        return {"a": first, "b": second}[key]

    shared = SharedService(
        SimpleNamespace(), {"a": first, "b": second}, LOOPBACK_ORIGIN, historical_runtime=historical
    )
    restored = historical_profile(shared, "a", None, original.snapshot)
    assert restored.snapshot == original.snapshot
    assert calls == [("a", "v1", "snapshot-v1"), ("b", "v2", "snapshot-v2")]
    assert (
        restored.models["fake"].profile_fingerprint == original.models["fake"].profile_fingerprint
    )


def test_all_library_selection_excludes_unpublished_and_invisible_libraries():
    published, _ = runtime()
    unpublished = replace(published, version=None)
    identity = SimpleNamespace(
        visible_libraries=lambda actor: [{"id": "published"}, {"id": "empty"}],
        authorize=lambda actor, key: None,
    )
    shared = SharedService(
        identity,
        {"published": published, "empty": unpublished, "private": published},
        LOOPBACK_ORIGIN,
        current_runtime=lambda key: {"published": published, "empty": unpublished}[key],
    )
    assert select_all(shared, SimpleNamespace()) == {"published": published}
    empty = replace(shared, current_runtime=lambda key: unpublished)
    with pytest.raises(RunConflict, match="no_published_libraries"):
        select_all(empty, SimpleNamespace())


def test_all_library_create_lists_scope_and_reads_cross_library_evidence(pg_case):
    identity = IdentityStore(pg_case.database)
    identity.create_library("other", "第二个合成库", all_users=True)
    first, generator = runtime(
        SEARCH,
        READ,
        {"action": "read_passage", "evidence_id": 2},
        {
            "action": "answer",
            "answer": {"answerable": True, "blocks": [{"text": "合成答案", "citations": [1, 2]}]},
        },
        version="unused",
    )
    first = replace(first, version=None)
    second = replace(runtime()[0], version=None)
    shared = SharedService(identity, {"other": first, TEST_LIBRARY: second}, LOOPBACK_ORIGIN)
    app = create_app(first.retriever, shared=shared)
    client = TestClient(app)
    assert (
        client.post(
            "/api/session/login", json={"username": TEST_USER, "password": TEST_PASSWORD}
        ).status_code
        == 200
    )
    response = client.post(
        "/api/investigations", json={"request_id": "scope-create", "query": "合成问题"}
    )
    assert response.status_code == 201, response.text
    view = response.json()
    assert view["all_libraries"] is True
    executor = app.state.investigations
    profile = historical_profile(
        shared, view["library_id"], None, executor.store.get(view["run_id"])["snapshot"]
    )
    executor._work(
        profile.models["fake"],
        view["run_id"],
        executor.store.claim(
            view["run_id"],
            executor.owner,
            profile.models["fake"].profile_fingerprint,
            profile.snapshot,
        ),
    )
    completed = client.get("/api/investigations/" + view["run_id"]).json()
    assert completed["status"] == "completed", completed
    assert {source["library_id"] for source in completed["response"]["sources"]} == {
        "other",
        TEST_LIBRARY,
    }
    assert len(generator.calls) == 4
    assert client.get("/api/investigations").json()["runs"][0]["all_libraries"] is True
    single = client.post(
        "/api/investigations",
        json={"request_id": "single-create", "query": "单库", "library_id": TEST_LIBRARY},
    )
    assert single.status_code == 201 and single.json()["all_libraries"] is False


def test_all_library_revocation_hides_history_events_and_blocks_worker(pg_case):
    identity = IdentityStore(pg_case.database)
    identity.create_library("other", "第二个合成库", all_users=True)
    token = identity.sign_in(TEST_USER, TEST_PASSWORD, "scope-login")
    actor = identity.authenticate(token)
    first = replace(runtime(ABSTAIN)[0], version=None)
    profile = all_library_profile({"other": first, TEST_LIBRARY: first})
    store = InvestigationStore(pg_case.database)
    executor = InvestigationExecutor(store, {"other": profile}, _AdmissionGate(1))
    run_id = executor.create(
        "scope-revoke",
        "合成问题",
        "fake",
        library_id="other",
        created_by=pg_case.user_id,
        selected=profile,
        actor=actor,
    )
    assert store.list_runs(actor)
    with pg_case.database.transaction() as db:
        db.execute("UPDATE libraries SET all_users=false WHERE id=%s", (TEST_LIBRARY,))
        store.fence_access(db, pg_case.user_id, TEST_LIBRARY)
    assert store.get(run_id)["status"] == "paused"
    assert store.list_runs(actor) == []
    with pytest.raises(AccessDenied):
        public_run(executor, run_id, actor=actor)
    with pytest.raises(AccessDenied):
        store.event_page(actor, run_id, 0)
    assert (
        store.claim(run_id, "worker", profile.models["fake"].profile_fingerprint, profile.snapshot)
        is None
    )
