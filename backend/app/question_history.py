"""Private question receipts are rendered against a currently visible source, never a cached answer."""

import hashlib
import json
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel

from .live_knowledge import RetrievalReceipt
from .retrieval import KnowledgeSource


class CurrentSource(Protocol):
    id: UUID
    title: str
    content: str


class Citation(BaseModel):
    source_id: UUID
    title: str
    excerpt: str
    start: int
    end: int
    kind: Literal["policy", "document", "approved_answer"] = "document"
    owner: str | None = None
    version: int | None = None
    published_at: datetime | None = None
    page: int | None = None


class StoredQuestion(BaseModel):
    id: UUID
    question: str
    created_at: datetime
    outcome: Literal["answer", "gap"]
    source_id: UUID | None = None
    source_fingerprint: str | None = None
    citation_start: int | None = None
    citation_end: int | None = None


class QuestionEntry(BaseModel):
    id: UUID
    question: str
    created_at: datetime
    outcome: Literal["answer", "gap", "source_unavailable", "clarify", "conflict", "access", "outside_scope", "routed"]
    message: str
    citations: list[Citation]
    route_id: UUID | None = None


class QuestionHistory(BaseModel):
    questions: list[QuestionEntry]


def fingerprint(source: CurrentSource) -> str:
    return hashlib.sha256(json.dumps([source.title, source.content], ensure_ascii=False).encode("utf-8")).hexdigest()


def render_question(saved: StoredQuestion, source: CurrentSource | None) -> QuestionEntry:
    identity = {"id": saved.id, "question": saved.question, "created_at": saved.created_at}
    if saved.outcome == "gap":
        return QuestionEntry(**identity, outcome="gap", message="No supporting passage was found.", citations=[])
    start, end = saved.citation_start, saved.citation_end
    if (source is None or source.id != saved.source_id or start is None or end is None
            or not 0 <= start < end <= len(source.content) or fingerprint(source) != saved.source_fingerprint):
        return QuestionEntry(**identity, outcome="source_unavailable",
                             message="The original source is no longer available.", citations=[])
    excerpt = source.content[start:end]
    return QuestionEntry(**identity, outcome="answer", message=excerpt, citations=[
        Citation(source_id=source.id, title=source.title, excerpt=excerpt, start=start, end=end),
    ])


def render_retrieval(saved: StoredQuestion, receipt: RetrievalReceipt, sources: dict[UUID, KnowledgeSource]) -> QuestionEntry:
    identity = {"id": saved.id, "question": saved.question, "created_at": saved.created_at}
    if receipt.decision != "answer":
        messages = {
            "clarify": "Please specify the system, dataset, or policy you mean so MasterMind can find an answer or a verified owner.",
            "conflict": "The available guidance conflicts. Clarify which policy or environment applies before proceeding.",
            "access": "MasterMind cannot safely answer or share this question. Try a version without sensitive details.",
            "outside_scope": f"The verified owner, {receipt.team}, is outside this project's selected scope. Ask the project owner to add it before resubmitting.",
            "handoff_available": f"The available sources do not cover this question. Review what to share with {receipt.team}.",
            "routed": "The available sources do not cover this question. Your request was sent to the verified owning team.",
        }
        return QuestionEntry(**identity, outcome="gap" if receipt.decision == "handoff_available" else receipt.decision,
                             message=messages[receipt.decision], citations=[], route_id=receipt.route_id)
    citations = []
    for locator in receipt.locators:
        source = sources.get(locator.source_id)
        if source is None or source.revision != locator.revision or not 0 <= locator.start < locator.end <= len(source.content):
            break
        citations.append(Citation(source_id=source.id, title=source.title, kind=source.kind, owner=source.owner,
                                  version=source.version, published_at=source.published_at, start=locator.start,
                                  page=1 + source.content.count("\f", 0, locator.start) if source.source_format == "pdf" else None,
                                  end=locator.end, excerpt=source.content[locator.start:locator.end]))
    else:
        if citations:
            return QuestionEntry(**identity, outcome="answer", message="\n\n".join(c.excerpt for c in citations), citations=citations)
    return QuestionEntry(**identity, outcome="source_unavailable", message="The original source is no longer available.", citations=[])
