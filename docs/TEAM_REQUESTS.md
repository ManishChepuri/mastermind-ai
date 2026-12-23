# Live team requests

Requests, replies, and version-specific approvals are stored in Supabase and served by FastAPI.
See `docs/LIVE_KNOWLEDGE.md` for approved-answer retrieval and indexing.
For the separate Jira delivery worker, Platform intake, and project activity, see `docs/JIRA_PILOT.md`.
The default demo is unchanged.

## Configure a fictional local workspace

Follow the loopback Supabase and FastAPI setup in `docs/IDENTITY_FOUNDATION.md` and apply all migrations in order.
Provision confirmed test accounts, an organization and its active members, and a shared project with the required project membership.
A trusted operator then inserts `teams`, `team_members`, and `project_request_routes` records with the local service role.
Each route identifies a project, a sending team, a different verified receiving team in the same organization, and the `shared_context` label permitted to leave the project.
Use `team_members.can_approve` for the people who may approve or withdraw guidance on their team's behalf.
Deactivate a route to stop new handoffs without changing the audience of existing requests.
There is no administrator UI.
The Azure mode lets an operator configure a verified topic, selected scope, and consent-based automatic routing on each route.

For the reference fixture, make Alex and Priya members of Fraud Engineering with access to Fraud Scoring Service.
Make Jordan a Security Architecture approver without project access.
Give the unrelated test account no access to either team.
Use only fictional content.
The fixture in `backend/tests/test_live_team_requests.py` provides a runnable provisioning example and deletes its own data.

## Walk through the live UI

Sign in as Alex in the opt-in live workspace and select **Fraud Scoring Service**.
Ask about restricted VM access without seeding a matching document.
In **Question history**, select **Send to a team**, review the receiving team and context, and edit the text to share before sending.
The request appears in the project's **Project requests** and in **Team inbox → Waiting for answers**.

Sign in as Jordan in a separate browser profile and open **Team inbox → Incoming**.
Open the request, mark it in review, and send a reply.
Alex can jump to the latest reply from the original history entry, or find it in **Answered**, without waiting for approval.
Open the request again as Jordan to approve that version explicitly.
Save a revision to confirm that the new version starts unapproved, then approve and withdraw it.
The UI refreshes on window focus, periodically, or on demand with **Refresh requests**.
In Azure mode, current approval is queued for indexing and its status appears next to the approved version.

## Access and delivery

- A shared-project reader with an active sending team membership can explicitly send an editable question from their own completed gap receipt to a configured destination.
  Private drafts cannot create handoffs.
  This action shares the reviewed text and the configured context label, not private question history, project metadata, full project access, or source passages.
  The server normalizes whitespace and rejects common credential and sensitive-number patterns as a backstop, not a guarantee that arbitrary text is safe to share.
- A receiving-team member sees the request even without project access.
  Sending-team members must still have shared project access to read it.
  Active organization membership is required on both sides and administrative status alone does not grant access.
- A review stores the actor and time independently from the first reply.
  A reply is delivered as soon as it commits, regardless of approval.
  A request row lock allows only one final initial reply; a competing reply gets a conflict and can reload the saved response.
- Revisions append a new immutable version, and approval must name the latest observed version.
  An approval records the authorized approver, timestamp, and the two teams scoped to the original project.
  Superseded approval is historical, and withdrawal ends the recorded approval without removing the reply from the original request.
  A withdrawn version cannot be reapproved; send a revised version if new guidance is needed.
  Only the currently approved version is eligible for retrieval, and only in its original project and recorded audience.
- The same gap receipt and handoff payload can be replayed safely.
  Equivalent pending handoffs for the same requester and route link to one request; different senders do not get silently merged.
  Amendments, approved versions, and review actions do not write to Jira.

## API

All paths below are under `/v1` and require a verified Supabase bearer token.
Responses are not cached.

- `GET /projects/{project_id}/request-options` returns eligible routes and request links for the caller's recent question history.
- `POST /requests` takes `question_id`, `route_id`, and `shared_question` and returns the saved request.
- `GET /requests?tab=incoming|waiting|answered` returns the corresponding inbox page.
- `GET /projects/{project_id}/requests` returns all statuses for a visible shared project, scoped to requests the caller may read.
  Both lists return up to 50 requests and a `next_before` cursor when more records exist; pass it back as `before`.
- `GET /requests/{request_id}` returns the permitted handoff, timestamps, and reply history.
  An absent or invisible request returns 404.
- `POST /requests/{request_id}` takes a single action: `review`, `reply` with `body`, `revise` with `version` and `body`, or `approve` / `withdraw` with `version`.
  The receiving team alone may review, reply or revise; only its approvers may approve or withdraw.
  A nonempty reply is limited to 6,000 characters.
  A visible but forbidden action returns 403 and a stale version returns 409.

The API forwards only the caller's token to PostgREST.
Raw workflow tables are not readable or writable by authenticated clients.
Scoped database functions apply the same rules to direct RPC requests and enforce the reply/approval transactions.
The service role is for local fixture provisioning and administrative audit only; do not configure it in the runtime or browser.

## Verify

Run the opt-in backend suite against the isolated loopback Supabase instance as described in `docs/IDENTITY_FOUNDATION.md`.
The team workflow test exercises real account sign-in, private drafts, unauthorized reads and actions, direct RPC scope, pending deduplication, simultaneous final replies, response versions, approval audience, withdrawal, and access revocation.
