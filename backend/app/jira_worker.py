"""Run the Jira outbox worker independently of the web and API processes."""

import argparse
import asyncio
import logging
import os
from uuid import UUID

import httpx

from .jira import Delivery, Issue, JiraCloud, JiraProblem
from .supabase import trusted_origin

log = logging.getLogger(__name__)


class JiraQueue:
    def __init__(self, client: httpx.AsyncClient, origin: str, worker_key: str):
        self.client = client
        self.origin = trusted_origin(origin, allow_loopback=True)
        self.headers = {"apikey": worker_key, "Authorization": f"Bearer {worker_key}"}

    async def rpc(self, function: str, **payload):
        async with asyncio.timeout(10):
            response = await self.client.post(f"{self.origin}/rest/v1/rpc/{function}", headers=self.headers, json=payload)
            response.raise_for_status()
            return response.json()


async def deliver_once(queue: JiraQueue, jira: JiraCloud, *, pilot_organization: UUID | None = None) -> UUID | None:
    scope = {"p_mode": jira.mode, "p_origin": jira.origin}
    if pilot_organization is None:
        claimed = await queue.rpc("claim_jira_delivery", **scope)
    else:
        if jira.project_key is None:
            raise ValueError("The pilot Jira destination must be pinned")
        claimed = await queue.rpc("claim_pilot_jira_delivery", **scope, p_org=str(pilot_organization),
                                  p_project=jira.project_key)
    if claimed is None:
        return None
    job = Delivery.model_validate(claimed)
    claim = {"p_request": str(job.id), "p_lease": str(job.lease)}
    issue: Issue | None = None
    problem: JiraProblem | None = None
    try:
        if job.state == "queued":
            await jira.verify_destination(job)
            if await queue.rpc("begin_jira_create", **claim) is not True:
                return job.id
            issue = await jira.create(job)
        elif job.state == "reconciling":
            issue = await jira.reconcile(job)
        else:
            issue = await jira.status(job)
    except JiraProblem as error:
        problem = error

    recorded = await queue.rpc("finish_jira_delivery", **claim,
        p_result=problem.code if problem else "success", p_retry_after=problem.retry_after if problem else 0,
        p_issue_id=issue.id if issue else None, p_issue_key=issue.key if issue else None,
        p_issue_status=issue.status if issue else None)
    if recorded is not True:
        log.warning("Jira lease could not be finalized for request %s", job.id)
    return job.id


async def run(*, once: bool) -> None:
    if os.getenv("MASTERMIND_JIRA_MODE") != "sandbox":
        raise ValueError("Jira dispatch is disabled")
    key = os.environ["MASTERMIND_JIRA_WORKER_KEY"]
    email, token = os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"]
    if not key or not email or not token:
        raise ValueError("Jira worker credentials must not be empty")
    options = {"timeout": 8, "follow_redirects": False, "trust_env": False}
    async with httpx.AsyncClient(**options) as db_client, httpx.AsyncClient(
        auth=(email, token), headers={"Accept": "application/json"}, **options
    ) as jira_client:
        queue = JiraQueue(db_client, os.environ["SUPABASE_URL"], key)
        jira = JiraCloud(jira_client, os.environ["JIRA_BASE_URL"], os.environ["MASTERMIND_JIRA_WORKSPACE_ORIGIN"],
                         project_key=os.environ.get("JIRA_PROJECT_KEY") or None)
        while True:
            try:
                processed = await deliver_once(queue, jira)
            except (httpx.HTTPError, TimeoutError, ValueError):
                log.warning("Jira queue unavailable; unfinished leases will expire")
                if once:
                    raise
                processed = None
            if once:
                return
            if processed is None:
                await asyncio.sleep(5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Check for and process at most one due delivery")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(run(once=args.once))
    except KeyboardInterrupt:
        pass
    except (KeyError, ValueError, httpx.HTTPError, httpx.InvalidURL, TimeoutError):
        parser.exit(1, "Jira worker stopped: check sandbox configuration and queue availability.\n")


if __name__ == "__main__":
    main()
