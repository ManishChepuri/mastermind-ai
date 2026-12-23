"""Real local Auth, PostgREST and migrations; no network calls to Jira."""

import asyncio
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.jira_worker import JiraQueue, deliver_once
from app.main import app
from test_jira import SyntheticJira
from test_live_team_requests import provision_workspace


pytestmark = pytest.mark.skipif(os.getenv("RUN_JIRA_PILOT_INTEGRATION") != "1", reason="requires isolated local Supabase and psql")


def sql(statement, **values):
    host = os.environ["PGHOST"]
    port = int(os.environ["PGPORT"])
    assert host in ("127.0.0.1", "::1") and 0 < port < 65536
    args = [os.getenv("MASTERMIND_TEST_PSQL", "psql"), "-h", host, "-p", str(port), "-XqAt1", "-v", "ON_ERROR_STOP=1", "-f", "-"]
    for key, value in values.items():
        args.extend(["-v", f"{key}={value}"])
    result = subprocess.run(args, input=statement, text=True, capture_output=True, timeout=10)
    if result.returncode != 0:
        pytest.fail(f"Local fixture SQL failed: {result.stderr}")
    return result.stdout.strip()


def configure_pilot(f):
    f["platform"], f["platform_route"] = str(uuid4()), str(uuid4())
    f["checked"]("POST", "/rest/v1/teams", json={"id": f["platform"], "organization_id": f["org"], "name": "Infrastructure Platform"})
    f["checked"]("POST", "/rest/v1/team_members", json={"team_id": f["platform"], "organization_id": f["org"],
        "user_id": f["users"]["responder"], "can_approve": True})
    f["checked"]("POST", "/rest/v1/project_request_routes", json={"id": f["platform_route"], "organization_id": f["org"],
        "project_id": f["project"], "sending_team_id": f["sender"], "receiving_team_id": f["platform"],
        "shared_context": "Fraud Scoring Service pilot"})
    sql("""
        insert into mastermind_private.infrastructure_routes(route_id) values (:'route');
        insert into mastermind_private.jira_destinations(organization_id, team_id, kind, mode, origin, project_key, issue_type_id)
          values (:'org', :'security', 'question', 'synthetic', 'https://jira.example.invalid', 'PILOT', '10001'),
                 (:'org', :'platform', 'infrastructure', 'synthetic', 'https://jira.example.invalid', 'PILOT', '10001');
    """, route=f["platform_route"], security=f["receiver"], platform=f["platform"], org=f["org"])


async def run_worker(provider, concurrent=False):
    async with httpx.AsyncClient(trust_env=False, timeout=8) as db, httpx.AsyncClient(
            transport=provider.transport(), auth=("fixture", "fictional")) as synthetic:
        queue = JiraQueue(db, os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
        jira = provider.adapter(synthetic)
        if concurrent:
            return await asyncio.gather(deliver_once(queue, jira), deliver_once(queue, jira))
        return await deliver_once(queue, jira)


def due(request_id):
    sql("update mastermind_private.jira_deliveries set next_at=clock_timestamp() where request_id=:'rid';", rid=request_id)


def ok(response):
    assert response.is_success, (response.status_code, response.json())
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def test_reviewed_infrastructure_jira_reconciliation_and_authorized_projection(monkeypatch):
    monkeypatch.setenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "extractive")
    provider = SyntheticJira()
    with provision_workspace() as f, TestClient(app) as api:
        configure_pilot(f)
        alex, priya, jordan, platform, manager, outsider = (f["sessions"][role] for role in
            ("alex", "priya", "jordan", "responder", "admin", "outsider"))
        project_path = f"/v1/projects/{f['project']}"
        activity_path = f"{project_path}/request-activity"
        options_path = f"{project_path}/infrastructure-options"
        assert [opt["id"] for opt in ok(api.get(options_path, headers=alex))] == [f["platform_route"]]
        assert api.get(options_path, headers=jordan).status_code == 404
        assert ok(api.get(f"/v1/projects/{f['private']}/infrastructure-options", headers=alex)) == []
        initial = ok(api.get(activity_path, headers=alex))
        assert len(initial["connections"]) == 2 and initial["activity"] == []
        assert all(c["status"] == "unverified" and c["mode"] == "synthetic" for c in initial["connections"])
        assert api.get(activity_path, headers=manager).status_code == 404
        assert api.get(activity_path, headers=outsider).status_code == 404

        idempotency_key = str(uuid4())
        payload = {"project_id": f["project"], "route_id": f["platform_route"], "purpose": "Fictional ledger performance check",
                   "environment": "test", "os": "Ubuntu Linux", "cpu": 4, "memory": 16, "storage": 80,
                   "network": "Development isolated", "classification": "internal"}
        headers = {**alex, "Idempotency-Key": idempotency_key}
        endpoint = "/v1/infrastructure"
        assert api.post(endpoint, headers=alex, json=payload).status_code == 422
        for patch in ({"cpu": 0}, {"cpu": True}, {"memory": 1025}, {"network": "anything"}, {"purpose": "  "}):
            assert api.post(endpoint, headers=headers, json={**payload, **patch}).status_code == 422
        assert api.post(endpoint, headers=headers, json={**payload, "route_id": f["route"]}).status_code == 404
        assert api.post(endpoint, headers=headers, json={**payload, "project_id": f["private"]}).status_code == 404
        assert api.post(endpoint, headers=headers, json={**payload, "purpose": "token: fake-no-share"}).status_code == 422
        db_payload = {f"p_{key.removesuffix('_id')}": value for key, value in {**payload, "cpu": -1}.items()}
        assert f["db"].post("/rest/v1/rpc/submit_infrastructure", headers={**alex, "apikey": f["key"]},
            json={**db_payload, "p_key": idempotency_key}).json() == {"state": "invalid"}

        def submit():
            with TestClient(app) as independent:
                return ok(independent.post(endpoint, headers=headers, json=payload))

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(submit)
            second = pool.submit(submit)
            receipt, repeat = first.result(timeout=12), second.result(timeout=12)
        rid = receipt["id"]
        path = f"/v1/requests/{rid}"
        assert rid == repeat["id"] and receipt["jira_status"] == "queued" and receipt["jira_url"] is None
        assert receipt["kind"] == "infrastructure" and receipt["receiving_team"] == "Infrastructure Platform"
        assert receipt["infrastructure"]["cpu"] == 4 and receipt["infrastructure"]["purpose"] == payload["purpose"]
        assert api.post(endpoint, headers=headers, json={**payload, "cpu": 8}).status_code == 409
        assert ok(api.get(path, headers=platform))["can_approve"] is False
        for session in (jordan, manager, outsider):
            assert api.get(path, headers=session).status_code == 404
        forged_claim = f["db"].post("/rest/v1/rpc/claim_jira_delivery", headers={**platform, "apikey": f["key"]},
            json={"p_mode": "synthetic", "p_origin": "https://jira.example.invalid"})
        assert not forged_claim.is_success
        assert [r["id"] for r in ok(api.get("/v1/requests?tab=incoming", headers=platform))["requests"]] == [rid]

        provider.create_failure = "lost_response"
        assert sum(result is not None for result in asyncio.run(run_worker(provider, concurrent=True))) == 1
        assert provider.creates == 1
        assert ok(api.get(path, headers=alex))["jira_status"] == "reconciling"
        provider.search_hidden = True
        for _ in range(5):
            due(rid)
            asyncio.run(run_worker(provider))
        assert provider.creates == 1
        assert ok(api.get(path, headers=alex))["jira_status"] == "needs_attention"
        retry_path = f"{path}/retry-jira"
        assert api.post(retry_path, headers=priya).status_code == 403
        assert api.post(retry_path, headers=outsider).status_code == 404
        assert ok(api.post(retry_path, headers=platform))["jira_status"] == "reconciling"
        assert ok(api.post(retry_path, headers=platform))["jira_status"] == "reconciling"
        provider.search_hidden = False
        asyncio.run(run_worker(provider))
        with TestClient(app) as refreshed:
            delivered = ok(refreshed.get(path, headers=alex))
        assert delivered["jira_status"] == "delivered" and delivered["jira_key"] == "PILOT-1"
        assert delivered["jira_mode"] == "synthetic" and delivered["jira_url"] is None
        assert provider.creates == 1
        assert sql("select issue_url from mastermind_private.jira_deliveries where request_id=:'rid';", rid=rid) == "https://jira.example.invalid/browse/PILOT-1"
        assert payload["purpose"] not in str([r.content for r in provider.requests])

        provider.category = "done"
        due(rid)
        asyncio.run(run_worker(provider))
        closed = ok(api.get(path, headers=platform))
        assert closed["jira_issue_status"] == "done" and closed["status"] == "open" and closed["replies"] == []
        assert ok(api.post(path, headers=platform, json={"action": "review"}))["status"] == "in_review"
        reply = ok(api.post(path, headers=platform, json={"action": "reply", "body": "Platform reviewed the fictional intake."}))
        assert reply["replies"][0]["approval_status"] == "unapproved"
        assert api.post(path, headers=platform, json={"action": "approve", "version": 1}).status_code == 403
        assert not f["db"].post("/rest/v1/rpc/update_team_request", headers={**platform, "apikey": f["key"]},
            json={"p_request": rid, "p_action": "approve", "p_version": 1, "p_body": None}).is_success
        evidence = ok(api.get(activity_path, headers=alex))
        kinds = [e["kind"] for e in evidence["activity"]]
        assert kinds.count("infrastructure_submitted") == kinds.count("jira_delivered") == kinds.count("reply_sent") == 1
        assert "jira_needs_attention" in kinds and "jira_status_updated" in kinds and "reply_approved" not in kinds
        assert next(c for c in evidence["connections"] if c["kind"] == "infrastructure")["status"] == "verified"

        question = ok(api.post("/v1/ask", headers={**alex, "Idempotency-Key": str(uuid4())},
            json={"project_id": f["project"], "question": "What approvals apply to the fictional dataset?"}))
        handoff = {"question_id": question["id"], "route_id": f["route"], "shared_question": question["question"]}
        security = ok(api.post("/v1/requests", headers=alex, json=handoff))
        assert security["jira_status"] == "queued" and ok(api.post("/v1/requests", headers=alex, json=handoff))["id"] == security["id"]
        provider.create_failure = "rate_limited"
        solo = asyncio.run(run_worker(provider))
        assert str(solo) == security["id"] and provider.creates == 2
        assert asyncio.run(run_worker(provider)) is None
        sql("update mastermind_private.jira_destinations set active=false where team_id=:'team';", team=f["receiver"])
        due(security["id"])
        assert asyncio.run(run_worker(provider)) is None
        assert provider.creates == 2
        stopped = ok(api.get(f"/v1/requests/{security['id']}", headers=alex))
        assert stopped["jira_status"] == "failed" and stopped["jira_problem"] == "destination_changed"
        retry_security = f"/v1/requests/{security['id']}/retry-jira"
        assert api.post(retry_security, headers=alex).status_code == 409

        # A worker may die after marking that a create can start but before it records a result.
        # Even when Jira has no matching issue, the next owner of the lease must not create again.
        sql("update mastermind_private.jira_destinations set active=true where team_id=:'team';", team=f["receiver"])
        assert ok(api.post(retry_security, headers=jordan))["jira_status"] == "queued"
        claim = f["checked"]("POST", "/rest/v1/rpc/claim_jira_delivery", json={"p_mode": "synthetic",
            "p_origin": "https://jira.example.invalid"}).json()
        assert claim["id"] == security["id"] and claim["state"] == "queued"
        assert f["checked"]("POST", "/rest/v1/rpc/begin_jira_create", json={"p_request": security["id"],
            "p_lease": claim["lease"]}).json() is True
        sql("update mastermind_private.jira_deliveries set lease_until=clock_timestamp()-interval '1 second' where request_id=:'rid';",
            rid=security["id"])
        assert str(asyncio.run(run_worker(provider))) == security["id"]
        assert provider.creates == 2
        assert ok(api.get(f"/v1/requests/{security['id']}", headers=alex))["jira_status"] == "reconciling"
