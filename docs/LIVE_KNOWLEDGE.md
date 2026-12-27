# Live pilot retrieval

MasterMind retrieves evidence for a signed-in project member, cites exact spans, and sends genuine gaps to the verified owning team only when sharing is allowed.
This path is separate from the original demo and from the `extractive` offline smoke-test mode.
No new hosted services are required for the local tests.

## Configure the fictional workspace

1. Follow [the identity foundation instructions](./IDENTITY_FOUNDATION.md) to start task-owned Supabase, apply all migrations and run FastAPI and the web app.
2. Follow [the team workflow instructions](./TEAM_REQUESTS.md) to provision the fictional Fraud Scoring Service project, Alex and Priya as Fraud Engineering project members, Jordan as a Security Architecture approver, and an unrelated account with no access.
3. Set the verified Fraud-to-Security route's `topic` to `restricted_data`, `selected` to `true`, and `automatic_handoff` to `true` for the fictional pilot.
   Leave `automatic_handoff` off for teams that require manual review of shared wording.
   A verified topic on an unselected route never sends a request.
4. Sign in as Alex, open **Knowledge**, and add **Environment tiers & release path** as a governing policy and **Data classification baseline** as a reference.
   Use the synthetic passages in `backend/tests/pilot_azure_fixture.py` or the fixture files under `backend/fixtures/pilot/`.
   Do not upload the prepared Security reply as a document.

The creator can add more than one private project source.
All current project readers can open an uploaded source; adding a team as a routing destination does not let the team read any project source.
Uploads accept UTF-8 plain text and Markdown up to 8,000 characters or text-based PDFs up to 256 KiB, 12 pages and 8,000 extracted characters.
The PDF original is stored privately in the same transaction as the extracted text and is not returned by API reads.
Scanned, password-protected, malformed or oversized PDFs are rejected.
The pilot supports up to 64 permitted sources per question and up to five model passages.
Governing policy chunks are always supplied and must leave room for another passage when other sources are available.
An out-of-budget corpus fails closed rather than enabling a handoff based on partial policy context.

## Azure contract

Set `MASTERMIND_LIVE_RETRIEVAL_PROVIDER=azure` and the server-only fields in `.env.example`.
Use a JSON-object-capable chat deployment and an embeddings deployment supporting the configured dimensions (for example, a compatible Azure `text-embedding-3` deployment).
The query and worker must have identical endpoint origins, index name, embedding deployment, embedding version label and dimensions.
The configuration and chunk format determine an index profile; change the profile and build a fresh index when changing the embedding representation.

For an explicitly approved Azure sandbox, create an index using the schema in `backend/fixtures/pilot/azure-search-index.json` as a template.
Replace its example index name and vector dimensions as needed.
The implementation uses Azure AI Search REST API `2024-07-01` and Azure OpenAI REST API `2024-10-21`.
The Search request combines text and dense vectors with BM25 and vector ranking on the service.
`vectorFilterMode: preFilter` and the shared filter restrict both paths to the authorized organization, project, index profile and exact source revisions.
Search returns chunk keys only; the API never uses indexed text as model evidence or as a citation.

For an Azure public cloud sandbox with index-scoped roles, set `MASTERMIND_AZURE_AUTH=entra` in FastAPI and the separate worker.
In Azure Container Apps, give FastAPI a system-assigned managed identity, **Search Index Data Reader** scoped to the pilot index, and **Cognitive Services OpenAI User** scoped to the pilot OpenAI resource.
Keep the identity's token endpoint and header set by Container Apps; do not copy them or set API keys as a fallback.
Run the worker from a trusted operator shell with an existing Azure CLI sign-in, `AZURE_SUBSCRIPTION_ID` set to the intended subscription UUID, **Search Index Data Contributor** scoped to the pilot index, and **Cognitive Services OpenAI User** scoped to the pilot OpenAI resource.
The pilot maintenance worker Container App can set `MASTERMIND_INDEX_MANAGED_IDENTITY=1` and use a separate managed identity with those same index-scoped write permissions.
Never grant FastAPI the worker's index permissions.

For an approved key-based sandbox, `MASTERMIND_AZURE_AUTH=api-key` uses a Search query key for FastAPI, a separate write-capable Search key for the worker, and an OpenAI API key.
Those Search keys are not scoped to one index; prefer Entra where the service supports data-plane RBAC.
The worker also needs the Supabase service role in either mode.
Never configure the service role or Search write credential in the frontend or application API.
This is an operator command, not a request side effect:

```sh
python -m app.index_knowledge --limit 10
```

Run it from `backend/` under the pinned Python environment; `--limit` bounds the number of source versions processed in the batch.
Repeat the command to retry failed versions without re-uploading or re-approving.
Postgres is the durable queue of current revisions missing a successful receipt for the active profile.
Deterministic chunk keys make interrupted uploads idempotent and a version is marked ready only when all chunk writes are acknowledged and discoverable.
Changing project policy invalidates approval based on an older policy revision; reply with a revised version and approve it under the current policy.
Withdrawal and supersession remove eligibility synchronously in Postgres even if stale search rows remain.
For this pilot, clean retired external data by rebuilding an approved sandbox index as part of operator maintenance; automated index garbage collection is not implemented.

## Routing and replay

Only a configured topic slug on a genuine gap can route a question, never a receiving team or external ticket destination; any other topic the model returns routes nowhere.
The server resolves that topic to a unique, selected verified route and the database rechecks project, team, and source state before completing the handoff transaction.
Sensitive text checks are a backstop, not a guarantee that text is safe to share.
The optional composer checkbox explicitly allows the original question and approved project label to be sent to the verified team; unchecked gaps can still be reviewed and edited before sharing.
Unsupported topic, unclear subject, restricted input, inaccessible data, conflicting evidence, index failures and provider failures never create automatic handoffs.
Repeated equivalent pending questions from the same requester and route link to the existing request.
Jira delivery belongs to the independent durable request-outbox integration, not the Search or OpenAI client.

The API reloads the authorized canonical corpus after Search and immediately before providing evidence to chat.
Chat returns a bounded sufficiency decision and supporting quote spans, not free-form factual claims.
The answer is assembled only from exact, verified quotes of permitted source text.
History stores exact source locators, not cached answer text, and reloads every cited version under current permissions on replay.
If any locator is no longer current, the whole answer is withheld and contains no source title, text, or citation.
A reply remains available to original request participants under the inbox access rules even if approval is withdrawn.

## Verify

The opt-in backend suite uses real local Supabase Auth, PostgREST, and Postgres.
Use `RUN_SUPABASE_INTEGRATION=1 python -m pytest -q` from `backend/` with the task-owned loopback Supabase environment.
`PilotAzure` in the tests is a bounded synthetic HTTP transport with concept-vector and lexical ranking, not a live Azure service, a real model, or an exact-string response lookup.
The suite exercises separate Alex, Jordan, Priya, and outsider identities, project and team revocation, paraphrase reuse, version changes, withdrawal while the external index retains stale data, exact citation offsets, invalid provider output, sensitive input, and routing deduplication.

Live Azure compatibility, grounding quality at the PRD's evaluation threshold, live Jira delivery, deployment configuration and enterprise OAuth require separate authorized validation.
Do not treat the local tests as evidence for any of those checks.
