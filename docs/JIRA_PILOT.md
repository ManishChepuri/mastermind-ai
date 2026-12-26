# Jira sandbox and Platform intake

MasterMind saves the internal request before contacting Jira.
Only an explicitly mapped team and request kind get a Jira delivery job, so the inbox and replies work even if Jira is disabled, slow, or unreachable.
Platform intake records what was reviewed; it never provisions resources, grants access, or makes Platform replies reusable.
The legacy demo stays separate and still simulates Jira.

## Platform intake

Use a shared project and an existing verified route to Infrastructure Platform.
A trusted local fixture operator can opt that route into **Infrastructure request**:

```sql
insert into mastermind_private.infrastructure_routes (route_id)
values ('<existing-platform-route-uuid>');
```

The sender reviews the destination, permitted context, business purpose, environment, OS, CPU, memory, storage, network zone, and classification before submitting.
**Edit details** returns to the form with the reviewed values still in place.
A successful submission shows the request ID and opens the same detail used by **Project requests** and the receiving team's inbox.
CPU, memory, and storage must be whole numbers within 1–128 cores, 1–1024 GB, and 1–100,000 GB respectively.
A repeated submit with the same idempotency key and payload returns the original receipt; reusing the key for different details returns 409.

## Enable delivery only for an approved sandbox

Do not start the real worker until a Jira Cloud sandbox site, its specific destination projects and issue types, the issue audience, and a dedicated sandbox identity have been separately confirmed.
Use only fictional data and verify that the identity has no access to other Jira projects, that the issue type can be created with the minimal fields below, and that notifications or automation cannot affect production or unrelated users.
No automatic project discovery, credential provisioning, or permission changes are part of this setup.

The trusted database operator can add a destination per organization/team and kind in `mastermind_private.jira_destinations`.
Use a different record for `question` and `infrastructure`, even when both use the same issue type.
The `team_id` is the **receiving** MasterMind team's UUID, not a Jira ID.
`origin` must match the exact approved Jira site in the worker configuration.
These private tables are not exposed in PostgREST.

```sql
insert into mastermind_private.jira_destinations
  (organization_id, team_id, kind, mode, origin, project_key, issue_type_id)
values
  ('<organization-uuid>', '<receiving-team-uuid>', 'question', 'sandbox',
   'https://approved-sandbox.atlassian.net', '<APPROVED_PROJECT_KEY>', '<APPROVED_ISSUE_TYPE_ID>');
```

Configure the standalone Python worker with `SUPABASE_URL`, an existing server-only service-role JWT as `MASTERMIND_JIRA_WORKER_KEY`, the exact approved `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, and `MASTERMIND_JIRA_WORKSPACE_ORIGIN` (the HTTPS origin of the authenticated MasterMind app).
The worker uses Jira Cloud REST API v3 with Basic authentication for a project-restricted sandbox account using an API token compatible with tenant-host authentication.
Keep both credentials out of Next.js, user-facing FastAPI, demo mode, and logs.
Pin `JIRA_PROJECT_KEY` to the exact approved project for the public pilot; its maintenance worker only claims jobs for that project and enrolled organization.
Follow the [public pilot maintenance runbook](PUBLIC_PILOT.md) before enabling visitor-triggered Jira dispatch.
The worker key is privileged: inject it only into the separate worker process and point it at the isolated pilot database, not a production database.
Set `MASTERMIND_JIRA_MODE=sandbox` to opt in; without it the worker refuses to run.

From `backend/`, run `python -m app.jira_worker` to process due jobs continuously or `python -m app.jira_worker --once` to process at most one due job per invocation.
The frontend does not run the worker, and visits to the app never make Jira calls.
Deactivating a route or mapping prevents the worker from dispatching it; do not edit a destination in place to move already queued jobs or reconcile against another project.
Existing requests without a mapping at creation are not backfilled automatically.
Stop the worker to pause external calls while leaving the internal workflow and durable queue intact.

The worker verifies the mapped Jira project and issue type using a provider read before it creates an issue.
A creation sends the mapped project and issue type, a generic summary, a receipt UUID in a stable Jira label, and a sign-in-required MasterMind link.
It sends no question, reply, Platform payload, source text, project name, or user identity to Jira.
The receipt UUID is not an access token; the app checks the viewer's current permissions every time.
The connection panel reports the most recent eligible result for that mapping in the current project, not a global tenant health check.
A configured mapping with no confirmation is shown as unverified.

## Recover a delivery

- **Queued:** The internal receipt is usable immediately.
  Definitive rate limits or pre-creation availability failures retry with bounded backoff; a permanent rejection needs an operator check.
- **Checking for an existing issue:** Jira may have already committed the issue, or the worker may have stopped after marking the attempt.
  The worker searches only the saved project and exact receipt label, verifies the issue's project, issue type, and label, and links exactly one match.
  An empty index result is not proof that the issue was never created.
- **Needs attention:** Inspect the saved destination and correlation label in the approved sandbox.
  A retry only looks up the existing issue or refreshes its status; it never creates a new issue after an ambiguous create, even if the search returns nothing.
- **Delivery failed:** When a write is known not to have happened, the original sender or receiving team can retry against the eligible saved destination after resolving the failure.
  They never need to resubmit the internal request.
- **Delivered:** The issue ID, key, link and current Jira category are stored independently from the internal review status.
  The worker refreshes the issue by its saved ID every 15 minutes.
  An externally closed issue without an internal reply is flagged; Jira cannot mark a request answered, change its approval, or insert an external comment into knowledge.

The pilot uses read-only polling after creation, not webhooks, external comments, bidirectional workflow transitions, or Jira project discovery.

## API and evidence

Use a verified Supabase bearer token with all `/v1` calls below.

- `GET /projects/{id}/infrastructure-options` returns eligible Platform routes.
- `POST /infrastructure` accepts `project_id`, `route_id`, `purpose`, `environment`, `os`, `cpu`, `memory`, `storage`, `network`, and `classification`, plus a UUID `Idempotency-Key` header.
- `POST /requests/{id}/retry-jira` requeues a failed delivery or an issue lookup without altering the internal request.
- `GET /projects/{id}/request-activity` returns up to 25 stored workflow transitions plus Jira indicators scoped to routes the caller is authorized to see.
  It contains no unrelated project activity, actor identity, raw provider errors, or private question or reply bodies.
- Existing inbox and request projections include the separate Jira status and mode; only a sandbox delivery exposes an external Jira link.

`backend/tests/test_jira.py` verifies the provider contract with an in-process HTTP transport that cannot make network calls to Jira.
`backend/tests/test_live_jira_pilot.py` adds real local Auth, PostgREST, migrated Postgres, and a synthetic Jira provider.
Follow `docs/IDENTITY_FOUNDATION.md` for isolated local configuration, then set `RUN_JIRA_PILOT_INTEGRATION=1` and point `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, and any necessary `PGPASSWORD` at that same task-owned local database.
The test requires `psql` and refuses non-loopback hosts; `MASTERMIND_TEST_PSQL` can specify a local executable wrapper.
Run `python -m pytest -q` from `backend/`.
A simulated delivery is never counted as a verified live Jira sandbox call.
No live Jira calls, writes, credentials, or sandbox resources are needed by these tests.
