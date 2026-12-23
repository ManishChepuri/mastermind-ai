"""Exercise team workflow against real local Auth, PostgREST and Postgres."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def workspace():
    if os.getenv("RUN_SUPABASE_INTEGRATION") != "1":
        pytest.skip("requires task-owned local Supabase")
    with provision_workspace() as fixture:
        yield fixture


@contextmanager
def provision_workspace():
    base = httpx.URL(os.environ["SUPABASE_URL"])
    assert base.scheme == "http" and base.host in ("127.0.0.1", "::1") and base.path == "/" and not base.userinfo
    key = os.environ["SUPABASE_PUBLISHABLE_KEY"]
    service = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    admin = {"apikey": service, "Authorization": f"Bearer {service}"}
    org, project, private, sender, receiver, route, private_route = (str(uuid4()) for _ in range(7))
    users, sessions, logins = {}, {}, {}

    with httpx.Client(base_url=base, trust_env=False, timeout=10) as db:
        def checked(method, path, *, headers=admin, **kwargs):
            response = db.request(method, path, headers=headers, **kwargs)
            if not response.is_success:
                pytest.fail(f"{method} {path} failed: HTTP {response.status_code}, code {response.json().get('code')}")
            return response

        def add(table, records):
            checked("POST", f"/rest/v1/{table}", json=records)

        try:
            for role in ("alex", "priya", "jordan", "responder", "admin", "outsider"):
                login = {"email": f"mm-{role}-{uuid4()}@example.test", "password": f"Aa9-{uuid4()}"}
                logins[role] = login
                users[role] = checked("POST", "/auth/v1/admin/users", json={**login, "email_confirm": True}).json()["id"]
                token = checked("POST", "/auth/v1/token?grant_type=password", headers={"apikey": key},
                                json=login).json()["access_token"]
                sessions[role] = {"Authorization": f"Bearer {token}"}
            add("organizations", {"id": org, "name": "Fictional MasterMind org"})
            add("organization_members", [{"organization_id": org, "user_id": users[role],
                "role": "admin" if role == "admin" else "member"} for role in users if role != "outsider"])
            add("projects", [
                {"id": project, "organization_id": org, "creator_id": users["alex"], "name": "Fraud Scoring Service",
                 "external_reference": "PRIVATE-PROJECT-REFERENCE", "visibility": "shared"},
                {"id": private, "organization_id": org, "creator_id": users["alex"], "name": "Private fixture draft",
                 "external_reference": None, "visibility": "private"},
            ])
            add("project_members", {"organization_id": org, "project_id": project, "user_id": users["priya"]})
            add("teams", [{"id": team, "organization_id": org, "name": name} for team, name in
                          [(sender, "Fraud Engineering"), (receiver, "Security Architecture")]])
            add("team_members", [{"organization_id": org, "team_id": team, "user_id": users[role],
                 "can_approve": role == "jordan"} for role, team in
                [("alex", sender), ("priya", sender), ("jordan", receiver), ("responder", receiver)]])
            add("project_request_routes", [{"id": route_id, "organization_id": org, "project_id": project_id,
                "sending_team_id": sender, "receiving_team_id": receiver, "shared_context": "Fraud Scoring Service pilot"}
                for route_id, project_id in [(route, project), (private_route, private)]])
            yield {"checked": checked, "db": db, "key": key, "project": project, "private": private, "route": route,
                   "private_route": private_route, "sessions": sessions, "logins": logins, "users": users, "org": org,
                   "receiver": receiver, "sender": sender}
        finally:
            checked("DELETE", "/rest/v1/organizations", params={"id": f"eq.{org}"})
            for user in users.values():
                checked("DELETE", f"/auth/v1/admin/users/{user}")


def test_team_request_delivery_and_versioned_approval(workspace, monkeypatch):
    f = workspace
    project, private, route = f["project"], f["private"], f["route"]
    alex, priya, jordan, responder, admin, outsider = (f["sessions"][role] for role in
                                                        ("alex", "priya", "jordan", "responder", "admin", "outsider"))
    monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "extractive")
    question = "What access does our VM need for restricted transaction data?"
    private_text = "PRIVATE-UNSHARED-DETAIL: ask Security about VM access."
    reply = "Use a managed identity with dataset scope and obtain two team approvals."
    revision = f"{reply}\nUse a private network and log access."
    project_path = f"/v1/projects/{project}"
    inbox = "/v1/requests"

    def ok(response):
        assert response.is_success, (response.status_code, response.json())
        assert response.headers["cache-control"] == "no-store"
        return response.json()

    with TestClient(app) as api:
        def ask(session=alex, text=private_text, project_id=project):
            return ok(api.post("/v1/ask", headers={**session, "Idempotency-Key": str(uuid4())},
                               json={"project_id": project_id, "question": text}))

        def post(session, data, path=inbox):
            return api.post(path, headers=session, json=data)

        def list_tab(session, tab):
            return ok(api.get(inbox, headers=session, params={"tab": tab}))["requests"]

        def raw_rpc(session, rpc, **kwargs):
            return f["db"].post(f"/rest/v1/rpc/{rpc}", headers={"apikey": f["key"], **session}, json=kwargs)

        assert api.get(inbox).status_code == 401
        options = ok(api.get(f"{project_path}/request-options", headers=alex))
        assert [r["id"] for r in options["routes"]] == [route] and options["links"] == []
        assert api.get(f"{project_path}/request-options", headers=jordan).status_code == 404
        assert api.get(f"{project_path}/requests", headers=jordan).status_code == 404
        assert api.get(project_path, headers=jordan).status_code == 404

        entry = ask()
        assert entry["outcome"] == "gap"
        args = {"question_id": entry["id"], "route_id": route, "shared_question": question}
        assert post(priya, args).status_code == 404
        assert post(outsider, args).status_code == 404
        assert post(alex, {**args, "route_id": str(uuid4())}).status_code == 404
        private_entry = ask(project_id=private)
        assert post(alex, {**args, "question_id": private_entry["id"], "route_id": f["private_route"]}).status_code == 404
        assert not ok(api.get(f"/v1/projects/{private}/request-options", headers=alex))["routes"]
        assert post(alex, {**args, "shared_question": "API key: fictional-do-not-share"}).json()["error"]["code"] == "sensitive_text"
        opened = ok(post(alex, args))
        request_id = opened["id"]
        path = f"{inbox}/{request_id}"
        assert opened["question"] == question and opened["replies"] == [] and opened["outgoing"]
        assert opened["jira_status"] == "not_connected"
        assert ok(post(alex, args))["id"] == request_id
        assert post(alex, {**args, "shared_question": "A different handoff"}).status_code == 409
        repeated = ask(text=question)
        assert ok(post(alex, {**args, "question_id": repeated["id"], "shared_question": f"  {question}\n"}))["id"] == request_id
        options = ok(api.get(f"{project_path}/request-options", headers=alex))
        assert {link["question_id"] for link in options["links"]} == {entry["id"], repeated["id"]}
        assert all(link["request_id"] == request_id for link in options["links"])

        incoming, = list_tab(jordan, "incoming")
        assert incoming["id"] == request_id and incoming["incoming"] and not incoming["outgoing"]
        assert incoming["shared_context"] == "Fraud Scoring Service pilot"
        assert private_text not in str(incoming) and "PRIVATE-PROJECT-REFERENCE" not in str(incoming)
        assert [r["id"] for r in list_tab(alex, "waiting")] == [request_id]
        assert [r["id"] for r in ok(api.get(f"{project_path}/requests", headers=priya))["requests"]] == [request_id]
        assert ok(api.get(f"{project_path}/questions", headers=priya))["questions"] == []
        for session in (admin, outsider):
            for tab in ("incoming", "waiting", "answered"):
                assert list_tab(session, tab) == []
            assert api.get(path, headers=session).status_code == 404
            assert post(session, {"action": "review"}, path=path).status_code == 404
            direct = raw_rpc(session, "get_team_request", p_request=request_id)
            assert direct.status_code == 200 and direct.json() is None
        assert post(alex, {"action": "review"}, path=path).status_code == 403
        assert post(priya, {"action": "reply", "body": reply}, path=path).status_code == 403
        assert post(jordan, {"action": "approve", "version": 1}, path=path).status_code == 409
        assert post(jordan, {"action": "reply", "body": " "}, path=path).status_code == 422
        assert post(jordan, {"action": "reply", "body": "a" * 6001}, path=path).status_code == 422
        assert post(jordan, {"action": "reply", "body": reply, "can_approve": True}, path=path).status_code == 422
        assert all(f["db"].get(f"/rest/v1/{table}", headers={"apikey": f["key"], **jordan}).status_code in (401, 403)
                   for table in ("team_requests", "team_request_replies", "team_reply_approvals"))
        raw_forgery = raw_rpc(priya, "update_team_request", p_request=request_id, p_action="reply", p_version=None, p_body=reply)
        assert raw_forgery.json() == {"state": "forbidden"}
        print("PASS scoped send, pending deduplication, metadata minimization and direct authorization")

        in_review = ok(post(responder, {"action": "review"}, path=path))
        assert in_review["status"] == "in_review" and in_review["reviewed_at"]
        assert ok(post(jordan, {"action": "review"}, path=path))["reviewed_at"] == in_review["reviewed_at"]

        def final_reply(session, body):
            with TestClient(app) as independent:
                return independent.post(path, headers=session, json={"action": "reply", "body": body})

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(final_reply, jordan, reply)
            second = pool.submit(final_reply, responder, revision)
            results = [first.result(timeout=12), second.result(timeout=12)]
        assert sorted(r.status_code for r in results) == [200, 409]
        accepted = ok(next(r for r in results if r.is_success))["replies"][0]["body"]
        fresh = ok(api.get(path, headers=alex))
        assert fresh["status"] == "answered" and fresh["replies"][0]["body"] == accepted
        assert fresh["replies"][0]["approval_status"] == "unapproved" and not fresh["replies"][0]["approval"]
        assert not list_tab(jordan, "incoming") and not list_tab(alex, "waiting")
        assert [r["id"] for r in list_tab(priya, "answered")] == [request_id]
        assert post(responder, {"action": "approve", "version": 1}, path=path).status_code == 403
        assert post(alex, {"action": "approve", "version": 1}, path=path).status_code == 403
        print("PASS competing final replies: one commit and one conflict; requester receives unapproved version")

        v1 = {"action": "approve", "version": 1}
        approved = ok(post(jordan, v1, path=path))["replies"][0]
        audience = approved["approval"]
        assert approved["approval_status"] == "approved" and audience["scope"] == "original_project"
        assert approved["index_status"] is None
        knowledge = ok(api.get(f"{project_path}/knowledge", headers=priya))
        assert any(s["kind"] == "approved_answer" for s in knowledge) and all(s["index_status"] is None for s in knowledge)
        assert audience["sending_team_id"] == f["sender"] and audience["receiving_team_id"] == f["receiver"]
        assert ok(post(jordan, v1, path=path))["replies"][0]["approval"] == audience
        assert ask(session=priya, text=question)["outcome"] == "gap"  # No approved answer retrieval.
        next_body = reply if accepted == revision else revision
        assert post(jordan, {"action": "revise", "version": 1, "body": accepted}, path=path).status_code == 409
        versions = ok(post(responder, {"action": "revise", "version": 1, "body": next_body}, path=path))["replies"]
        assert [(r["version"], r["approval_status"]) for r in versions] == [(2, "unapproved"), (1, "superseded")]
        assert versions[1]["body"] == accepted and versions[1]["approval"] == audience
        assert post(jordan, v1, path=path).status_code == 409
        assert post(jordan, {"action": "revise", "version": 1, "body": "stale edit"}, path=path).status_code == 409
        ok(post(jordan, {"action": "approve", "version": 2}, path=path))
        withdrawn = ok(post(jordan, {"action": "withdraw", "version": 2}, path=path))["replies"][0]
        assert withdrawn["approval_status"] == "withdrawn" and withdrawn["approval"]["withdrawn_at"]
        assert post(jordan, {"action": "approve", "version": 2}, path=path).status_code == 409
        assert ok(api.get(path, headers=alex))["replies"][0]["body"] == next_body
        audit = f["checked"]("GET", "/rest/v1/team_reply_approvals", params={"request_id": f"eq.{request_id}", "order": "version.asc"}).json()
        assert [a["approver_id"] for a in audit] == [f["users"]["jordan"]] * 2
        assert audit[1]["withdrawn_by"] == f["users"]["jordan"] and audit[0]["audience_project_id"] == project
        print("PASS separate explicit approvals, immutable revisions, stale commands, withdrawal and recorded audit audience")

        f["checked"]("PATCH", "/rest/v1/team_members", params={"team_id": f"eq.{f['receiver']}", "user_id": f"eq.{f['users']['jordan']}"},
                     json={"active": False})
        f["checked"]("DELETE", "/rest/v1/project_members", params={"project_id": f"eq.{project}", "user_id": f"eq.{f['users']['priya']}"})
        assert api.get(path, headers=jordan).status_code == 404
        assert post(jordan, {"action": "revise", "version": 2, "body": reply}, path=path).status_code == 404
        assert api.get(path, headers=priya).status_code == 404 and list_tab(priya, "answered") == []
        assert ok(api.get(path, headers=alex))["id"] == request_id
        print("PASS live revocation of destination team membership and sender-side project access")
