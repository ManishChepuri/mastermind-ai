"""Real Auth, PostgREST, RLS, and idempotent private history. No provider calls."""

import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.mark.skipif(os.getenv("RUN_SUPABASE_INTEGRATION") != "1", reason="requires task-owned local Supabase")
def test_history_retry_and_revocation(monkeypatch):
    base = httpx.URL(os.environ["SUPABASE_URL"])
    assert base.scheme == "http" and base.host in ("127.0.0.1", "::1") and base.path == "/" and not base.userinfo
    key = os.environ["SUPABASE_PUBLISHABLE_KEY"]
    service = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    admin = {"apikey": service, "Authorization": f"Bearer {service}"}
    org, project, action = (str(uuid4()) for _ in range(3))
    users = []
    question = "How do I calibrate the fixture gauge?"
    payload = {"project_id": project, "question": question}
    title = f"Fictional gauge handbook {uuid4()}"
    canary = f"MM-HISTORY-{uuid4()}"
    content = f"Calibrate the fixture gauge with Amber Verify. Marker: {canary}."
    entered, continue_work = threading.Event(), threading.Event()
    original = main.choose_passage
    evaluations = []
    gate = False

    async def observe_selection(session, body):
        evaluations.append(body.question)
        if gate:
            entered.set()
            assert await asyncio.to_thread(continue_work.wait, 8), "Test did not release the first evaluation"
        return await original(session, body)

    monkeypatch.setattr(main, "choose_passage", observe_selection)
    monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "disabled")
    history_path = f"/v1/projects/{project}/questions"

    with httpx.Client(base_url=base, trust_env=False, timeout=10) as db:
        def checked(method, path, *, headers=admin, **kwargs):
            result = db.request(method, path, headers=headers, **kwargs)
            result.raise_for_status()
            return result

        def read_history(api, session):
            result = api.get(history_path, headers=session)
            result.raise_for_status()
            return result.json()["questions"]

        def submit(api, session, *, client_key=action, body=payload):
            return api.post("/v1/ask", headers={**session, "Idempotency-Key": client_key}, json=body)

        def raw_history(session):
            return checked("POST", "/rest/v1/rpc/list_project_questions", headers={"apikey": key, **session},
                           json={"p_project": project}).json()

        try:
            sessions = []
            for _ in range(3):
                login = {"email": f"mastermind-history-{uuid4()}@example.test", "password": f"Aa9-{uuid4()}"}
                user_id = checked("POST", "/auth/v1/admin/users", json={**login, "email_confirm": True}).json()["id"]
                users.append(user_id)
                token = checked("POST", "/auth/v1/token?grant_type=password", headers={"apikey": key},
                                json=login).json()["access_token"]
                sessions.append({"Authorization": f"Bearer {token}"})
            author, teammate, outsider = sessions
            checked("POST", "/rest/v1/organizations", json={"id": org, "name": "Fictional history org"})
            checked("POST", "/rest/v1/organization_members",
                    json=[{"organization_id": org, "user_id": user} for user in users])
            checked("POST", "/rest/v1/projects", json={"id": project, "organization_id": org, "creator_id": users[0],
                    "name": "Fixture project", "visibility": "shared"})
            checked("POST", "/rest/v1/project_members",
                    json={"organization_id": org, "project_id": project, "user_id": users[1]})
            with TestClient(main.app) as api:
                source = api.post("/v1/documents/ingest", headers=author,
                                  json={"project_id": project, "title": title, "content": content})
                assert source.status_code == 201
                source_id = source.json()["id"]
                assert api.post("/v1/ask", headers=author, json=payload).json()["error"]["code"] == "missing_idempotency_key"
                failure = submit(api, author)
                assert failure.status_code == 503 and failure.json()["error"]["retry"]
                assert read_history(api, author) == []
                print("PASS recoverable failure does not show a partial history entry")

                monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "extractive")
                gate = True
                with ThreadPoolExecutor(max_workers=1) as pool, TestClient(main.app) as other:
                    def concurrent():
                        with TestClient(main.app) as fresh:
                            return submit(fresh, author)

                    first = pool.submit(concurrent)
                    try:
                        assert entered.wait(7)
                        busy = submit(other, author)
                        assert busy.status_code == 409 and busy.json()["error"]["code"] == "question_in_progress"
                    finally:
                        continue_work.set()
                    committed = first.result(timeout=10)
                gate = False
                committed.raise_for_status()
                entry = committed.json()
                assert entry["message"] == content and entry["citations"][0]["source_id"] == source_id
                assert submit(api, author).json() == entry
                assert evaluations == [question]  # Disabled mode rejects before evaluation; only the successful retry runs.
                changed = submit(api, author, body={**payload, "question": "A different question"})
                assert changed.status_code == 409 and changed.json()["error"]["code"] == "idempotency_conflict"
                with TestClient(main.app) as reload:
                    assert read_history(reload, author) == [entry]
                    assert read_history(reload, teammate) == []
                    assert reload.get(history_path, headers=outsider).status_code == 404
                print(f"PASS concurrent and replayed keys produced one durable receipt {entry['id']}; scope is private per author")

                own = submit(api, teammate).json()
                assert own["id"] != entry["id"] and read_history(api, teammate) == [own]
                assert read_history(api, author) == [entry]
                assert raw_history(outsider) == []
                locator = raw_history(author)
                assert all(secret not in str(locator) for secret in (title, canary, content))
                direct = db.get("/rest/v1/project_questions", headers={"apikey": key, **author})
                assert direct.status_code == 404
                checked("DELETE", "/rest/v1/project_members", params={"project_id": f"eq.{project}", "user_id": f"eq.{users[1]}"})
                assert api.get(history_path, headers=teammate).status_code == 404
                assert submit(api, teammate).status_code == 404 and raw_history(teammate) == []

                checked("DELETE", "/rest/v1/project_documents", params={"id": f"eq.{source_id}"})
                [masked] = read_history(api, author)
                assert masked["id"] == entry["id"] and masked["question"] == question
                assert masked["outcome"] == "source_unavailable" and masked["citations"] == []
                assert all(secret not in str(masked) for secret in (source_id, title, canary, content))
                assert submit(api, author).json() == masked
                [stored] = raw_history(author)
                assert stored["source_id"] is None and stored["source_fingerprint"] is None
                assert len(evaluations) == 2  # The two successful authors' submissions, not disabled mode or replay.
                print("PASS revoked project loses history; deleted source is masked on reload, replay, and direct RPC")
        finally:
            checked("DELETE", "/rest/v1/organizations", params={"id": f"eq.{org}"})
            for user in users:
                checked("DELETE", f"/auth/v1/admin/users/{user}")
