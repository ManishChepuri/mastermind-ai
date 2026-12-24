"""Drain a bounded batch of current source revisions with an isolated operator credential."""

import argparse
import asyncio
import json
import os
from dataclasses import dataclass
from uuid import UUID

import httpx

from .retrieval import AzureRetrieval, KnowledgeSource
from .supabase import trusted_origin


@dataclass
class IndexReport:
    ready: int = 0
    failed: int = 0
    no_longer_current: int = 0


async def index_batch(database: httpx.AsyncClient, provider: httpx.AsyncClient, *, origin: str,
                      headers: dict[str, str], azure: AzureRetrieval, limit: int,
                      pilot_organization: UUID | None = None) -> IndexReport:
    async def rpc(name: str, **params):
        response = await database.post(f"{origin}/rest/v1/rpc/{name}", headers=headers, json=params)
        response.raise_for_status()
        return response.json()

    if not 1 <= limit <= 20:
        raise ValueError("Invalid index batch size")
    if pilot_organization is None:
        rows = await rpc("read_knowledge_index_jobs", p_profile=azure.profile, p_limit=limit)
    else:
        rows = await rpc("read_pilot_knowledge_index_jobs", p_org=str(pilot_organization), p_profile=azure.profile,
                         p_limit=limit)
    if not isinstance(rows, list) or len(rows) > limit:
        raise ValueError("Invalid indexing batch")
    report = IndexReport()
    for row in rows:
        source = KnowledgeSource.model_validate(row)
        if pilot_organization is not None and source.organization_id != pilot_organization:
            raise ValueError("Index job outside the enrolled pilot")
        current = await rpc("knowledge_index_job_is_current", p_source=str(source.id), p_revision=source.revision)
        if current is False:
            report.no_longer_current += 1
            continue
        if current is not True:
            raise ValueError("Invalid indexing eligibility response")
        try:
            async with asyncio.timeout(30):
                await azure.index_source(provider, source)
            ready = True
        except (TimeoutError, httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, OverflowError):
            ready = False
        recorded = await rpc("record_knowledge_index_job", p_source=str(source.id), p_revision=source.revision,
                             p_profile=azure.profile, p_ready=ready)
        if recorded is False:
            report.no_longer_current += 1
        elif recorded is not True:
            raise ValueError("Invalid indexing receipt")
        elif ready:
            report.ready += 1
        else:
            report.failed += 1
    return report


async def run(limit: int) -> IndexReport:
    origin = trusted_origin(os.environ["SUPABASE_URL"], allow_loopback=True)
    credential = os.environ["MASTERMIND_INDEX_SUPABASE_SERVICE_ROLE_KEY"].strip()
    if not credential:
        raise ValueError("Missing worker credentials")
    headers = {"apikey": credential, "Authorization": f"Bearer {credential}"}
    azure = AzureRetrieval.from_environment(indexing=True)
    async with (httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as database,
                httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as provider,
                azure.authorized() as authenticated):
        return await index_batch(database, provider, origin=origin, headers=headers, azure=authenticated, limit=limit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, choices=range(1, 21), metavar="1..20", default=10)
    args = parser.parse_args()
    try:
        report = asyncio.run(run(args.limit))
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError):
        # Never print provider exceptions or response bodies: they can contain private data.
        print("Indexing could not complete. Check the worker configuration and dependencies.")
        return 1
    print(json.dumps(vars(report)))
    return int(report.failed > 0)


if __name__ == "__main__":
    raise SystemExit(main())
