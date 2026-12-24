"""Minimal Jira Cloud REST v3 adapter. Only the worker holds Jira credentials."""

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Annotated, Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, StringConstraints

from .supabase import trusted_origin

SANDBOX_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.atlassian\.net")
SYNTHETIC_ORIGIN = "https://jira.example.invalid"
PILOT_RESET_LABEL = "mastermind-pilot-reset"
ProjectKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{1,19}$")]
IssueId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,19}$")]
IssueStatus = Literal["open", "in_progress", "done", "unknown"]


class Delivery(BaseModel):
    id: UUID
    lease: UUID
    mode: Literal["sandbox", "synthetic"]
    origin: str
    project_key: ProjectKey
    issue_type_id: IssueId
    issue_id: IssueId | None = None
    state: Literal["queued", "reconciling", "delivered"]

    @property
    def label(self) -> str:
        return f"mastermind-{self.id}"


class Issue(BaseModel):
    id: IssueId
    key: str = Field(pattern=r"^[A-Z][A-Z0-9]{1,19}-[1-9][0-9]{0,19}$")
    status: IssueStatus = "unknown"
    reset_labeled: bool = False


@dataclass(frozen=True)
class JiraProblem(Exception):
    code: str
    retry_after: int = 0


class JiraCloud:
    def __init__(self, client: httpx.AsyncClient, origin: str, workspace_origin: str, *, synthetic: bool = False,
                 project_key: str | None = None):
        self.origin = trusted_origin(origin)
        url = httpx.URL(self.origin)
        if synthetic:
            if self.origin != SYNTHETIC_ORIGIN:
                raise ValueError("Invalid synthetic Jira origin")
        elif url.port is not None or not SANDBOX_HOST.fullmatch(url.host):
            raise ValueError("Jira requires the approved Atlassian cloud sandbox origin")
        self.mode = "synthetic" if synthetic else "sandbox"
        self.workspace_origin = trusted_origin(workspace_origin, allow_loopback=synthetic)
        if project_key is not None and not re.fullmatch(r"[A-Z][A-Z0-9]{1,19}", project_key):
            raise ValueError("Invalid approved Jira project")
        self.project_key = project_key
        self.client = client

    async def verify_destination(self, job: Delivery) -> None:
        project = await self._request(job, "GET", f"/project/{job.project_key}")
        if project.get("key") != job.project_key or project.get("archived") is True:
            raise JiraProblem("mapping_unverified")
        types = project.get("issueTypes")
        if not isinstance(types, list) or not any(isinstance(item, dict) and item.get("id") == job.issue_type_id
                                                  and item.get("subtask") is False for item in types):
            raise JiraProblem("mapping_unverified")

    async def create(self, job: Delivery) -> Issue:
        # Never copy user text, Platform fields, source metadata, names, or audiences to Jira.
        link = f"{self.workspace_origin}/?request={job.id}"
        data = await self._request(job, "POST", "/issue", json={"fields": {
            "project": {"key": job.project_key}, "issuetype": {"id": job.issue_type_id},
            "summary": "MasterMind team request", "labels": [job.label],
            "description": {"type": "doc", "version": 1, "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": f"MasterMind receipt: {job.id}"}]},
                {"type": "paragraph", "content": [{"type": "text", "text": "Open request in MasterMind (sign-in required)",
                    "marks": [{"type": "link", "attrs": {"href": link}}]}]},
            ]},
        }})
        try:
            return self._issue(job, data, inspect_fields=False)
        except JiraProblem:
            # A malformed success response is as ambiguous as a lost response.
            raise JiraProblem("create_uncertain") from None

    async def reconcile(self, job: Delivery) -> Issue:
        result = await self._request(job, "GET", "/search/jql", params={
            "jql": f'project = "{job.project_key}" AND labels = "{job.label}"',
            "fields": "project,issuetype,labels,status", "maxResults": "2",
        })
        issues = result.get("issues")
        if not isinstance(issues, list):
            raise JiraProblem("provider_unavailable")
        if len(issues) > 1 or result.get("nextPageToken") or result.get("isLast") is False:
            raise JiraProblem("multiple_matches")
        if not issues:
            raise JiraProblem("issue_not_found")
        return self._issue(job, issues[0])

    async def status(self, job: Delivery) -> Issue:
        if not job.issue_id:
            raise JiraProblem("provider_unavailable")
        data = await self._request(job, "GET", f"/issue/{job.issue_id}", params={"fields": "project,issuetype,labels,status"})
        issue = self._issue(job, data)
        if issue.id != job.issue_id:
            raise JiraProblem("issue_not_found")
        return issue

    async def label_reset(self, job: Delivery) -> None:
        issue = await self.status(job) if job.issue_id else await self.reconcile(job)
        # Verify the exact receipt label, project, and issue type before updating anything.
        if not issue.reset_labeled:
            await self._request(job, "PUT", f"/issue/{issue.id}", params={"notifyUsers": "false"},
                                json={"update": {"labels": [{"add": PILOT_RESET_LABEL}]}})

    def _issue(self, job: Delivery, data: object, *, inspect_fields: bool = True) -> Issue:
        try:
            issue = Issue.model_validate(data)
            if not issue.key.startswith(f"{job.project_key}-"):
                raise ValueError
            if inspect_fields:
                fields = data["fields"]
                if (fields["project"]["key"] != job.project_key or fields["issuetype"]["id"] != job.issue_type_id
                        or not isinstance(fields["labels"], list) or job.label not in fields["labels"]):
                    raise ValueError
                issue.reset_labeled = PILOT_RESET_LABEL in fields["labels"]
                category = fields["status"]["statusCategory"]["key"]
                issue.status = {"new": "open", "indeterminate": "in_progress", "done": "done"}.get(category, "unknown")
            return issue
        except (ValueError, KeyError, TypeError):
            raise JiraProblem("issue_not_found") from None

    async def _request(self, job: Delivery, method: str, path: str, **kwargs) -> dict:
        if (job.mode, job.origin) != (self.mode, self.origin) or (
            self.project_key is not None and job.project_key != self.project_key
        ):
            raise JiraProblem("provider_rejected")
        is_create = method == "POST"
        uncertain_or_down = "create_uncertain" if is_create else "provider_unavailable"
        try:
            async with asyncio.timeout(12):
                response = await self.client.request(method, f"{self.origin}/rest/api/3{path}",
                    follow_redirects=False, **kwargs)
            if method == "PUT" and response.status_code == 204:
                return {}
            if response.status_code == (201 if is_create else 200):
                body = response.json()
                if not isinstance(body, dict):
                    raise ValueError
                return body
        except (httpx.HTTPError, ValueError, TimeoutError):
            raise JiraProblem(uncertain_or_down) from None
        if response.status_code == 429:
            raise JiraProblem("rate_limited", _retry_seconds(response.headers.get("Retry-After", "")))
        if response.status_code in (400, 401, 403, 404, 422):
            if not is_create and response.status_code == 404:
                raise JiraProblem("mapping_unverified" if path.startswith("/project/") else "issue_not_found")
            raise JiraProblem("provider_rejected")
        raise JiraProblem(uncertain_or_down)


def _retry_seconds(value: str) -> int:
    try:
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            return min(int(value), 86400)
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            return 0
        return max(0, min(86400, int((when - datetime.now(UTC)).total_seconds())))
    except (ValueError, TypeError, OverflowError):
        return 0
