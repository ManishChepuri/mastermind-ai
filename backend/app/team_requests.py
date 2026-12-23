"""Expose team handoffs through scoped, transactional Supabase commands."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .live_knowledge import index_profile
from .supabase import ServiceError, SupabaseSession, unavailable, verified_session

router = APIRouter(prefix="/v1")


class Route(BaseModel):
    id: UUID
    sending_team: str
    receiving_team: str
    shared_context: str


class QuestionLink(BaseModel):
    question_id: UUID
    request_id: UUID


class RequestOptions(BaseModel):
    routes: list[Route]
    links: list[QuestionLink]


class RequestSummary(BaseModel):
    id: UUID
    question: str
    shared_context: str
    sending_team: str
    receiving_team: str
    created_at: datetime
    reviewed_at: datetime | None
    status: Literal["open", "in_review", "answered"]
    incoming: bool
    outgoing: bool
    jira_status: Literal["not_connected", "queued", "reconciling", "delivered", "failed", "needs_attention"]
    jira_mode: Literal["sandbox", "synthetic"] | None = None
    jira_key: str | None = None
    jira_url: str | None = None


class Approval(BaseModel):
    approved_at: datetime
    withdrawn_at: datetime | None
    sending_team_id: UUID
    sending_team: str
    receiving_team_id: UUID
    receiving_team: str
    scope: Literal["original_project"]


class ReplyVersion(BaseModel):
    version: int
    body: str
    created_at: datetime
    approval_status: Literal["unapproved", "approved", "superseded", "withdrawn"]
    approval: Approval | None
    index_status: Literal["pending", "failed", "ready", "unavailable"] | None = None


class TeamRequest(RequestSummary):
    can_approve: bool
    replies: list[ReplyVersion]


class RequestPage(BaseModel):
    requests: list[RequestSummary]
    next_before: UUID | None


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Handoff(Command):
    question_id: UUID
    route_id: UUID
    shared_question: Annotated[str, StringConstraints(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]


class Review(Command):
    action: Literal["review"]


ReplyText = Annotated[str, StringConstraints(min_length=1, max_length=6000, pattern=r"^[^\x00]+$")]
Version = Annotated[int, Field(strict=True, gt=0, le=2147483647)]


class Reply(Command):
    action: Literal["reply"]
    body: ReplyText


class Revise(Command):
    action: Literal["revise"]
    version: Version
    body: ReplyText


class ApprovalAction(Command):
    action: Literal["approve", "withdraw"]
    version: Version


Update = Annotated[Review | Reply | Revise | ApprovalAction, Field(discriminator="action")]
RequestTab = Literal["incoming", "waiting", "answered"]


def not_found():
    return ServiceError(404, "not_found", "Request not found.")


ERRORS = {
    "forbidden": (403, "Your team role does not allow this action."),
    "invalid": (422, "Enter valid text and try again."),
    "sensitive_text": (422, "Remove possible credentials or sensitive numbers before sharing."),
    "handoff_conflict": (409, "This question already has a handoff with different details."),
    "reply_conflict": (409, "The saved reply has changed. Review it before trying again."),
    "unchanged": (409, "Edit the reply before saving a new version."),
    "approval_missing": (409, "This reply version does not have an approval to withdraw."),
    "approval_withdrawn": (409, "A withdrawn version cannot be approved again."),
}


def command_result(result: dict) -> TeamRequest:
    state = result["state"]
    if state == "ok":
        return TeamRequest.model_validate(result["request"])
    if state == "not_found":
        raise not_found()
    if state in ERRORS:
        status, message = ERRORS[state]
        raise ServiceError(status, state, message)
    raise unavailable()


async def require_project(session: SupabaseSession, project_id: UUID):
    if not await session.rows("projects", id=f"eq.{project_id}", select="id"):
        raise ServiceError(404, "not_found", "Project not found.")


@router.get("/projects/{project_id}/request-options", response_model=RequestOptions)
async def options(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        await require_project(session, project_id)
        return await session.rpc("team_request_options", p_project=str(project_id))


@router.get("/projects/{project_id}/requests", response_model=RequestPage)
async def project_requests(project_id: UUID, request: Request, before: UUID | None = None):
    async with verified_session(request) as session:
        await require_project(session, project_id)
        return await session.rpc("list_team_requests", p_project=str(project_id), p_filter="all",
                                 p_before=str(before) if before else None)


@router.get("/requests", response_model=RequestPage)
async def inbox(request: Request, tab: RequestTab = "incoming", before: UUID | None = None):
    async with verified_session(request) as session:
        return await session.rpc("list_team_requests", p_project=None, p_filter=tab,
                                 p_before=str(before) if before else None)


async def with_index_status(session: SupabaseSession, detail: TeamRequest) -> TeamRequest:
    approved = [reply for reply in detail.replies if reply.approval_status == "approved"]
    if approved:
        statuses = await session.rpc("get_approved_index_status", p_request=str(detail.id), p_profile=index_profile())
        for reply in approved:
            reply.index_status = statuses.get(str(reply.version), "unavailable")
    return detail


@router.get("/requests/{request_id}", response_model=TeamRequest)
async def request_detail(request_id: UUID, request: Request):
    async with verified_session(request) as session:
        detail = await session.rpc("get_team_request", p_request=str(request_id))
        if detail is None:
            raise not_found()
        return await with_index_status(session, TeamRequest.model_validate(detail))


@router.post("/requests", response_model=TeamRequest)
async def send_handoff(body: Handoff, request: Request):
    async with verified_session(request) as session:
        return command_result(await session.rpc("create_team_request", p_question=str(body.question_id),
                                                p_route=str(body.route_id), p_shared_question=body.shared_question))


@router.post("/requests/{request_id}", response_model=TeamRequest)
async def update_request(request_id: UUID, body: Update, request: Request):
    async with verified_session(request) as session:
        detail = command_result(await session.rpc("update_team_request", p_request=str(request_id), p_action=body.action,
                                                  p_version=getattr(body, "version", None), p_body=getattr(body, "body", None)))
        return await with_index_status(session, detail)
