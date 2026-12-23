"""Real Supabase authorization and a deterministic Azure transport, never live Azure."""

import asyncio
import json
import os
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.index_knowledge import index_batch
from app.main import app
from app.retrieval import AzureRetrieval
from pilot_azure_fixture import CONFIG, ENVIRONMENT, INITIAL_SOURCE, REPLY, PilotAzure
from test_live_team_requests import workspace  # pytest fixture

VM = "What access does our VM need to read restricted transaction data?"
PARAPHRASE = "Which sign-offs and identity does our virtual machine need to read those protected records?"


def install_pilot(monkeypatch, base):
    for key, value in CONFIG.items():
        monkeypatch.setenv(key, value)
    azure = PilotAzure()
    monkeypatch.setattr(httpx, "AsyncClient", azure.clients(base))
    return azure


def refresh_index(fixture, azure, *, limit=10):
    base = str(fixture["db"].base_url).rstrip("/")
    client = azure.clients(fixture["db"].base_url)
    # Reuse the local fixture account used to seed this private instance. Runtime has no such credential.
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]

    async def batch():
        async with client() as db, client() as provider:
            return await index_batch(db, provider, origin=base, headers={"apikey": key, "Authorization": f"Bearer {key}"},
                                     azure=AzureRetrieval.from_environment(indexing=True), limit=limit)
    return asyncio.run(batch())


def test_live_hybrid_reuse_lifecycle(workspace, monkeypatch):
    f = workspace
    check, project = f["checked"], f["project"]
    check("PATCH", "/rest/v1/project_request_routes", params={"id": f"eq.{f['route']}"},
          json={"topic": "restricted_data", "selected": True, "automatic_handoff": True})
    azure = install_pilot(monkeypatch, f["db"].base_url)
    route_path = f"/v1/projects/{project}"

    def body(response, status=200):
        assert response.status_code == status, response.text
        assert response.headers["Cache-Control"] == "no-store"
        return response.json()

    with TestClient(app) as alex, TestClient(app) as priya, TestClient(app) as jordan, TestClient(app) as outsider:
        A, P, J, O = [f["sessions"][role] for role in ("alex", "priya", "jordan", "outsider")]
        def ask(client, session, question=PARAPHRASE, *, key=None, auto=False):
            return client.post("/v1/ask", headers={**session, "Idempotency-Key": key or str(uuid4())},
                               json={"project_id": project, "question": question, "allow_handoff": auto})

        def requests():
            return body(alex.get(f"{route_path}/requests", headers=A))["requests"]

        def knowledge(client, session):
            return body(client.get(f"{route_path}/knowledge", headers=session))

        for title, content, policy in [("Environment tiers & release path", ENVIRONMENT, True),
                                       ("Data classification baseline", INITIAL_SOURCE, False)]:
            payload = {"project_id": project, "title": title, "content": content, "source_format": "markdown", "is_policy": policy}
            body(outsider.post("/v1/documents/ingest", headers=O, json=payload), 404)
            body(priya.post("/v1/documents/ingest", headers=P, json=payload), 403)
            body(alex.post("/v1/documents/ingest", headers=A, json=payload), 201)
            body(alex.post("/v1/documents/ingest", headers=A, json=payload), 409)

        assert len(knowledge(alex, A)) == 2 and all(s["index_status"] == "pending" for s in knowledge(alex, A))
        assert body(ask(alex, A, VM, auto=True), 503)["error"]["code"] == "index_not_ready"
        assert not requests() and not azure.model_requests
        indexed = refresh_index(f, azure)
        assert indexed.ready == 2 and indexed.failed == 0
        env = body(ask(alex, A, "Why have testing in a preproduction tier before shipping to prod?", auto=True))
        assert env["outcome"] == "answer" and env["message"] == ENVIRONMENT and env["citations"][0]["kind"] == "policy"
        assert not requests()

        azure.fail_provider = True
        body(ask(alex, A, VM, auto=True), 503)
        azure.fail_provider = False
        assert not requests()
        calls = len(azure.model_requests), len(azure.search_requests), len(azure.embedding_requests)
        hidden = ask(outsider, O, VM, auto=True)
        assert hidden.status_code == 404
        assert body(ask(alex, A, "Token: synthetic-do-not-send. " + VM, auto=True))["outcome"] == "access"
        assert calls == (len(azure.model_requests), len(azure.search_requests), len(azure.embedding_requests))
        assert body(ask(alex, A, "What about that?", auto=True))["outcome"] == "clarify"
        check("PATCH", "/rest/v1/project_request_routes", params={"id": f"eq.{f['route']}"}, json={"selected": False})
        assert body(ask(alex, A, VM, auto=True))["outcome"] == "outside_scope"
        assert not requests()
        check("PATCH", "/rest/v1/project_request_routes", params={"id": f"eq.{f['route']}"}, json={"selected": True})
        assert body(ask(alex, A, VM))["outcome"] == "gap"  # No automatic sharing without consent.
        assert not requests()
        attempt = str(uuid4())
        routed = body(ask(alex, A, VM, auto=True, key=attempt))
        assert routed["outcome"] == "routed" and not routed["citations"]
        assert body(ask(alex, A, VM, auto=True, key=attempt)) == routed
        assert body(ask(alex, A, VM, auto=False, key=attempt), 409)["error"]["code"] == "idempotency_conflict"
        assert body(ask(alex, A, VM, auto=True))["outcome"] == "routed"
        [team_request] = requests()
        request_url = f"/v1/requests/{team_request['id']}"
        assert [r["id"] for r in body(jordan.get("/v1/requests", headers=J))["requests"]] == [team_request["id"]]
        body(jordan.get(route_path, headers=J), 404)  # Inbox access is not project access.
        body(outsider.get(request_url, headers=O), 404)
        body(jordan.post(request_url, headers=J, json={"action": "reply", "body": REPLY}))
        assert body(ask(priya, P))["outcome"] == "gap"
        assert REPLY not in json.dumps(azure.model_requests[-1])
        body(jordan.post(request_url, headers=J, json={"action": "approve", "version": 1}))
        [approved] = [s for s in knowledge(priya, P) if s["kind"] == "approved_answer"]
        assert approved["index_status"] == "pending" and "content" not in approved
        approved_id = approved["id"]
        body(ask(priya, P), 503)
        assert refresh_index(f, azure).ready == 1
        approved_key, = [key for key in azure.records if key.startswith(approved_id)]
        assert VM in azure.records[approved_key]["text"] and REPLY in azure.records[approved_key]["text"]
        assert VM.lower() != PARAPHRASE.lower()
        answer_key = str(uuid4())
        azure.bad_quote = True
        body(ask(priya, P), 503)
        azure.bad_quote = False
        cited = body(ask(priya, P, key=answer_key, auto=True))
        [citation] = cited["citations"]
        assert cited["outcome"] == "answer" and cited["message"] == REPLY
        assert citation["source_id"] == approved_id and citation["kind"] == "approved_answer" and citation["version"] == 1
        assert citation["owner"] == "Security Architecture" and "untrusted index content" not in json.dumps(azure.model_requests)
        source_url = f"/v1/sources/{approved_id}"
        canonical = body(priya.get(source_url, headers=P))["content"]
        assert canonical[citation["start"]:citation["end"]] == citation["excerpt"] == REPLY
        assert len(requests()) == 1
        body(outsider.get(source_url, headers=O), 404)
        body(jordan.get(source_url, headers=J), 404)
        body(outsider.get(f"{route_path}/knowledge", headers=O), 404)
        # Project access without team membership does not grant approval audience or the origin text.
        check("PATCH", "/rest/v1/team_members", params={"team_id": f"eq.{f['sender']}", "user_id": f"eq.{f['users']['priya']}"},
              json={"active": False})
        not_permitted = body(ask(priya, P, auto=True))
        assert not_permitted["outcome"] == "clarify" and not not_permitted["citations"]
        assert not any(approved_id in s["filter"] for s in azure.search_requests[-1:])
        assert REPLY not in json.dumps(azure.model_requests[-1])
        body(priya.get(source_url, headers=P), 404)
        check("PATCH", "/rest/v1/team_members", params={"team_id": f"eq.{f['sender']}", "user_id": f"eq.{f['users']['priya']}"},
              json={"active": True})
        # A revision that lands after Search but before chat must be rejected before provider input.
        def revise_after_search():
            azure.on_search = None
            body(jordan.post(request_url, headers=J, json={"action": "revise", "version": 1,
                                                          "body": REPLY + " Log access each day."}))
        before = len(azure.model_requests)
        azure.on_search = revise_after_search
        body(ask(priya, P), 503)
        assert len(azure.model_requests) == before
        body(priya.get(source_url, headers=P), 404)
        replay = body(ask(priya, P, key=answer_key, auto=True))
        assert replay["outcome"] == "source_unavailable" and not replay["citations"] and REPLY not in replay["message"]

        body(jordan.post(request_url, headers=J, json={"action": "approve", "version": 2}))
        assert refresh_index(f, azure).ready == 1
        [second] = body(ask(priya, P))["citations"]
        assert second["version"] == 2 and second["source_id"] != approved_id
        body(jordan.post(request_url, headers=J, json={"action": "withdraw", "version": 2}))
        assert not any(s["kind"] == "approved_answer" for s in knowledge(priya, P))
        body(priya.get(f"/v1/sources/{second['source_id']}", headers=P), 404)
        assert body(ask(priya, P))["outcome"] == "gap"
        assert REPLY not in json.dumps(azure.model_requests[-1])
        azure.extra_hit = approved_key  # Physical stale record is still present; never fall through into a handoff.
        before = len(azure.model_requests)
        body(ask(priya, P, auto=True), 503)
        assert len(azure.model_requests) == before and len(requests()) == 1
        azure.extra_hit = None
        body(jordan.post(request_url, headers=J, json={"action": "revise", "version": 2, "body": REPLY + " Review the audit log."}))
        body(jordan.post(request_url, headers=J, json={"action": "approve", "version": 3}))
        assert refresh_index(f, azure).ready == 1
        [third] = body(ask(priya, P))["citations"]
        assert third["version"] == 3
        new_policy = {"project_id": project, "title": "Restricted dataset policy revision", "is_policy": True,
                      "content": "Do not grant workloads access to restricted datasets pending policy review."}
        body(alex.post("/v1/documents/ingest", headers=A, json=new_policy), 201)
        body(priya.get(f"/v1/sources/{third['source_id']}", headers=P), 404)
        assert not any(s["kind"] == "approved_answer" for s in knowledge(priya, P))
        assert body(jordan.get(request_url, headers=J))["replies"][0]["index_status"] == "unavailable"
        assert body(ask(priya, P, auto=True), 503)["error"]["code"] == "index_not_ready"
        assert len(requests()) == 1
