# Connected visitor pilot

The connected pilot can let visitors try Alex, Jordan or Priya without distributing shared credentials.
It is a dedicated, shared fictional workspace: questions, uploads and replies can be visible to other visitors in the same role and are erased at the nightly reset.
Leave visitor entry disabled unless the dedicated Supabase, Azure and Jira sandbox boundaries below are in place.
The separate demo-mode visitor deployment does not use this authentication or these providers, and live builds do not serve `/demo`.

## Availability

The hosted pilot at <https://mastermind-connected-pilot.vercel.app/> is always available, with a short wake-up after a quiet period.
Both pilot Azure apps scale to zero replicas when no one is using them and start again on demand, so an idle pilot uses no Container Apps compute.
The sign-in page checks the API as soon as it opens; if the API is asleep, it shows **Waking up the live pilot** with the expected wait (about 10 seconds) instead of an error, and opens the workspace once the API answers.
Hosted measurements from zero replicas were about 7 seconds for the API health check and about 10 seconds from opening the page in a fresh browser to a ready workspace; the page keeps waiting for up to two minutes before offering **Try again**.
Background refreshes stop in hidden or unattended tabs, so an open tab does not keep the API awake.
The daily limits and the nightly reset below always apply.

The API wakes the [maintenance worker](#maintenance-worker) when it queues work and whenever it starts, and a daily Vercel cron wakes the worker for the nightly reset.
That daily request also keeps the Free Supabase project active, since Supabase pauses Free projects after a week without activity.

Container Apps bills each running replica per second, with a monthly free grant of 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests per subscription, and nothing at zero replicas ([billing](https://learn.microsoft.com/en-us/azure/container-apps/billing)).
Each pilot app uses 0.25 vCPU and 0.5 GiB, so the grant covers about 200 replica-hours a month across both apps.
A visit keeps the API running for the visit plus the platform's idle cooldown, observed at about 5 to 6 minutes after the last request, and the worker for each wake-up plus the same cooldown.
For example, 100 visits of 15 minutes a month use about 35 API and 20 worker replica-hours, well inside the grant.
Azure OpenAI tokens are billed per use and capped by the daily question limits; Azure AI Search stays on the Free tier.

## Entry and limits

Apply the public-pilot migrations to the dedicated Supabase project, then enroll the fictional organization and its immutable seed document using trusted SQL.
The seed document must belong to the enrolled organization.
Use the confirmed fictional Auth UUIDs, not email addresses, in the enrollment:

```sql
begin;
insert into mastermind_private.public_pilot (organization_id, seed_document_id)
values ('<fictional-organization-uuid>', '<baseline-document-uuid>');
insert into mastermind_private.pilot_personas (organization_id, persona, user_id) values
  ('<fictional-organization-uuid>', 'alex', '<alex-auth-uuid>'),
  ('<fictional-organization-uuid>', 'jordan', '<jordan-auth-uuid>'),
  ('<fictional-organization-uuid>', 'priya', '<priya-auth-uuid>');
commit;
```

The other fixture accounts still use ordinary sign-in.
Do not enroll a reviewer or a real employee as a shared persona.
Do not enroll another organization or a document that must be preserved outside this pilot.

In the native Next deployment only, set `NEXT_PUBLIC_MASTERMIND_PUBLIC_PILOT=true` and the following **server-only** variables:

| Variable | Value |
| --- | --- |
| `MASTERMIND_PILOT_WEB_ORIGIN` | Canonical HTTPS web origin, identical to the app origin allowed by FastAPI. |
| `MASTERMIND_PILOT_COOKIE_KEY` | Base64url encoding of 32 random bytes, stored as a sensitive runtime environment value. |
| `MASTERMIND_PILOT_ACCOUNTS` | A sensitive JSON object with keys `alex`, `jordan`, `priya`, each containing the exact fictional Auth `id`, `email` and `password`. |

The server uses the Supabase publishable key and the confirmed persona's own access token, never a service-role key.
No shared password, raw provider token or refresh token is returned to browser code.
The visitor receives a short-lived encrypted, HttpOnly, SameSite cookie and only the display persona in JSON.
The same-origin route can call only the required FastAPI workspace operations; it is not a general Supabase or Azure proxy.
Origin checks apply to all cookie-authenticated writes and all session mutations.
Regular sign-in continues to use the existing individual Supabase Auth flow.

Limits are enforced atomically in Postgres using a single UTC day.
A visitor bucket follows the encrypted browser cookie through role switches and is bound to verified Supabase session IDs; an ordinary sign-in uses the account UUID instead.
A user can clear an anonymous browser cookie or open another browser, so the global limits are the hard cost boundary, not the per-browser limits.
Direct authenticated Data API uploads use the same quota, and existing completed question receipts replay without spending a new question slot.

| Action | Per visitor/day | Whole pilot/day |
| --- | ---: | ---: |
| New question processing attempts | 6 | 30 |
| New uploads and newly approved indexable replies combined | 2 | 8 |
| Outbound Jira issue creation attempts | 1 | 4 |

A failed paid attempt still uses its allowance.
Jira reserves a slot before the worker ever sends `POST /issue`; a lost response triggers lookup, not another create.
An Azure budget alert is an additional guard, not a cutoff.
For the hosted pilot verify the resource-group budget and alert recipients before enabling public entry.

## Maintenance worker

Run maintenance in one separate Azure Container App, `mastermind-pilot-worker`, using the same pinned API image with HTTPS ingress, no log ingestion and its own identity.
It is a scale-to-zero app rather than scheduled Container Apps jobs because Express environments support neither jobs nor custom (cron) scale rules.
The public FastAPI instance must not receive the worker's credentials or Search write grant.
Assign **Search Index Data Contributor** at the exact pilot index and **Cognitive Services OpenAI User** at the pilot OpenAI resource to the worker identity.
Use `MASTERMIND_AZURE_AUTH=entra`, `MASTERMIND_INDEX_MANAGED_IDENTITY=1`, the same Azure/index settings as FastAPI, and `MASTERMIND_PILOT_ORGANIZATION_ID` equal to the enrolled UUID.
Configure `MASTERMIND_INDEX_SUPABASE_SERVICE_ROLE_KEY` as a worker-only Container App secret for the dedicated Supabase project.
When Jira is enabled, use only the verified sandbox settings, the explicit `JIRA_PROJECT_KEY` binding and Container App secrets for `JIRA_EMAIL` and `JIRA_API_TOKEN`.
Prefer the minimum sandbox rights; if the owner explicitly approves their broader sandbox identity, the worker still pins the one allowed Jira project and never discovers new destinations.
Verify sandbox notification recipients and automation before enabling Jira.

The worker serves `app.pilot_worker:app` with an HTTP scale rule, minimum 0 and maximum 1 replica, 0.25 vCPU and 0.5 GiB.
Besides an unauthenticated `GET /healthz`, its only operation, `POST /v1/wake`, requires `Authorization: Bearer <MASTERMIND_WORKER_WAKE_TOKEN>`, a random secret of at least 32 characters; any other caller gets 401 without touching the database.
A wake-up first resumes an interrupted reset, or runs the nightly reset when asked between 05:00 and 06:00 UTC.
It then ticks until a pass finds no work, at most six passes: each tick is bound to the enrolled workspace and checks up to two index jobs and one Jira delivery, with an hour between failed index attempts of the same revision.
The worker answers when that drain finishes, within 225 seconds, so the open request keeps its replica running until the work is done; it then scales back to zero.
The answer includes `next_in`, the seconds until the next Jira retry, Jira status check or index retry falls due, or null when none waits.
Concurrent wake-ups share one drain, and a wake-up that arrives during a drain gets one more.
A failed drain returns 503 without details; FastAPI retries it after 15, 30 and 60 seconds, and after that the next wake-up retries it.

These callers wake it, each holding only the wake-up token:

| Caller | When | Purpose |
| --- | --- | --- |
| FastAPI | After every successful write except a question, such as an upload, approval, withdrawal or Platform intake | Index the new source or approved reply and deliver the Jira issue within about a minute. |
| FastAPI | Each time it starts | Resume an interrupted reset and retry leftover index or Jira work, for example a Jira lookup after a lost response. |
| FastAPI | When `next_in` from its last wake-up is at most 20 minutes, waiting at least 15 seconds | Finish a Jira retry and refresh issue status during a visit; the follow-ups stop once the API sleeps. |
| Vercel cron `0 5 * * *` on `/api/pilot-maintenance` | Once a day, at a time Vercel picks between 05:00 and 06:00 UTC | Run the nightly reset and keep the Supabase project active. |

Set `MASTERMIND_WORKER_URL` (the worker's HTTPS origin) and `MASTERMIND_WORKER_WAKE_TOKEN` as a Container App secret on FastAPI.
Set the same two values and a random `CRON_SECRET` of at least 32 characters as sensitive server-only variables on the Vercel pilot project; Vercel sends `CRON_SECRET` as the cron request's bearer token and the route rejects anything else.
Without these settings FastAPI never calls a worker and the cron route returns 404, as in local development and the separate demo.
Do not run a second continuous indexer or Jira worker alongside it.
`python -m app.pilot_maintenance --tick` and `python -m app.pilot_maintenance` still run a single tick or reset by hand.

The [worker deployment template](../pilot/azure-worker.json) creates the app in the existing Consumption environment.
Supply an operator-only ARM parameter file with the verified public image digest, exact sandbox endpoints and secret parameters; do not commit the file or pass secret values as CLI arguments.
Grant its identity the scoped roles and send one authorized wake-up in the private pilot to verify the scopes and caps before allowing visitors.
Use the replica and revision status, the wake-up response and the database reset phase to diagnose failures without turning on log ingestion.

The reset leaves Auth accounts, exact project memberships, routes, mappings and the canonical seed intact.
It serializes maintenance, waits for existing provider leases, clears questions, requests, replies, approvals, uploads and current index receipts, then removes only Search rows in the enrolled organization and reindexes the seed.
It keeps that day's counters so a reset never refills the daily budget.
Jira uses `mastermind-pilot-reset` on verified issues, with notifications suppressed on the edit request.
It never deletes Jira issues or touches unrelated projects.
Labeling is best effort and never holds the reset open.
If Jira rejects, cannot find or does not answer a label check, for example after an issue is deleted, a token is revoked or the receipt label is removed, its private correlation record survives the reset and the next nightly reset retries it; the reset records that pending count, not a false success.
A failed data reset keeps writes paused and resumes from its durable phase on the next wake-up at any time of day; to retry by hand, run only the same scoped reset rather than starting a fresh one or manually clearing leases.

## Verification

Use the existing isolated Supabase setup, an unseeded test stack, `RUN_SUPABASE_INTEGRATION=1`, and `RUN_PUBLIC_PILOT_INTEGRATION=1` with the same task-owned `psql` bridge as the Jira integration tests.
Run the frontend suite, native build and a browser flow with independent profiles.
Check role scopes, no plaintext persona credentials or tokens in the web response, protected proxy paths and logout, ordinary sign-in, quota exhaustion through FastAPI and direct PostgREST, and reset with a simulated lost Jira response.
The tests do not configure a cloud schedule or write to real Jira.
Only a hosted rehearsal proves managed identity, actual wake-up and scale-to-zero timing, public-origin access and Jira dispatch under the deployed settings.
