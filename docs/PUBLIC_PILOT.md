# Connected visitor pilot

The connected pilot can let visitors try Alex, Jordan or Priya without distributing shared credentials.
It is a dedicated, shared fictional workspace: questions, uploads and replies can be visible to other visitors in the same role and are erased at the nightly reset.
Leave visitor entry disabled unless the dedicated Supabase, Azure and Jira sandbox boundaries below are in place.
The separate demo-mode visitor deployment does not use this authentication or these providers, and live builds do not serve `/demo`.

## Availability

The hosted pilot is paused between owner-approved review windows to avoid Azure cost.
Outside a window both pilot Azure apps, including the FastAPI API, are stopped with zero replicas, so the pilot cannot be used, and the always-on instant demo at <https://mastermind-demo-pi.vercel.app/> is the fallback.
Do not publish the pilot URL as if it were always available; share it only for an approved window.
While a window is open, the daily limits and the nightly reset below apply as usual.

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

## Scheduled maintenance

Use the same pinned API image in separate Azure Container Apps **Consumption** jobs with no ingress, one replica per execution, no log ingestion and a separate job identity.
The public FastAPI instance must not receive the jobs' credentials or Search write grant.
Assign **Search Index Data Contributor** at the exact pilot index and **Cognitive Services OpenAI User** at the pilot OpenAI resource to each job identity that uses them.
Use `MASTERMIND_AZURE_AUTH=entra`, `MASTERMIND_INDEX_MANAGED_IDENTITY=1`, the same Azure/index settings as FastAPI, and `MASTERMIND_PILOT_ORGANIZATION_ID` equal to the enrolled UUID.
Configure `MASTERMIND_INDEX_SUPABASE_SERVICE_ROLE_KEY` as a worker-only secret reference for the dedicated Supabase project.
When Jira is enabled, use only the verified sandbox settings, the explicit `JIRA_PROJECT_KEY` binding and server-only secret references for `JIRA_EMAIL` and `JIRA_API_TOKEN`.
Prefer the minimum sandbox rights; if the owner explicitly approves their broader sandbox identity, the worker still pins the one allowed Jira project and never discovers new destinations.
Verify sandbox notification recipients and automation before enabling Jira.

| Schedule (UTC) | Job command | Behavior |
| --- | --- | --- |
| `*/5 * * * *` | `python -m app.pilot_maintenance --tick` | Bound to the enrolled workspace; check up to two index jobs and one Jira delivery per execution, with an hour between failed index attempts of the same revision. |
| `0 5 * * *` | `python -m app.pilot_maintenance` | Acquire a bounded reset lease, drain work, reset SQL and Search, label matching sandbox issues and confirm the indexed seed. |

Set each job's replica timeout to 240 seconds, parallelism and completion count to 1, and the nightly reset job retry limit to at most 2.
Do not run a second continuous indexer or Jira worker alongside the scheduled jobs.
The short tick workload and scale-to-zero help stay within Consumption grants but do not guarantee free usage.
The [Azure Jobs deployment template](../pilot/azure-jobs.json) creates these two jobs in the existing Consumption environment.
Supply an operator-only ARM parameter file with the verified public image digest, exact sandbox endpoints and secret parameters; do not commit the file or pass secret values as CLI arguments.
Keep `activateSchedules=false` for the first deployment, grant each identity its scoped roles, and start manual executions in the private pilot to verify the scopes and caps.
Then set `activateSchedules=true` and reapply the same template before allowing visitors.
Use Azure execution status and the database reset phase to diagnose failures without turning on log ingestion.

The reset leaves Auth accounts, exact project memberships, routes, mappings and the canonical seed intact.
It serializes maintenance, waits for existing provider leases, clears questions, requests, replies, approvals, uploads and current index receipts, then removes only Search rows in the enrolled organization and reindexes the seed.
It keeps that day's counters so a reset never refills the daily budget.
Jira uses `mastermind-pilot-reset` on verified issues, with notifications suppressed on the edit request.
It never deletes Jira issues or touches unrelated projects.
Labeling is best effort and never holds the reset open.
If Jira rejects, cannot find or does not answer a label check, for example after an issue is deleted, a token is revoked or the receipt label is removed, its private correlation record survives the reset and the next nightly reset retries it; the job records that pending count, not a false success.
A failed data reset keeps writes paused and can resume from its durable phase; run only the same scoped job again rather than starting a fresh reset or manually clearing leases.

## Verification

Use the existing isolated Supabase setup, an unseeded test stack, `RUN_SUPABASE_INTEGRATION=1`, and `RUN_PUBLIC_PILOT_INTEGRATION=1` with the same task-owned `psql` bridge as the Jira integration tests.
Run the frontend suite, native build and a browser flow with independent profiles.
Check role scopes, no plaintext persona credentials or tokens in the web response, protected proxy paths and logout, ordinary sign-in, quota exhaustion through FastAPI and direct PostgREST, and reset with a simulated lost Jira response.
The tests do not configure a cloud schedule or write to real Jira.
Only a hosted rehearsal proves managed identity, actual job timing, public-origin access and Jira dispatch under the deployed settings.
