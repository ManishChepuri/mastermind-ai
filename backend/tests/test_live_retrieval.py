"""Opt-in real Supabase retrieval checks; Azure wire responses are simulated, never live."""

import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.skipif(os.getenv("RUN_SUPABASE_INTEGRATION") != "1", reason="requires task-owned local Supabase")
def test_two_real_sessions_permission_aware_retrieval(monkeypatch, tmp_path):
    base = httpx.URL(os.environ["SUPABASE_URL"])
    assert base.scheme == "http" and base.host in ("127.0.0.1", "::1") and base.path == "/" and not base.userinfo
    public_key = os.environ["SUPABASE_PUBLISHABLE_KEY"]
    service_key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    admin = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
    org, project_id = (str(uuid4()) for _ in range(2))
    canary = f"MM-RETRIEVAL-CANARY-{uuid4()}"
    title = f"Fictional Coldroom Procedure {uuid4()}"
    excerpt = f"Restart the fictional inventory sensor by selecting Beacon Sync. Internal marker: {canary}."
    fixture = tmp_path / "procedure.txt"
    fixture.write_text(f"Fictional operations manual\n{excerpt}", encoding="utf-8")
    content = fixture.read_text(encoding="utf-8")
    question = {"project_id": project_id, "question": "How do I restart the inventory sensor?"}
    assert canary not in json.dumps(question)
    model_requests = []
    search_requests = []
    model_selection = {"passage": 1}
    return_unrelated_search_result = False
    monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "extractive")
    for key, value in {
        "AZURE_SEARCH_ENDPOINT": "https://search.example.invalid", "AZURE_SEARCH_API_KEY": "test-only-search",
        "AZURE_SEARCH_INDEX": "fixture-index", "AZURE_OPENAI_ENDPOINT": "https://openai.example.invalid",
        "AZURE_OPENAI_API_KEY": "test-only-model", "AZURE_OPENAI_DEPLOYMENT": "fixture-model",
    }.items():
        monkeypatch.setenv(key, value)

    actual_client = httpx.AsyncClient

    async def reject_unexpected_egress(request):
        raise AssertionError("Unexpected non-Supabase network request")

    def simulated_search(request):
        assert request.url.path == "/indexes/fixture-index/docs/search"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        search_requests.append(json.loads(request.content))
        # Include noncanonical index text to prove it is never trusted as evidence.
        hit_id = str(uuid4()) if return_unrelated_search_result else source_id
        return httpx.Response(200, json={"value": [{"document_id": hit_id, "project_id": project_id,
                                                   "content": "Not the authorized document text."}]})

    def simulated_model(request):
        assert request.url.path == "/openai/deployments/fixture-model/chat/completions"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        model_requests.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(model_selection)}}]})

    def client_factory(**kwargs):
        return actual_client(**kwargs, transport=httpx.MockTransport(reject_unexpected_egress), mounts={
            str(base): httpx.AsyncHTTPTransport(),
            "https://search.example.invalid": httpx.MockTransport(simulated_search),
            "https://openai.example.invalid": httpx.MockTransport(simulated_model),
        })

    monkeypatch.setattr(httpx, "AsyncClient", client_factory)
    users = []
    with httpx.Client(base_url=base, trust_env=False, timeout=10) as live:
        def checked(method, path, **kwargs):
            response = live.request(method, path, **kwargs)
            response.raise_for_status()
            return response

        def headers_for(user):
            return {"apikey": public_key, **user}

        def submit(api, headers):
            return api.post("/v1/ask", headers={**headers, "Idempotency-Key": str(uuid4())}, json=question)

        def assert_answer(response):
            response.raise_for_status()
            assert response.headers["cache-control"] == "no-store"
            answer = response.json()
            assert answer["outcome"] == "answer"
            assert answer["message"] == excerpt
            [citation] = answer["citations"]
            assert citation["source_id"] == source_id and citation["title"] == title
            assert content[citation["start"]:citation["end"]] == citation["excerpt"] == excerpt
            return answer

        def assert_hidden(response):
            assert response.status_code == 404
            assert all(secret not in response.text for secret in (source_id, title, content, canary, '"citations"'))

        try:
            sessions = []
            for _ in range(2):
                account = {"email": f"mastermind-retrieval-{uuid4()}@example.test", "password": f"Aa9-{uuid4()}"}
                user_id = checked("POST", "/auth/v1/admin/users", headers=admin,
                                  json={**account, "email_confirm": True}).json()["id"]
                users.append(user_id)
                token = checked("POST", "/auth/v1/token?grant_type=password", headers={"apikey": public_key},
                                json=account).json()["access_token"]
                session = {"Authorization": f"Bearer {token}"}
                assert checked("GET", "/auth/v1/user", headers=headers_for(session)).json()["id"] == user_id
                sessions.append(session)
            assert users[0] != users[1]
            owner, outsider = sessions
            checked("POST", "/rest/v1/organizations", headers=admin, json={"id": org, "name": "Fictional retrieval org"})
            checked("POST", "/rest/v1/organization_members", headers=admin,
                    json=[{"organization_id": org, "user_id": user} for user in users])
            checked("POST", "/rest/v1/projects", headers=admin, json={"id": project_id, "organization_id": org,
                    "creator_id": users[0], "name": "Fictional maintenance", "visibility": "shared"})

            payload = {"project_id": project_id, "title": title, "content": content}
            with TestClient(app) as owner_api, TestClient(app) as outsider_api:
                assert submit(owner_api, owner).json()["outcome"] == "gap"
                assert outsider_api.post("/v1/documents/ingest", headers=outsider, json=payload).status_code == 404
                inserted = owner_api.post("/v1/documents/ingest", headers=owner, json=payload)
                assert inserted.status_code == 201
                source_id = inserted.json()["id"]
                assert owner_api.post("/v1/documents/ingest", headers=owner, json=payload).status_code == 409
                assert owner_api.get(f"/v1/documents/{source_id}", headers=owner).json()["content"] == content
                assert_hidden(outsider_api.get(f"/v1/documents/{source_id}", headers=outsider))
                assert checked("GET", "/rest/v1/project_documents", headers=headers_for(outsider),
                               params={"id": f"eq.{source_id}"}).json() == []
                answer = assert_answer(submit(owner_api, owner))
                assert_hidden(submit(outsider_api, outsider))
                assert not search_requests and not model_requests
                print(f"PASS real Auth, RLS, ingest and local extractive citation: {json.dumps(answer)}")

                monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "azure")
                assert_hidden(submit(outsider_api, outsider))
                assert not search_requests and not model_requests
                assert_answer(submit(owner_api, owner))
                [search] = search_requests
                assert search["filter"] == f"project_id eq '{project_id}' and document_id eq '{source_id}'"
                assert search["select"] == "project_id,document_id" and canary not in json.dumps(search)
                [model] = model_requests
                assert "tools" not in model and source_id not in json.dumps(model) and title not in json.dumps(model)
                assert json.loads(model["messages"][1]["content"]) == {
                    "question": question["question"],
                    "passages": [{"index": 0, "text": "Fictional operations manual"}, {"index": 1, "text": excerpt}],
                }
                print(f"PASS mocked Azure request shape; authorized model messages (synthetic): {json.dumps(model['messages'])}")
                print("PASS outsider search/model requests: 0; no source metadata, canary, or citation in response")

                checked("POST", "/rest/v1/project_members", headers=admin,
                        json={"organization_id": org, "project_id": project_id, "user_id": users[1]})
                assert outsider_api.get(f"/v1/documents/{source_id}", headers=outsider).status_code == 200
                assert outsider_api.post("/v1/documents/ingest", headers=outsider, json=payload).status_code == 403
                print("PASS explicitly added project reader can verify the citation but cannot ingest")

                return_unrelated_search_result = True
                assert submit(owner_api, owner).json()["outcome"] == "gap"
                assert len(model_requests) == 1
                return_unrelated_search_result = False
                model_selection["passage"] = 99
                invalid = submit(owner_api, owner)
                assert invalid.status_code == 503 and canary not in invalid.text
                print("PASS out-of-scope search hit rejected before model; invalid model selection rejected before rendering")

                checked("PATCH", "/rest/v1/organization_members", headers=admin,
                        params={"organization_id": f"eq.{org}", "user_id": f"eq.{users[0]}"}, json={"active": False})
                call_counts = len(search_requests), len(model_requests)
                assert_hidden(submit(owner_api, owner))
                assert_hidden(owner_api.get(f"/v1/documents/{source_id}", headers=owner))
                assert call_counts == (len(search_requests), len(model_requests))
                print("PASS previously authorized token has no document, search or model access after revocation")
        finally:
            checked("DELETE", "/rest/v1/organizations", headers=admin, params={"id": f"eq.{org}"})
            for user_id in users:
                checked("DELETE", f"/auth/v1/admin/users/{user_id}", headers=admin)
