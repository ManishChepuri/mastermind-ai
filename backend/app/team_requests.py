"""Expose team handoffs through scoped, transactional Supabase commands."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Request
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


Purpose = Annotated[str, StringConstraints(min_length=1, max_length=2000, pattern=r"^[^\x00]+$")]
JiraMode = Literal["sandbox", "synthetic"]
RequestKind = Literal["question", "infrastructure"]


class InfrastructureFields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    purpose: Purpose
    environment: Literal["development", "test", "staging", "production"]
    os: Literal["Ubuntu Linux", "Windows Server"]
    cpu: Annotated[int, Field(strict=True, ge=1, le=128)]
    memory: Annotated[int, Field(strict=True, ge=1, le=1024)]
    storage: Annotated[int, Field(strict=True, ge=1, le=100000)]
    network: Literal["Development isolated", "Production private", "Restricted - needs review"]
    classification: Literal["public", "internal", "confidential", "restricted"]


class InfrastructureIntake(InfrastructureFields):
    project_id: UUID
    route_id: UUID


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
    kind: RequestKind
    jira_status: Literal["not_connected", "queued", "reconciling", "delivered", "failed", "needs_attention"]
    jira_mode: JiraMode | None
    jira_key: str | None
    jira_url: str | None
    jira_issue_status: Literal["open", "in_progress", "done", "unknown"] | None
    jira_checked_at: datetime | None
    jira_problem: Literal["destination_changed", "mapping_unverified", "provider_rejected", "rate_limited",
                          "provider_unavailable", "create_uncertain", "issue_not_found", "multiple_matches"] | None
    can_retry_jira: bool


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
    infrastructure: InfrastructureFields | None
    can_approve: bool
    replies: list[ReplyVersion]


class RequestPage(BaseModel):
    requests: list[RequestSummary]
    next_before: UUID | None


class RequestActivity(BaseModel):
    id: str
    request_id: UUID
    kind: Literal["infrastructure_submitted", "question_handed_off", "review_started", "reply_sent", "reply_revised",
                  "reply_approved", "approval_withdrawn", "jira_queued", "jira_delivered", "jira_status_updated",
                  "jira_failed", "jira_reconciling", "jira_needs_attention", "jira_retry_requested"]
    occurred_at: datetime
    jira_mode: JiraMode | None


class JiraConnection(BaseModel):
    id: UUID
    kind: RequestKind
    mode: JiraMode
    team: str
    status: Literal["unverified", "verified", "degraded"]
    checked_at: datetime | None


class ProjectActivity(BaseModel):
    activity: list[RequestActivity]
    connections: list[JiraConnection]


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
    "idempotency_conflict": (409, "This key was already used for a different infrastructure request."),
    "jira_not_mapped": (409, "This request has no Jira destination."),
    "jira_destination_changed": (409, "The saved Jira destination is no longer eligible. No issue was created by this retry."),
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


@router.get("/projects/{project_id}/infrastructure-options", response_model=list[Route])
async def infrastructure_options(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        await require_project(session, project_id)
        return await session.rpc("infrastructure_options", p_project=str(project_id))


@router.post("/infrastructure", response_model=TeamRequest, status_code=201)
async def submit_infrastructure(body: InfrastructureIntake, request: Request,
                                idempotency_key: Annotated[UUID | None, Header()] = None):
    async with verified_session(request) as session:
        await require_project(session, body.project_id)
        if idempotency_key is None:
            raise ServiceError(422, "missing_idempotency_key", "Provide an Idempotency-Key for the infrastructure request.")
        fields = body.model_dump(mode="json")
        fields["project"] = fields.pop("project_id")
        fields["route"] = fields.pop("route_id")
        return command_result(await session.rpc("submit_infrastructure", p_key=str(idempotency_key),
                                                **{f"p_{key}": value for key, value in fields.items()}))


@router.get("/projects/{project_id}/request-activity", response_model=ProjectActivity)
async def request_activity(project_id: UUID, request: Request):
    async with verified_session(request) as session:
        await require_project(session, project_id)
        return await session.rpc("project_request_activity", p_project=str(project_id))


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
    profile = index_profile()
    if approved and profile:
        statuses = await session.rpc("get_approved_index_status", p_request=str(detail.id), p_profile=profile)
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


@router.post("/requests/{request_id}/retry-jira", response_model=TeamRequest)
async def retry_jira(request_id: UUID, request: Request):
    async with verified_session(request) as session:
        return command_result(await session.rpc("retry_jira_delivery", p_request=str(request_id)))


@router.post("/requests/{request_id}", response_model=TeamRequest)
async def update_request(request_id: UUID, body: Update, request: Request):
    async with verified_session(request) as session:
        if body.action in ("approve", "withdraw"):
            existing = await session.rpc("get_team_request", p_request=str(request_id))
            if existing is None:
                raise not_found()
            if existing["kind"] == "infrastructure":
                raise ServiceError(403, "forbidden", "Infrastructure replies cannot be approved for reuse.")
        detail = command_result(await session.rpc("update_team_request", p_request=str(request_id), p_action=body.action,
                                                  p_version=getattr(body, "version", None), p_body=getattr(body, "body", None)))
        return await with_index_status(session, detail)
