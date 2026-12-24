"""Authorize canonical knowledge before ranking, again before generation, and on every receipt read."""

import os
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .retrieval import MAX_SOURCES, AzureRetrieval, KnowledgeSource
from .supabase import ServiceError, SupabaseSession, unavailable


class Route(BaseModel):
    id: UUID
    topic: str
    selected: bool
    automatic: bool
    team: str
    team_id: UUID


class Directory(BaseModel):
    shareable: bool
    routes: list[Route]


class Locator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: UUID
    revision: str
    start: int = Field(ge=0)
    end: int = Field(gt=0, le=8000)


class RetrievalReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["answer", "clarify", "conflict", "access", "outside_scope", "handoff_available", "routed"]
    route_id: UUID | None = None
    team: str | None = None
    locators: list[Locator] = Field(default_factory=list, max_length=5)


def index_profile() -> str | None:
    try:
        return AzureRetrieval.from_environment().profile if os.getenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER") == "azure" else None
    except (KeyError, ValueError, httpx.InvalidURL):
        return None


async def read_knowledge(session: SupabaseSession, *, project: UUID | None = None, source: UUID | None = None,
                         profile: str | None = None) -> list[KnowledgeSource]:
    rows = await session.rpc("read_live_knowledge", p_project=str(project) if project else None,
                             p_source=str(source) if source else None, p_profile=profile)
    if not isinstance(rows, list) or len(rows) > MAX_SOURCES:
        raise unavailable()
    return [KnowledgeSource.model_validate(row) for row in rows]


async def directory(session: SupabaseSession, project: UUID, question: str) -> Directory:
    return Directory.model_validate(await session.rpc("project_retrieval_routes", p_project=str(project), p_question=question))


async def resolve_hybrid(session: SupabaseSession, project: UUID, question: str) -> tuple[RetrievalReceipt, list[str] | None]:
    try:
        eligible = await directory(session, project, question)
        if not eligible.shareable:
            return RetrievalReceipt(decision="access"), None
        azure = AzureRetrieval.from_environment()
        snapshot = await read_knowledge(session, project=project, profile=azure.profile)
        if any(source.index_status != "ready" for source in snapshot):
            raise ServiceError(503, "index_not_ready", "Search is updating. Try again when indexing is complete.", True)
        topics = sorted({route.topic for route in eligible.routes})
        if len(topics) > 32:
            raise unavailable()
        async with (httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as provider,
                    azure.authorized() as authenticated):
            hits = await authenticated.search(provider, question, snapshot) if snapshot else []
            # Search results may be stale or fabricated. The entire authorized corpus must still
            # be current so a simultaneous policy change or incomplete index cannot cause a handoff.
            current = await read_knowledge(session, project=project, profile=azure.profile)
            if current != snapshot:
                raise unavailable()
            evidence = azure.evidence(hits, current)
            decision = await authenticated.decide(provider, question, evidence, topics)
            quotes = decision.verified(evidence, topics)
        if current != await read_knowledge(session, project=project, profile=azure.profile):
            raise unavailable()
        expected = [source.key() for source in current]
        if decision.decision == "answer":
            return RetrievalReceipt(decision="answer", locators=[Locator(source_id=item.source.id,
                revision=item.source.revision, start=item.passage.start, end=item.passage.end) for item in quotes]), expected
        if decision.decision != "gap":
            return RetrievalReceipt(decision=decision.decision), expected
        fresh_routes = await directory(session, project, question)
        if fresh_routes != eligible:
            raise unavailable()
        matches = [route for route in fresh_routes.routes if route.topic == decision.topic]
        if len({route.team_id for route in matches}) != 1:
            return RetrievalReceipt(decision="clarify"), expected
        # Multiple sender memberships may reach the same owner. Do not guess which audience to share with.
        selected = [route for route in matches if route.selected]
        if not selected:
            return RetrievalReceipt(decision="outside_scope", team=matches[0].team), expected
        if len(selected) != 1:
            return RetrievalReceipt(decision="clarify"), expected
        return RetrievalReceipt(decision="handoff_available", route_id=selected[0].id, team=selected[0].team), expected
    except (httpx.HTTPError, httpx.InvalidURL, KeyError, IndexError, AttributeError, TypeError, ValueError, OverflowError):
        raise unavailable() from None
