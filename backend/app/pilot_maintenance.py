"""Reset and tick the enrolled fictional pilot. Run only in the separate maintenance worker, never in FastAPI."""

import argparse
import asyncio
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, time
from typing import Literal
from uuid import UUID, uuid4

import httpx
from pydantic import BaseModel, Field

from .index_knowledge import index_batch
from .jira import Delivery, JiraCloud, JiraProblem
from .jira_worker import JiraQueue, deliver_once
from .retrieval import AzureRetrieval, KnowledgeSource


class ResetStep(BaseModel):
    phase: Literal["busy", "done", "draining", "cleared", "rebuilding"]
    wait: int = Field(default=0, ge=0, le=65)
    seed: KnowledgeSource | None = None


async def clear_search_scope(provider: httpx.AsyncClient, azure: AzureRetrieval, organization: UUID) -> int:
    seen: set[str] = set()
    # Query afresh after each batch, also recovering rows written without a database receipt.
    for _ in range(18):
        rows = (await azure._search(provider, "search", {
            "search": "*", "filter": f"organization_id eq '{organization}'", "select": "id", "top": 200,
        }))["value"]
        if not isinstance(rows, list) or len(rows) > 200:
            raise ValueError("Unexpected pilot search cleanup page")
        if not rows:
            return len(seen)
        keys = {row["id"] for row in rows}
        if len(keys) != len(rows) or any(not re.fullmatch(r"[0-9a-f-]{36}-[0-9a-f]{64}-[0-9a-f]{64}-[0-9]+", key)
                                         for key in keys):
            raise ValueError("Unexpected pilot index key")
        seen.update(keys)
        if len(seen) > 2000:
            raise ValueError("Pilot index cleanup limit exceeded")
        result = (await azure._search(provider, "index", {"value": [
            {"@search.action": "delete", "id": key} for key in sorted(keys)
        ]}))["value"]
        if len(result) != len(keys) or {item["key"] for item in result if item["status"] is True} != keys:
            raise ValueError("Search did not acknowledge each scoped deletion")
        await asyncio.sleep(0.75)
    raise ValueError("Pilot index cleanup did not converge")


async def label_archive(queue: JiraQueue, jira: JiraCloud, scope: dict, lease: UUID) -> tuple[int, int]:
    archived = await queue.rpc("pilot_jira_archive_jobs", **scope)
    if not isinstance(archived, list) or len(archived) > 12:
        raise ValueError("Pilot Jira archive is unavailable")
    labeled = 0
    try:
        async with asyncio.timeout(40):
            for data in archived:
                job = Delivery.model_validate({**data, "id": data["request_id"], "lease": lease, "state": "reconciling"})
                try:
                    await jira.label_reset(job)
                    tagged = True
                except JiraProblem:
                    # Jira housekeeping never blocks the data reset. Keep the receipt for a later nightly retry.
                    tagged = False
                if await queue.rpc("record_pilot_jira_archive", **scope, p_request=str(job.id), p_labeled=tagged) is not True:
                    raise ValueError("Pilot Jira archive status was not recorded")
                labeled += int(tagged)
    except TimeoutError:
        pass
    return labeled, len(archived) - labeled


async def reset_pilot(queue: JiraQueue, provider: httpx.AsyncClient, azure: AzureRetrieval,
                      org: UUID, jira: JiraCloud | None) -> dict:
    lease = uuid4()
    scope = {"p_org": str(org), "p_lease": str(lease)}

    async def step(name: str) -> ResetStep:
        result = await queue.rpc("pilot_reset_step", **scope, p_step=name, p_profile=azure.profile)
        return ResetStep.model_validate(result)

    claimed = await step("claim")
    if claimed.phase in ("busy", "done"):
        return {"phase": claimed.phase}
    complete = False
    removed = labeled = pending = 0
    try:
        async with asyncio.timeout(170):
            if claimed.phase == "draining":
                if claimed.wait:
                    await asyncio.sleep(claimed.wait + 1)
                claimed = await step("clear")
            if claimed.phase == "cleared":
                removed = await clear_search_scope(provider, azure, org)
                claimed = await step("rebuild")
            if claimed.phase != "rebuilding" or claimed.seed is None or claimed.seed.organization_id != org:
                raise ValueError("Pilot reset did not return its canonical seed")
            source = claimed.seed
            # Recreating the same chunk keys is safe even if a previous run lost its receipt.
            async with asyncio.timeout(30):
                await azure.index_source(provider, source)
            if await queue.rpc("record_knowledge_index_job", p_source=str(source.id), p_revision=source.revision,
                               p_profile=azure.profile, p_ready=True) is not True:
                raise ValueError("Pilot seed index receipt was not recorded")

            if jira is not None:
                labeled, pending = await label_archive(queue, jira, scope, lease)
            complete = (await step("finish")).phase == "done"
            if not complete:
                raise ValueError("Pilot reset completion was not recorded")
        return {"phase": "done", "search_entries_removed": removed, "jira_labeled": labeled, "jira_pending": pending}
    finally:
        if not complete:
            try:
                await step("release")
            except (httpx.HTTPError, ValueError, TimeoutError):
                # The lease expires; maintenance remains enabled until a retry completes the reset.
                pass


@dataclass
class PilotMaintenance:
    """Scoped clients for one maintenance pass over the enrolled pilot."""
    queue: JiraQueue
    database: httpx.AsyncClient
    provider: httpx.AsyncClient
    azure: AzureRetrieval
    org: UUID
    jira: JiraCloud | None

    async def tick(self) -> dict:
        async with asyncio.timeout(145):
            report = await index_batch(self.database, self.provider, origin=self.queue.origin, headers=self.queue.headers,
                                       azure=self.azure, limit=2, pilot_organization=self.org)
            receipt = await deliver_once(self.queue, self.jira, pilot_organization=self.org) if self.jira else None
        return {"index": asdict(report), "jira_processed": receipt is not None}

    async def reset(self) -> dict:
        return await reset_pilot(self.queue, self.provider, self.azure, self.org, self.jira)

    async def reset_pending(self) -> bool:
        pending = await self.queue.rpc("pilot_reset_pending", p_org=str(self.org))
        if not isinstance(pending, bool):
            raise ValueError("Invalid pilot reset status")
        return pending

    async def next_work_in(self) -> int | None:
        jira = self.jira
        seconds = await self.queue.rpc("pilot_next_work_seconds", p_org=str(self.org), p_profile=self.azure.profile,
                                       p_mode=jira.mode if jira else None, p_origin=jira.origin if jira else None,
                                       p_project=jira.project_key if jira else None)
        if seconds is not None and (not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0):
            raise ValueError("Invalid pilot work schedule")
        return seconds


@asynccontextmanager
async def maintenance():
    org = UUID(os.environ["MASTERMIND_PILOT_ORGANIZATION_ID"])
    key = os.environ["MASTERMIND_INDEX_SUPABASE_SERVICE_ROLE_KEY"]
    if not key:
        raise ValueError("Missing pilot worker credential")
    azure = AzureRetrieval.from_environment(indexing=True)
    options = {"timeout": 8, "follow_redirects": False, "trust_env": False}
    jira_enabled = os.getenv("MASTERMIND_JIRA_MODE") == "sandbox"
    auth = (os.environ["JIRA_EMAIL"], os.environ["JIRA_API_TOKEN"]) if jira_enabled else None
    if auth and not all(auth):
        raise ValueError("Missing pilot worker Jira credential")
    async with (httpx.AsyncClient(**options) as database, httpx.AsyncClient(**options) as provider,
                httpx.AsyncClient(**options, auth=auth, headers={"Accept": "application/json"}) as jira_client,
                azure.authorized() as authorized):
        queue = JiraQueue(database, os.environ["SUPABASE_URL"], key)
        jira = JiraCloud(jira_client, os.environ["JIRA_BASE_URL"], os.environ["MASTERMIND_JIRA_WORKSPACE_ORIGIN"],
                         project_key=os.environ["JIRA_PROJECT_KEY"]) if jira_enabled else None
        yield PilotMaintenance(queue, database, provider, authorized, org, jira)


async def run(*, tick: bool) -> dict:
    async with maintenance() as pilot:
        return await pilot.tick() if tick else await pilot.reset()


# A daily Vercel Hobby cron asks for the nightly reset at 05:00 UTC and may fire at any point in that hour.
# The reset only starts inside this window, so a stray or late request never wipes the day's activity.
RESET_WINDOW = (time(5, 0), time(6, 0))
# Bounds one wake-up so the worker scales back to zero promptly; anything left over waits for the next wake-up.
MAX_PASSES = 6
# Errors that a later wake-up can clear.
TRANSIENT = (ValueError, TypeError, httpx.HTTPError, httpx.InvalidURL, TimeoutError)


def reset_due(now: datetime) -> bool:
    return RESET_WINDOW[0] <= now.astimezone(UTC).time() < RESET_WINDOW[1]


async def wake(pilot: PilotMaintenance, *, nightly: bool, now: datetime) -> dict:
    """Resume an unfinished reset or run the nightly one when due, drain index and Jira work, and report when more is due."""
    result: dict = {"reset": None, "passes": 0, "next_in": None}
    # The database records the reset day, so a repeated nightly request returns "done" without a second reset.
    # An interrupted reset keeps writes paused, so any wake-up resumes it from its durable phase.
    if await pilot.reset_pending() or (nightly and reset_due(now)):
        result["reset"] = (await pilot.reset())["phase"]
    while result["passes"] < MAX_PASSES:
        result["passes"] += 1
        report = await pilot.tick()
        if not report["jira_processed"] and not any(report["index"].values()):
            break
    result["next_in"] = await pilot.next_work_in()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tick", action="store_true", help="Process up to two sources and one Jira delivery instead of resetting")
    args = parser.parse_args()
    try:
        report = asyncio.run(run(tick=args.tick))
    except (KeyError, *TRANSIENT):
        # SQL and provider exceptions can contain private content or credential details.
        print("Pilot maintenance did not complete. Check the scoped settings and retry.")
        return 1
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
