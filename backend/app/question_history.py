"""Private question receipts are rendered against a currently visible source, never a cached answer."""

import hashlib
import json
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel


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
    outcome: Literal["answer", "gap", "source_unavailable"]
    message: str
    citations: list[Citation]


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
