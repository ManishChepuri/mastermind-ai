"""Jira REST v3 contract tests. Every provider call goes through MockTransport."""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from app.jira import Delivery, JiraCloud, JiraProblem, SYNTHETIC_ORIGIN


class SyntheticJira:
    def __init__(self):
        self.issues = {}
        self.issue_id_base = 10**16 + uuid4().int % 10**16
        self.creates = 0
        self.requests = []
        self.create_failure = None
        self.search_hidden = False
        self.project_allowed = True
        self.category = "new"

    def transport(self):
        return httpx.MockTransport(self.request)

    def request(self, request):
        assert request.url.host == "jira.example.invalid"
        assert request.headers["authorization"] == "Basic Zml4dHVyZTpmaWN0aW9uYWw="
        self.requests.append(request)
        method, path = request.method, request.url.path
        if (method, path) == ("GET", "/rest/api/3/project/PILOT"):
            return httpx.Response(200, json={"key": "PILOT", "issueTypes": [
                {"id": "10001", "subtask": False}]}) if self.project_allowed else httpx.Response(404)
        if (method, path) == ("POST", "/rest/api/3/issue"):
            body = json.loads(request.content)["fields"]
            assert set(body) == {"project", "issuetype", "summary", "labels", "description"}
            assert body["project"] == {"key": "PILOT"} and body["issuetype"] == {"id": "10001"}
            assert body["summary"] == "MasterMind team request"
            assert body["description"]["type"] == "doc" and body["description"]["version"] == 1
            label, = body["labels"]
            receipt = label.removeprefix("mastermind-")
            assert body["description"]["content"][0]["content"][0]["text"] == f"MasterMind receipt: {receipt}"
            link, = body["description"]["content"][1]["content"][0]["marks"]
            assert link == {"type": "link", "attrs": {"href": f"http://127.0.0.1:55491/?request={receipt}"}}
            self.creates += 1
            if self.create_failure == "rate_limited":
                return httpx.Response(429, headers={"Retry-After": "90"})
            issue = {"id": str(self.issue_id_base + self.creates), "key": f"PILOT-{self.creates}", "fields": {
                "project": {"key": "PILOT"}, "issuetype": {"id": "10001"}, "labels": [label],
                "status": {"statusCategory": {"key": self.category}},
            }}
            self.issues[label] = issue
            if self.create_failure == "lost_response":
                raise httpx.ReadTimeout("synthetic response loss", request=request)
            return httpx.Response(201, json={"id": issue["id"], "key": issue["key"], "self": "https://untrusted.invalid/"})
        if (method, path) == ("GET", "/rest/api/3/search/jql"):
            label = request.url.params["jql"].split(' AND labels = "')[1].rstrip('"')
            assert request.url.params["jql"] == f'project = "PILOT" AND labels = "{label}"'
            assert request.url.params["maxResults"] == "2"
            issue = self.issues.get(label)
            if self.search_hidden or issue is None:
                return httpx.Response(200, json={"issues": [], "isLast": True})
            return httpx.Response(200, json={"issues": [issue], "isLast": True})
        if method in ("GET", "PUT") and path.startswith("/rest/api/3/issue/"):
            issue = next((item for item in self.issues.values() if path.endswith(f'/{item["id"]}')), None)
            if issue is None:
                return httpx.Response(404)
            if method == "PUT":
                assert request.url.params["notifyUsers"] == "false"
                assert json.loads(request.content) == {"update": {"labels": [{"add": "mastermind-pilot-reset"}]}}
                if "mastermind-pilot-reset" not in issue["fields"]["labels"]:
                    issue["fields"]["labels"].append("mastermind-pilot-reset")
                return httpx.Response(204)
            issue["fields"]["status"]["statusCategory"]["key"] = self.category
            return httpx.Response(200, json=issue)
        pytest.fail(f"Unexpected synthetic Jira request: {method} {path}")

    def adapter(self, client, *, project_key=None):
        return JiraCloud(client, SYNTHETIC_ORIGIN, "http://127.0.0.1:55491", synthetic=True, project_key=project_key)


def test_lost_create_response_uses_scoped_read_and_never_recreates():
    provider = SyntheticJira()
    provider.create_failure = "lost_response"
    job = Delivery(id=uuid4(), lease=uuid4(), mode="synthetic", origin=SYNTHETIC_ORIGIN,
                   project_key="PILOT", issue_type_id="10001", state="queued")

    async def journey():
        async with httpx.AsyncClient(transport=provider.transport(), auth=("fixture", "fictional")) as client:
            jira = provider.adapter(client)
            await jira.verify_destination(job)
            with pytest.raises(JiraProblem, match="create_uncertain"):
                await jira.create(job)
            provider.search_hidden = True
            with pytest.raises(JiraProblem, match="issue_not_found"):
                await jira.reconcile(job)
            provider.search_hidden = False
            delivered = await jira.reconcile(job)
            assert provider.creates == 1 and delivered.key == "PILOT-1" and delivered.status == "open"
            provider.category = "done"
            linked = job.model_copy(update={"issue_id": delivered.id})
            assert (await jira.status(linked)).status == "done"
            await jira.label_reset(linked)
            await jira.label_reset(linked)
            assert sum(request.method == "PUT" for request in provider.requests) == 1
            provider.issues[job.label]["fields"]["issuetype"]["id"] = "99999"
            with pytest.raises(JiraProblem, match="issue_not_found"):
                await jira.reconcile(job)

    asyncio.run(journey())


@pytest.mark.parametrize("origin", ["http://sample.atlassian.net", "https://sample.atlassian.net:8443",
    "https://sample.atlassian.net.invalid", "https://sample.atlassian.net/path", SYNTHETIC_ORIGIN])
def test_worker_requires_approved_cloud_origin(origin):
    with pytest.raises(ValueError):
        JiraCloud(None, origin, "https://workspace.example.test")


def test_unverified_mapping_rate_limit_and_redirect_contract():
    provider = SyntheticJira()
    job = Delivery(id=uuid4(), lease=uuid4(), mode="synthetic", origin=SYNTHETIC_ORIGIN,
                   project_key="PILOT", issue_type_id="10001", state="queued")

    async def journey():
        async with httpx.AsyncClient(transport=provider.transport(), auth=("fixture", "fictional")) as client:
            jira = provider.adapter(client)
            with pytest.raises(JiraProblem, match="mapping_unverified"):
                await jira.verify_destination(job.model_copy(update={"issue_type_id": "99999"}))
            provider.create_failure = "rate_limited"
            with pytest.raises(JiraProblem) as failure:
                await jira.create(job)
            assert failure.value.code == "rate_limited" and failure.value.retry_after == 90

        def redirect(request):
            assert request.url.host == "jira.example.invalid"
            return httpx.Response(307, headers={"Location": "https://refuse.example.invalid/"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(redirect), follow_redirects=True) as client:
            with pytest.raises(JiraProblem, match="create_uncertain"):
                await provider.adapter(client).create(job)

    asyncio.run(journey())
