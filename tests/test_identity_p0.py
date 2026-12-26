"""Two-account pilot with real local sessions and PostgreSQL, using offline providers."""

from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from zhrag.identity import IdentityStore
from zhrag.investigation_store import InvestigationStore, LeaseLost
from zhrag.postgres import Postgres
from zhrag.service.identity_demo import (
    PILOT_A,
    PILOT_ADMIN,
    PILOT_B,
    PILOT_CLAUSE,
    PILOT_PASSWORD,
    PILOT_QUESTION,
    PUBLIC_LIBRARY,
    TEAM_LIBRARY,
    CapturedInputs,
    create_pilot_app,
    seed_pilot,
)

ORIGIN = "http://127.0.0.1"


def login(client: TestClient, username: str, password: str = PILOT_PASSWORD):
    return client.post("/api/session/login", json={"username": username, "password": password})


def payload(library_id: str, *, query: str = PILOT_QUESTION) -> dict[str, str]:
    return {"library_id": library_id, "query": query}


def start(client: TestClient, library_id: str, key: str, **kwargs: Any) -> dict[str, Any]:
    response = client.post(
        "/api/investigations",
        json={**payload(library_id, **kwargs), "request_id": key},
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


def wait_run(client: TestClient, path: str, status: str) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = client.get(path)
        assert response.status_code == 200
        if response.json()["status"] == status:
            return dict(response.json())
        time.sleep(0.025)
    raise AssertionError(f"investigation did not reach {status}")


def test_cross_library_search_synthesis_and_revocation(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    capture = CapturedInputs()
    app = create_pilot_app(pg_database, ORIGIN, captured=capture)
    route = "/api/cross-library-searches"
    both = {"query": PILOT_QUESTION, "library_ids": [TEAM_LIBRARY, PUBLIC_LIBRARY]}
    public = {**both, "library_ids": [PUBLIC_LIBRARY]}
    with (
        TestClient(app, base_url=ORIGIN) as reader,
        TestClient(app, base_url=ORIGIN) as guest,
        TestClient(app, base_url=ORIGIN) as admin,
    ):
        assert guest.post(route, json=both).status_code == 401
        assert login(guest, PILOT_A).status_code == 200
        assert login(reader, PILOT_B).status_code == 200
        assert login(admin, PILOT_ADMIN).status_code == 200
        assert guest.post(route, json=both).status_code == 403
        assert admin.post(route, json=both).status_code == 403
        duplicates = {**both, "library_ids": [PUBLIC_LIBRARY, PUBLIC_LIBRARY]}
        assert reader.post(route, json=duplicates).status_code == 422
        assert not capture.vector_operations and not capture.rerank and not capture.model

        found = reader.post(route, json=both)
        assert found.status_code == 200 and found.headers["cache-control"] == "no-store"
        result = found.json()
        assert [(hit["library_name"], hit["title"]) for hit in result["hits"]] == [
            ("全员资料库", "备份概览"),
            ("团队手册库", "星桥团队备份制度"),
        ]
        assert PILOT_CLAUSE in result["hits"][1]["text"]
        assert len(capture.rerank) == 2 and not capture.model
        search_url = f"{route}/{result['search_id']}"
        private_hit = search_url + "/hits/2"
        assert reader.get(private_hit).json()["text"] == result["hits"][1]["text"]
        assert guest.get(private_hit).status_code == 404
        assert guest.post(search_url + "/answer").status_code == 404
        assert reader.get(search_url + "/hits/0").status_code == 404
        answer = reader.post(search_url + "/answer")
        assert answer.status_code == 200
        assert [block["citations"] for block in answer.json()["blocks"]] == [[1], [2]]
        assert PILOT_CLAUSE in answer.text
        assert len(capture.rerank) == 2 and len(capture.model) == 1
        prompt = json.loads(capture.model[0])
        assert [row["library_id"] for row in prompt["evidence"]] == [PUBLIC_LIBRARY, TEAM_LIBRARY]
        assert [row["text"] for row in prompt["evidence"]] == [
            hit["text"] for hit in result["hits"]
        ]

        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        assert admin.delete(member).status_code == 204
        calls = (len(capture.vector_operations), len(capture.rerank), len(capture.model))
        denied = [
            reader.post(route, json=both),
            reader.post(search_url + "/answer"),
            reader.get(private_hit),
            reader.get(private_hit + "/document"),
            reader.get(private_hit + "/original"),
        ]
        assert all(
            response.status_code == 403 and PILOT_CLAUSE not in response.text for response in denied
        )
        assert calls == (len(capture.vector_operations), len(capture.rerank), len(capture.model))
        assert reader.get(search_url + "/hits/1").status_code == 200
        found = reader.post(route, json=public)
        assert found.status_code == 200 and PILOT_CLAUSE not in found.text
        answer = reader.post(f"{route}/{found.json()['search_id']}/answer")
        assert answer.status_code == 200 and PILOT_CLAUSE not in answer.text
        assert PILOT_CLAUSE not in capture.model[-1]


@pytest.mark.parametrize("boundary", ["fetch", "generation"])
def test_cross_library_revocation_during_synthesis(pg_database: Postgres, boundary: str) -> None:
    ids = seed_pilot(pg_database)
    entered, finish = threading.Event(), threading.Event()

    def hold() -> None:
        entered.set()
        assert finish.wait(10)

    class BlockingFetch(list[tuple[str, str, tuple[str, ...]]]):
        def append(self, value: tuple[str, str, tuple[str, ...]]) -> None:
            super().append(value)
            if armed and value[:2] == (TEAM_LIBRARY, "fetch"):
                hold()

    class BlockingModel(list[str]):
        def append(self, value: str) -> None:
            super().append(value)
            hold()

    armed = False
    capture = CapturedInputs(
        vector_operations=BlockingFetch() if boundary == "fetch" else [],
        model=BlockingModel() if boundary == "generation" else [],
    )
    app = create_pilot_app(pg_database, ORIGIN, captured=capture)
    route = "/api/cross-library-searches"
    with (
        TestClient(app, base_url=ORIGIN) as reader,
        TestClient(app, base_url=ORIGIN) as admin,
        ThreadPoolExecutor(1) as pool,
    ):
        assert login(reader, PILOT_B).status_code == 200
        assert login(admin, PILOT_ADMIN).status_code == 200
        search = reader.post(
            route, json={"query": PILOT_QUESTION, "library_ids": [PUBLIC_LIBRARY, TEAM_LIBRARY]}
        )
        assert search.status_code == 200
        armed = True
        pending = pool.submit(reader.post, f"{route}/{search.json()['search_id']}/answer")
        try:
            assert entered.wait(10)
            member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
            assert admin.delete(member).status_code == 204
        finally:
            finish.set()
        denied = pending.result(10)
        assert denied.status_code == 403 and PILOT_CLAUSE not in denied.text
        assert len(capture.model) == int(boundary == "generation")


def test_quick_answers_retrieve_again_and_scope_history_and_feedback(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    capture = CapturedInputs()
    app = create_pilot_app(pg_database, ORIGIN, captured=capture)
    route = "/api/quick-answers"
    with (
        TestClient(app, base_url=ORIGIN) as reader,
        TestClient(app, base_url=ORIGIN) as guest,
        TestClient(app, base_url=ORIGIN) as admin,
    ):
        assert guest.post(route, json=payload(TEAM_LIBRARY)).status_code == 401
        assert login(guest, PILOT_A).status_code == 200
        assert login(reader, PILOT_B).status_code == 200
        assert login(admin, PILOT_ADMIN).status_code == 200

        first = reader.post(route, json=payload(TEAM_LIBRARY))
        assert first.status_code == 200
        original = first.json()
        assert original["status"] == "answered" and original["library_snapshot"]
        assert PILOT_CLAUSE in original["sources"][0]["text"]
        assert "conversation" not in json.loads(capture.model[-1])
        previous = original["turn_id"]

        question = "它每周哪天执行？"
        follow_up = {**payload(TEAM_LIBRARY, query=question), "previous_turn_id": previous}
        second = reader.post(route, json=follow_up)
        assert second.status_code == 200
        assert second.json()["turn_id"] != previous
        assert second.json()["sources"] == original["sources"]
        assert len(capture.rerank) == len(capture.model) == 2
        assert question in capture.rerank[-1][0] and PILOT_QUESTION in capture.rerank[-1][0]
        prompt = json.loads(capture.model[-1])
        assert prompt["question"] == question
        assert prompt["conversation"][0]["question"] == PILOT_QUESTION
        assert PILOT_CLAUSE in prompt["conversation"][0]["answer"]
        assert PILOT_CLAUSE in prompt["evidence"][0]["text"]

        feedback = f"{route}/{previous}/feedback"
        assert guest.put(feedback, json={"reason": "unsupported_citation"}).status_code == 404
        cross_library = {**follow_up, "library_id": PUBLIC_LIBRARY}
        assert reader.post(route, json=cross_library).status_code == 404
        assert guest.post(route, json=follow_up).status_code == 403
        assert len(capture.rerank) == len(capture.model) == 2
        assert reader.put(feedback, json={"reason": "incorrect_answer"}).status_code == 204
        for _ in range(2):
            assert reader.put(feedback, json={"reason": "unsupported_citation"}).status_code == 204

        with pg_database.transaction() as db:
            rows = db.execute(
                "SELECT id, previous_turn_id, result, feedback FROM quick_answer_turns "
                "ORDER BY created_at"
            ).fetchall()
            assert len(rows) == 2
            assert rows[0]["result"] == original
            assert rows[0]["feedback"] == "unsupported_citation"
            assert rows[1]["previous_turn_id"] == rows[0]["id"]
            events = db.execute(
                "SELECT resource_id FROM audit_events WHERE action='quick_answer.feedback'"
            ).fetchall()
            assert events == [{"resource_id": previous}] * 2

        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        assert admin.delete(member).status_code == 204
        assert reader.put(feedback, json={"reason": "incorrect_answer"}).status_code == 403
        assert reader.post(route, json=follow_up).status_code == 403
        assert len(capture.model) == 2


def test_quick_answer_preview_requires_current_access(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    app = create_pilot_app(pg_database, ORIGIN)
    route = "/api/quick-answers"
    with (
        TestClient(app, base_url=ORIGIN) as reader,
        TestClient(app, base_url=ORIGIN) as guest,
        TestClient(app, base_url=ORIGIN) as admin,
    ):
        assert login(reader, PILOT_B).status_code == 200
        assert login(admin, PILOT_ADMIN).status_code == 200
        original = reader.post(route, json=payload(TEAM_LIBRARY)).json()
        citation = f"{route}/{original['turn_id']}/citations"
        preview = reader.get(f"{citation}/1")
        assert preview.status_code == 200 and preview.json() == original["sources"][0]
        assert preview.headers["cache-control"] == "no-store"
        assert reader.get(f"{citation}/999").status_code == 404
        assert guest.get(f"{citation}/1").status_code == 401
        assert login(guest, PILOT_A).status_code == 200
        assert guest.get(f"{citation}/1").status_code == 404
        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        assert admin.delete(member).status_code == 204
        denied = reader.get(f"{citation}/1")
        assert denied.status_code == 403 and PILOT_CLAUSE not in denied.text


def test_quick_answer_retry_replays_across_workers(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    entered, finish = threading.Event(), threading.Event()

    class BlockingModelInputs(list[str]):
        def append(self, item: str) -> None:
            super().append(item)
            entered.set()
            assert finish.wait(10)

    capture = CapturedInputs(model=BlockingModelInputs())
    primary = create_pilot_app(pg_database, ORIGIN, captured=capture)
    restarted_capture = CapturedInputs()
    retry_worker = create_pilot_app(pg_database, ORIGIN, captured=restarted_capture)
    route = "/api/quick-answers"
    data = {**payload(TEAM_LIBRARY), "request_id": str(uuid.uuid4())}
    with (
        TestClient(primary, base_url=ORIGIN) as first,
        TestClient(retry_worker, base_url=ORIGIN) as retry,
        TestClient(retry_worker, base_url=ORIGIN) as guest,
        TestClient(retry_worker, base_url=ORIGIN) as admin,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        assert login(first, PILOT_B).status_code == 200
        assert login(retry, PILOT_B).status_code == 200
        assert login(guest, PILOT_A).status_code == 200
        assert login(admin, PILOT_ADMIN).status_code == 200
        pending = pool.submit(first.post, route, json=data)
        try:
            assert entered.wait(10)
            in_progress = retry.post(route, json=data)
            assert in_progress.status_code == 409
            assert in_progress.json()["code"] == "quick_answer_in_progress"
        finally:
            finish.set()
        original = pending.result(timeout=10)
        assert original.status_code == 200
        replay = retry.post(route, json=data)
        assert replay.status_code == 200 and replay.json() == original.json()
        assert len(capture.model) == len(capture.rerank) == 1
        assert not restarted_capture.vector_operations and not restarted_capture.model

        for change in (
            {"query": "另一个问题"},
            {"top_k": 1},
            {"previous_turn_id": original.json()["turn_id"]},
            {"library_id": PUBLIC_LIBRARY},
        ):
            conflict = retry.post(route, json={**data, **change})
            assert conflict.status_code == 409
            assert conflict.json()["detail"]["code"] == "quick_answer_request_conflict"

        other = guest.post(route, json={**data, "library_id": PUBLIC_LIBRARY})
        assert other.status_code == 200 and other.json()["turn_id"] != original.json()["turn_id"]
        assert PILOT_CLAUSE not in other.text
        with pg_database.transaction() as db:
            rows = db.execute(
                "SELECT id FROM quick_answer_turns WHERE created_by=%s", (ids[PILOT_B],)
            ).fetchall()
            assert [str(row["id"]) for row in rows] == [original.json()["turn_id"]]

        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        assert admin.delete(member).status_code == 204
        denied = retry.post(route, json=data)
        assert denied.status_code == 403 and PILOT_CLAUSE not in denied.text
        assert len(restarted_capture.model) == 1


def test_library_scope_and_shared_investigation_routes(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    capture = CapturedInputs()
    app = create_pilot_app(pg_database, ORIGIN, captured=capture)
    with TestClient(app, base_url=ORIGIN) as a, TestClient(app, base_url=ORIGIN) as b:
        assert a.get("/api/capabilities").json()["identity_required"]
        for endpoint in ("/api/search", "/api/ask", "/api/investigate", "/api/investigate/stream"):
            assert a.post(endpoint, json=payload(TEAM_LIBRARY)).status_code == 401
        assert a.get("/api/investigations").status_code == 401
        assert login(a, PILOT_A).status_code == 200
        assert a.get("/api/admin/audit").status_code == 403
        assert a.post("/api/search", json={"query": PILOT_QUESTION}).status_code == 403
        for endpoint in ("/api/search", "/api/ask", "/api/investigate", "/api/investigate/stream"):
            assert a.post(endpoint, json=payload(TEAM_LIBRARY)).status_code == 403
        assert (
            a.post(
                "/api/investigations",
                json={**payload(TEAM_LIBRARY), "request_id": "shared-create-key"},
            ).status_code
            == 403
        )
        assert not capture.vector_operations and not capture.rerank and not capture.model

        for endpoint in ("/api/search", "/api/ask", "/api/investigate", "/api/investigate/stream"):
            result = a.post(endpoint, json=payload(PUBLIC_LIBRARY))
            assert result.status_code == 200 and PILOT_CLAUSE not in result.text
        a_run = start(a, PUBLIC_LIBRARY, "shared-create-key")
        a_path = f"/api/investigations/{a_run['run_id']}"
        assert wait_run(a, a_path, "completed")["created_by"] == ids[PILOT_A]
        assert capture.rerank and capture.model
        assert all(PILOT_CLAUSE not in str(item) for item in [*capture.rerank, *capture.model])
        assert {item[0] for item in capture.vector_operations} == {PUBLIC_LIBRARY}
        assert {item[1] for item in capture.vector_operations} == {"dense", "sparse", "fetch"}

        assert login(b, PILOT_B).status_code == 200
        for endpoint in ("/api/search", "/api/ask", "/api/investigate", "/api/investigate/stream"):
            result = b.post(endpoint, json=payload(TEAM_LIBRARY))
            assert result.status_code == 200 and PILOT_CLAUSE in result.text
        assert any(PILOT_CLAUSE in str(item) for item in capture.rerank)
        assert any(PILOT_CLAUSE in item for item in capture.model)
        b_run = start(b, TEAM_LIBRARY, "shared-create-key")
        b_path = f"/api/investigations/{b_run['run_id']}"
        assert a_run["run_id"] != b_run["run_id"]
        assert start(b, TEAM_LIBRARY, "shared-create-key")["run_id"] == b_run["run_id"]
        result = wait_run(b, b_path, "completed")
        assert result["created_by"] == ids[PILOT_B]
        assert result["library_id"] == TEAM_LIBRARY
        assert result["response"]["blocks"][0]["citations"] == [1]
        assert PILOT_CLAUSE in b.get(f"{b_path}/citations/1").json()["text"]
        assert [row["id"] for row in a.get("/api/investigations").json()["runs"]] == [
            a_run["run_id"]
        ]
        assert [row["id"] for row in b.get("/api/investigations").json()["runs"]] == [
            b_run["run_id"]
        ]
        assert b.get(a_path).status_code == 404
        for suffix in ("", "/citations/1", "/events", "/stream"):
            assert a.get(f"{b_path}{suffix}").status_code == 404
        for action in ("pause", "resume", "cancel", "supplement"):
            assert (
                a.post(
                    f"{b_path}/{action}",
                    json={"request_id": "denied-control", "version": result["version"]},
                ).status_code
                == 404
            )
        assert a.delete(b_path).status_code == 404


def test_edit_library_access_and_reject_stale_or_unauthorized_writes(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    IdentityStore(pg_database).create_library("elsewhere", "Other deployment")
    app = create_pilot_app(pg_database, ORIGIN)
    path = f"/api/admin/libraries/{TEAM_LIBRARY}/access"
    before = {"all_users": False, "member_ids": [ids[PILOT_B]]}
    opened = {**before, "all_users": True}
    change = {**opened, "expected": before}
    with (
        TestClient(app, base_url=ORIGIN) as admin,
        TestClient(app, base_url=ORIGIN) as a,
        TestClient(app, base_url=ORIGIN) as b,
    ):
        assert admin.put(path, json=change).status_code == 401
        assert login(admin, PILOT_ADMIN).status_code == 200
        assert login(a, PILOT_A).status_code == 200
        assert a.get("/api/admin/access").status_code == 403
        assert a.put(path, json=change).status_code == 403
        assert admin.put(path, json={**change, "all_users": "false"}).status_code == 422
        assert admin.put("/api/admin/libraries/elsewhere/access", json=change).status_code == 404
        assert admin.put(path, json={**change, "member_ids": ["f" * 32]}).status_code == 404
        assert a.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 403
        response = admin.put(path, json=change)
        assert response.status_code == 204
        assert b.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 401
        assert login(b, PILOT_B).status_code == 200
        assert a.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 200
        access = admin.get("/api/admin/access").json()
        assert {item["id"] for item in access["libraries"]} == {PUBLIC_LIBRARY, TEAM_LIBRARY}
        assert all(
            item["all_users"] and not item["restricted_only"] for item in access["libraries"]
        )
        assert access["memberships"] == [{"library_id": TEAM_LIBRARY, "user_id": ids[PILOT_B]}]
        assert admin.put(path, json=change).json()["code"] == "stale_library_access"
        limited = {"all_users": False, "member_ids": [ids[PILOT_A]], "expected": opened}
        with pg_database.transaction() as db:
            db.execute(
                "ALTER TABLE audit_events ADD CONSTRAINT simulated_write_failure "
                "CHECK (action <> 'library.restrict') NOT VALID"
            )
        assert admin.put(path, json=limited).status_code == 503
        assert admin.get("/api/admin/access").json() == access
        with pg_database.transaction() as db:
            db.execute("ALTER TABLE audit_events DROP CONSTRAINT simulated_write_failure")
        saved = admin.put(path, json=limited)
        assert saved.status_code == 204
        assert b.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 403
        assert a.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 200
        assert admin.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 403
        assert b.get("/api/session").json()["libraries"] == [
            {"id": PUBLIC_LIBRARY, "name": "全员资料库"}
        ]
        events = admin.get("/api/admin/audit", params={"library_id": TEAM_LIBRARY}).json()["events"]
        assert {
            (e["action"], e["subject_user_id"])
            for e in events
            if e["request_id"] == saved.headers["X-Request-ID"]
        } == {
            ("library.restrict", None),
            ("library.grant", ids[PILOT_A]),
            ("library.revoke", ids[PILOT_B]),
        }
        assert any(
            e["action"] == "library.open" and e["request_id"] == response.headers["X-Request-ID"]
            for e in events
        )
        assert admin.put(path, json=change).status_code == 409  # Only the members changed.
        assert admin.post(f"/api/admin/users/{ids[PILOT_B]}/disable").status_code == 204
        disabled = {**before, "expected": {"all_users": False, "member_ids": [ids[PILOT_A]]}}
        assert admin.put(path, json=disabled).json()["code"] == "disabled_library_member"
        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        assert admin.put(member).status_code == 409


def test_restricting_library_fences_only_nonmembers_across_scopes(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    app = create_pilot_app(pg_database, ORIGIN)
    store = InvestigationStore(pg_database)
    path = f"/api/admin/libraries/{PUBLIC_LIBRARY}/access"
    opened = {"all_users": True, "member_ids": []}
    restricted = {"all_users": False, "member_ids": [ids[PILOT_B]]}
    with TestClient(app, base_url=ORIGIN) as admin:
        assert login(admin, PILOT_ADMIN).status_code == 200
        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_A]}"
        assert admin.put(member).status_code == 204
        runs = {}
        for name in (PILOT_A, PILOT_B):
            run = store.create(
                "multi",
                PILOT_QUESTION,
                "model",
                created_by=ids[name],
                library_id=TEAM_LIBRARY,
                profile="profile",
                snapshot="snapshot",
                settings={},
                checkpoint={"phase": "start"},
                libraries={key: ("snapshot", None) for key in (TEAM_LIBRARY, PUBLIC_LIBRARY)},
            )
            epoch = store.claim(run, "worker", "profile", "snapshot")
            assert epoch is not None
            runs[name] = (run, epoch)
        assert admin.put(path, json={**restricted, "expected": opened}).status_code == 204
        assert admin.put(path, json={**opened, "expected": restricted}).status_code == 204
        run, epoch = runs[PILOT_A]
        assert store.get(run)["reason"] == "access_revoked"
        with pytest.raises(LeaseLost):
            store.check_worker(run, "worker", epoch)
        run, epoch = runs[PILOT_B]
        store.check_worker(run, "worker", epoch)


def test_management_rolls_back_with_audit_and_sessions_are_revocable(pg_database: Postgres) -> None:
    ids = seed_pilot(pg_database)
    app = create_pilot_app(pg_database, ORIGIN)
    member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
    with TestClient(app, base_url=ORIGIN) as admin, TestClient(app, base_url=ORIGIN) as b:
        assert login(admin, PILOT_ADMIN).status_code == 200
        assert login(b, PILOT_B, "incorrect synthetic password").status_code == 401
        logged_in = login(b, PILOT_B)
        cookie = b.cookies.get("zhrag_session")
        assert cookie
        assert "HttpOnly" in logged_in.headers["set-cookie"]
        assert "SameSite=strict" in logged_in.headers["set-cookie"]
        assert b.delete(member).status_code == 403
        assert admin.delete(member, headers={"Origin": "https://other.invalid"}).status_code == 403

        with pg_database.transaction() as db:
            db.execute(
                "ALTER TABLE audit_events ADD CONSTRAINT simulated_write_failure "
                "CHECK (action <> 'library.revoke') NOT VALID"
            )
        failed = admin.delete(member)
        assert failed.status_code == 503
        assert b.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 200
        with pg_database.transaction() as db:
            db.execute("ALTER TABLE audit_events DROP CONSTRAINT simulated_write_failure")

        revoked = admin.delete(member)
        assert revoked.status_code == 204
        assert b.post("/api/search", json=payload(TEAM_LIBRARY)).status_code == 403
        for _ in range(2):
            assert admin.put(member).status_code == 204
        rows = admin.get("/api/admin/access").json()["memberships"]
        assert rows == [{"library_id": TEAM_LIBRARY, "user_id": ids[PILOT_B]}]

        assert b.post("/api/session/logout").status_code == 204
        assert b.get("/api/session").status_code == 401
        assert (
            b.get("/api/session", headers={"Cookie": f"zhrag_session={cookie}"}).status_code == 401
        )
        assert login(b, PILOT_B).status_code == 200
        assert admin.post(f"/api/admin/users/{ids[PILOT_B]}/disable").status_code == 204
        assert b.get("/api/investigations").status_code == 401
        assert login(b, PILOT_B).status_code == 401

        events = admin.get("/api/admin/audit", params={"user_id": ids[PILOT_B]}).json()["events"]
        revoke = next(event for event in events if event["action"] == "library.revoke")
        assert revoke["occurred_at"] and revoke["actor_id"] == ids[PILOT_ADMIN]
        assert revoke["actor_username"] == PILOT_ADMIN and revoke["subject_user_id"] == ids[PILOT_B]
        assert revoke["resource_id"] == TEAM_LIBRARY and revoke["result"] == "success"
        assert revoke["request_id"] == revoked.headers["X-Request-ID"]
        assert not any(event["request_id"] == failed.headers["X-Request-ID"] for event in events)
        assert any(
            event["action"] == "account.disable" and event["result"] == "success"
            for event in events
        )
        assert any(
            event["action"] == "session.login" and event["result"] == "denied" for event in events
        )
        assert any(event["action"] == "session.logout" for event in events)
        serialized = json.dumps(admin.get("/api/admin/audit").json(), ensure_ascii=False)
        for value in (
            cookie,
            PILOT_CLAUSE,
            PILOT_QUESTION,
            PILOT_PASSWORD,
            "incorrect synthetic password",
        ):
            assert value not in serialized


def test_revocation_fences_a_blocked_worker_even_if_access_is_regranted(
    pg_database: Postgres,
    monkeypatch,
) -> None:
    ids = seed_pilot(pg_database)
    app = create_pilot_app(pg_database, ORIGIN)
    executor = app.state.investigations
    generator = executor.profiles[TEAM_LIBRARY].models["synthetic-pilot"].generator
    entered = threading.Event()
    release = threading.Event()
    original = generator.generate

    def block_after_read(system: str, prompt: str) -> str:
        result = original(system, prompt)
        if PILOT_CLAUSE in prompt and json.loads(prompt)["evidence"]:
            entered.set()
            assert release.wait(8)
        return result

    monkeypatch.setattr(generator, "generate", block_after_read)
    with TestClient(app, base_url=ORIGIN) as admin, TestClient(app, base_url=ORIGIN) as b:
        assert login(admin, PILOT_ADMIN).status_code == 200
        assert login(b, PILOT_B).status_code == 200
        row = start(b, TEAM_LIBRARY, "inflight-create")
        run_id = row["run_id"]
        path = f"/api/investigations/{run_id}"
        member = f"/api/admin/libraries/{TEAM_LIBRARY}/members/{ids[PILOT_B]}"
        try:
            assert entered.wait(8)
            revoke = admin.delete(member)
            assert revoke.status_code == 204
            for suffix in ("", "/citations/1", "/events", "/stream"):
                assert b.get(f"{path}{suffix}").status_code == 403
            assert (
                b.post(
                    f"{path}/resume",
                    json={"request_id": "resume-denied", "version": row["version"]},
                ).status_code
                == 403
            )
            assert b.delete(path).status_code == 403
            assert b.get("/api/investigations").json()["runs"] == []
            assert admin.put(member).status_code == 204
        finally:
            release.set()
        wait_run(b, path, "unrecoverable")
        worker = executor.active.get(run_id)
        if worker:
            worker[1].join(timeout=3)
        saved = executor.store.get(run_id)
        assert saved["reason"] == "call_outcome_unknown" and saved["response"] is None
        assert any(row["status"] == "unknown" for row in executor.store.attempts(run_id))

    rebuilt = create_pilot_app(pg_database, ORIGIN)
    with TestClient(rebuilt, base_url=ORIGIN) as client:
        assert login(client, PILOT_B).status_code == 200
        restored = client.get(path).json()
        assert restored["status"] == "unrecoverable"
        assert (
            client.post(
                f"{path}/resume",
                json={"request_id": "restart-resume", "version": restored["version"]},
            ).status_code
            == 409
        )
