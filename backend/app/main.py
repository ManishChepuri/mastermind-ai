"""Authenticated live workspace and grounded retrieval API, separate from the demo."""

import asyncio
import base64
import binascii
import os
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from .live_knowledge import RetrievalReceipt, index_profile, read_knowledge, resolve_hybrid
from .pdf_extract import MAX_PDF_BYTES, extract_pdf
from .question_history import QuestionEntry, QuestionHistory, StoredQuestion, fingerprint, render_question, render_retrieval
from .retrieval import Passage, extractive_pick, passages
from .supabase import ServiceError, SupabaseSession, trusted_origin, unavailable, verified_session
from .team_requests import router as team_requests_router
from .worker_wake import worker_wake


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # A cold start means the pilot was idle: let the worker resume an interrupted reset and retry leftover work.
    if wake := worker_wake():
        wake.request()
    yield


app = FastAPI(title="MasterMind live API", version="0.4.0", lifespan=lifespan)
app.include_router(team_requests_router)

if web_origin := os.environ.get("MASTERMIND_WEB_ORIGIN"):
    app.add_middleware(CORSMiddleware, allow_origins=[trusted_origin(web_origin, allow_loopback=True)],
                       allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key"])


class Project(BaseModel):
    id: UUID
    organization_id: UUID
    name: str
    external_reference: str | None
    visibility: str
    can_ingest: bool


class ProjectList(BaseModel):
    projects: list[Project]


class DocumentRef(BaseModel):
    id: UUID
    project_id: UUID
    title: str


class Document(DocumentRef):
    content: str


class IngestDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: UUID
    title: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    content: Annotated[str, StringConstraints(min_length=1, max_length=8000, pattern=r"^[^\x00]+$")]
    source_format: Literal["text", "markdown"] = "text"
    is_policy: bool = False


class IngestPDF(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: UUID
    title: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    pdf: Annotated[str, StringConstraints(min_length=1, max_length=349528)]
    is_policy: bool = False


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: UUID
    question: Annotated[str, StringConstraints(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]
    allow_handoff: bool = False


class SourceReference(DocumentRef):
    kind: Literal["policy", "document", "approved_answer"]
    owner: str
    version: int | None
    published_at: str
    revision: str
    index_status: Literal["pending", "ready", "failed"] | None


PROJECT_FIELDS = "id,organization_id,name,external_reference,visibility,creator_id"
DOCUMENT_FIELDS = "id,project_id,title,content"


@app.middleware("http")
async def prevent_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/v1/"):
        response.headers["Cache-Control"] = "no-store"
        # Uploads, approvals, withdrawals and Jira requests queue worker jobs. Questions never do.
        if request.method == "POST" and response.status_code < 400 and request.url.path != "/v1/ask" and (wake := worker_wake()):
            wake.request()
    return response


@app.exception_handler(ServiceError)
async def service_error(request: Request, exc: ServiceError):
    return JSONResponse(status_code=exc.status, content={"error": {
        "code": exc.code, "message": exc.message, "retry": exc.retry,
        "correlation_id": str(uuid4()),
    }})


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # Do not include raw document or question inputs in validation failures.
    return await service_error(request, ServiceError(422, "invalid_request", "The request was invalid."))


def project_summary(row: dict, session: SupabaseSession) -> Project:
    return Project.model_validate({**row, "can_ingest": UUID(row["creator_id"]) == session.subject})


async def visible_project(session: SupabaseSession, project_id: UUID) -> Project:
    rows = await session.rows("projects", id=f"eq.{project_id}", select=PROJECT_FIELDS)
    if not rows:
        raise ServiceError(404, "not_found", "Project not found.")
    return project_summary(rows[0], session)


async def visible_document(session: SupabaseSession, source_id: UUID) -> Document:
    rows = await session.rows("project_documents", id=f"eq.{source_id}", select=DOCUMENT_FIELDS)
    if not rows:
        raise ServiceError(404, "not_found", "Document not found.")
    return Document.model_validate(rows[0])


async def current_documents(session: SupabaseSession, project_id: UUID) -> dict[UUID, Document]:
    rows = await session.rows("project_documents", project_id=f"eq.{project_id}", select=DOCUMENT_FIELDS, order="id", limit=65)
    if len(rows) > 64:
        raise unavailable()
    sources = [Document.model_validate(row) for row in rows]
    return {source.id: source for source in sources}


@app.get("/v1/health")
async def health():
    return {"status": "ok"}


@app.get("/v1/me/projects", response_model=ProjectList)
async def projects(request: Request):
    async with verified_session(request) as session:
        rows = await session.rows("projects", select=PROJECT_FIELDS, order="name.asc,id.asc")
        return {"projects": [project_summary(row, session) for row in rows]}


@app.get("/v1/projects/{project_id}", response_model=Project)
async def project(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        return await visible_project(session, project_id)


@app.post("/v1/documents/ingest", response_model=DocumentRef, status_code=201)
async def ingest(body: IngestDocument, request: Request):
    async with verified_session(request) as session:
        await visible_project(session, body.project_id)
        return DocumentRef.model_validate(await session.ingest(body.project_id, body.title, body.content,
                                                               body.source_format, body.is_policy))


@app.post("/v1/documents/ingest-pdf", response_model=DocumentRef, status_code=201)
async def ingest_pdf(request: Request):
    async with verified_session(request) as session:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 360_000:
                raise ServiceError(413, "source_too_large", "Choose a PDF under 256 KiB.")
            raw.extend(chunk)
        try:
            body = IngestPDF.model_validate_json(raw)
            original = base64.b64decode(body.pdf, validate=True)
        except (ValueError, binascii.Error):
            raise ServiceError(422, "invalid_pdf", "Choose a readable, text-based PDF.") from None
        project = await visible_project(session, body.project_id)
        if not project.can_ingest:
            raise ServiceError(403, "forbidden", "Only the project creator can ingest a document.")
        if len(original) > MAX_PDF_BYTES:
            raise ServiceError(413, "source_too_large", "Choose a PDF under 256 KiB.")
        status, text = await extract_pdf(original)
        if status != "ok":
            message = {"encrypted": "Encrypted PDFs are not supported.", "scanned": "This PDF has no readable text.",
                       "too_large": "Choose a PDF with up to 12 pages and 8,000 extracted characters."}.get(
                           status, "Choose a readable, text-based PDF.")
            raise ServiceError(422, f"pdf_{status}", message)
        saved = await session.rpc("ingest_pdf_source", p_project=str(body.project_id), p_title=body.title,
                                  p_text=text, p_base64=body.pdf, p_policy=body.is_policy)
        if saved["state"] == "ok":
            return DocumentRef.model_validate(saved["source"])
        if saved["state"] == "exists":
            raise ServiceError(409, "document_exists", "The project already has this document.")
        if saved["state"] == "forbidden":
            raise ServiceError(403, "forbidden", "Only the project creator can ingest a document.")
        raise unavailable()


@app.get("/v1/documents/{source_id}", response_model=Document)
async def document(source_id: UUID, request: Request):
    async with verified_session(request) as session:
        return await visible_document(session, source_id)


@app.get("/v1/sources/{source_id}", response_model=Document)
async def source(source_id: UUID, request: Request):
    async with verified_session(request) as session:
        rows = await read_knowledge(session, source=source_id)
        if len(rows) != 1:
            raise ServiceError(404, "not_found", "Source not found.")
        return Document.model_validate(rows[0].model_dump())


@app.get("/v1/projects/{project_id}/knowledge", response_model=list[SourceReference])
async def knowledge(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        await visible_project(session, project_id)
        profile = index_profile()
        sources = await read_knowledge(session, project=project_id, profile=profile)
        await visible_project(session, project_id)
        return [{**source.model_dump(mode="json", exclude={"content", "question"}),
                 "index_status": source.index_status if profile else None} for source in sources]


async def choose_passage(session: SupabaseSession, body: Ask) -> tuple[Document, Passage] | None:
    # Preserve the original no-cloud document-only smoke-test behavior.
    for source in (await current_documents(session, body.project_id)).values():
        evidence = passages(source.content)
        index = extractive_pick(body.question, evidence)
        if index is not None:
            if await visible_document(session, source.id) != source:
                raise unavailable()
            return source, evidence[index]
    return None


async def render_entries(session: SupabaseSession, project_id: UUID, saved: list[StoredQuestion],
                         *, single: UUID | None = None) -> list[QuestionEntry]:
    receipts = await session.rpc("read_project_retrievals", p_project=str(project_id), p_id=str(single) if single else None)
    legacy = await current_documents(session, project_id) if any(item.source_id for item in saved) else {}
    current = {item.id: item for item in await read_knowledge(session, project=project_id)} if receipts else {}
    await visible_project(session, project_id)
    replies = []
    for entry in saved:
        if str(entry.id) in receipts:
            replies.append(render_retrieval(entry, RetrievalReceipt.model_validate(receipts[str(entry.id)]), current))
        else:
            replies.append(render_question(entry, legacy.get(entry.source_id)))
    return replies


@app.get("/v1/projects/{project_id}/questions", response_model=QuestionHistory)
async def question_history(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        await visible_project(session, project_id)
        rows = await session.rpc("list_project_questions", p_project=str(project_id))
        saved = [StoredQuestion.model_validate(row) for row in rows]
        return QuestionHistory(questions=await render_entries(session, project_id, saved))


@app.post("/v1/ask", response_model=QuestionEntry)
async def ask(body: Ask, request: Request, idempotency_key: Annotated[UUID | None, Header()] = None):
    async with verified_session(request) as session:
        await visible_project(session, body.project_id)
        if idempotency_key is None:
            raise ServiceError(422, "missing_idempotency_key", "Provide an Idempotency-Key for the question.")
        lease = str(uuid4())
        result = await session.rpc("claim_project_question", p_project=str(body.project_id),
                                   p_key=str(idempotency_key), p_question=body.question, p_lease=lease,
                                   p_allow_handoff=body.allow_handoff)
        state = result["state"]
        if state == "conflict":
            raise ServiceError(409, "idempotency_conflict", "This key was already used for a different submission.")
        if state == "busy":
            raise ServiceError(409, "question_in_progress", "This question is still being answered. Try again.", True)
        if state == "finished":
            saved = StoredQuestion.model_validate(result["entry"])
            [entry] = await render_entries(session, body.project_id, [saved], single=saved.id)
            return entry
        if state != "claimed":
            raise unavailable()

        receipt, claimed_at = result["id"], result["created_at"]
        finished = False
        try:
            # Bound the work below the database lease, so another caller can retry abandoned work.
            async with asyncio.timeout(45):
                mode = os.getenv("MASTERMIND_LIVE_RETRIEVAL_PROVIDER", "disabled")
                if mode == "azure":
                    retrieval, expected = await resolve_hybrid(session, body.project_id, body.question)
                    result = await session.rpc("finish_project_retrieval", p_id=receipt, p_lease=lease,
                                               p_result=retrieval.model_dump(mode="json", exclude_none=True),
                                               p_auto=body.allow_handoff, p_expected=expected)
                    if result is None:
                        await visible_project(session, body.project_id)
                        raise unavailable()
                    finished = True
                    saved = StoredQuestion(id=receipt, question=body.question, created_at=claimed_at, outcome="gap")
                    [entry] = await render_entries(session, body.project_id, [saved], single=saved.id)
                    return entry
                if mode != "extractive":
                    raise unavailable()
                selected = await choose_passage(session, body)
                source, match = selected or (None, None)
                saved = StoredQuestion(id=receipt, question=body.question, created_at=result["created_at"],
                                      outcome="answer" if source else "gap", source_id=source.id if source else None,
                                      source_fingerprint=fingerprint(source) if source else None,
                                      citation_start=match.start if match else None, citation_end=match.end if match else None)
                finished = await session.rpc("finish_project_question", p_id=receipt, p_lease=lease,
                                            p_outcome=saved.outcome, p_source=str(source.id) if source else None,
                                            p_fingerprint=saved.source_fingerprint, p_start=saved.citation_start,
                                            p_end=saved.citation_end) is True
                if not finished:
                    await visible_project(session, body.project_id)
                    raise unavailable()
                current = (await current_documents(session, body.project_id)).get(source.id) if source else None
                await visible_project(session, body.project_id)
                return render_question(saved, current)
        except TimeoutError:
            raise unavailable() from None
        finally:
            if not finished:
                try:
                    await session.rpc("release_project_question", p_id=receipt, p_lease=lease)
                except (httpx.HTTPError, ServiceError, ValueError):
                    # If release fails, the bounded lease can be reclaimed on the next retry.
                    pass
