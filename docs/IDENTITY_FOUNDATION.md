# Live identity and project read foundation

The existing demo is still the default.
Live mode uses the same React project picker with real Supabase sessions and the FastAPI project API.
Project creation and sharing still require trusted setup.
For the authenticated inbox and versioned replies, see `docs/TEAM_REQUESTS.md`.
For Jira and Platform intake, see `docs/JIRA_PILOT.md`.
Demo personas and cookies cannot grant live access.
Supabase Auth validates each access token through its `/auth/v1/user` endpoint; the API then forwards the same token to PostgREST so its RLS policies enforce current membership.
The API never accepts a user ID or role as an authorization input and does not use the service-role key.
A current Auth session and an active organization membership are both required for project reads.
A creator can read their private draft; explicit project members can read a shared project only while their organization membership remains active.
Only trusted administrators can provision or change memberships and visibility at this stage.

## API contract

- `GET /v1/health` returns `{"status":"ok"}` and does not check dependencies.
- `GET /v1/me/projects` requires `Authorization: Bearer <supabase-access-token>` and returns `{"projects":[{"id":"<uuid>","organization_id":"<uuid>","name":"...","external_reference":null,"visibility":"shared","can_ingest":false}]}`.
  An authenticated user with no access gets an empty list.
  `can_ingest` is computed from the verified identity and is a UI hint only; the write is authorized again in the API and database.
- `GET /v1/projects/{id}` returns the same project object or 404 for a missing or inaccessible project.
- Missing or invalid identity returns 401; unavailable Auth or database returns 503 rather than simulated data.
  These errors and 404 use `{"error":{"code":"...","message":"...","retry":false,"correlation_id":"<uuid>"}}`.
  Invalid input returns a sanitized 422 with the same envelope, without echoing source or question text.
- `POST /v1/documents/ingest` accepts `{"project_id":"<uuid>","title":"...","content":"..."}`.
  The active project creator can ingest one immutable plain-text source, up to 8,000 characters, and receives 201 with its `id`, `project_id`, and `title`.
  An inaccessible project returns 404, a visible non-creator is denied with 403, and a second document returns 409.
- `GET /v1/documents/{id}` returns `id`, `project_id`, `title`, and the canonical `content` only to current project readers.
  Other callers with a valid sign-in receive 404.
- `POST /v1/ask` accepts `{"project_id":"<uuid>","question":"..."}` and requires a UUID `Idempotency-Key` header.
  Questions are trimmed and limited to 2,000 characters.
  A completed request returns `id`, `question`, `created_at`, `outcome`, `message`, and `citations`.
  An answer is the exact selected passage, with a citation containing `source_id`, `title`, `excerpt`, `start`, and `end`.
  `start` and `end` are zero-based Unicode code-point offsets into canonical `content`, end exclusive.
  An authorized request without supporting evidence returns a `gap` with no citations; an inaccessible project returns 404 before retrieval.
  Retry the same question with the same key to get the original receipt without rerunning retrieval.
  A concurrent retry returns retryable 409 while the first request is processing; reusing a key with changed question text returns non-retryable 409.
- `GET /v1/projects/{id}/questions` returns the caller's latest 50 completed entries, newest first.
  It does not return other project members' questions.
  A removed or changed source becomes `source_unavailable`, with no title, passage, or citation in the visible entry or replay.
  If the caller loses project access, the entire history and replay endpoint return 404.
- The API does not cache protected responses.
  For a cross-origin frontend, set `MASTERMIND_WEB_ORIGIN` to its exact origin; no wildcard is accepted.
  Leave it unset for a same-origin reverse proxy.

## Retrieval modes

Set `MASTERMIND_LIVE_RETRIEVAL_PROVIDER=extractive` for a local, deterministic keyword-based passage selector with no cloud calls.
The default `disabled` will not invoke any provider.
These modes are separate from `MASTERMIND_RETRIEVAL_PROVIDER`, which still controls the original demo provider.
Project membership and document access are evaluated by Supabase under the current user's token before retrieval.
The service rechecks document access after passage selection and only renders an exact slice of the stored document.
Authenticated clients cannot update or delete document records; revisions and a durable ingestion/indexing pipeline are later work.

Question history stores an owner's question, outcome and source locator, never an answer passage or source title.
History renders the locator only if the current RLS-filtered source still matches its stored fingerprint.
The private `mastermind_private` schema must not be exposed in PostgREST; scoped read and mutation RPCs are explicitly granted to authenticated callers and run under existing RLS.
The history is personal, not an approval or shared audit trail.
A database claim prevents concurrent evaluation for the same author, project and key; interrupted work can be retried after failure or lease expiry.
This is not an exactly-once guarantee for a future external provider if the server terminates after sending a request but before recording its result.

The planned Azure path uses `MASTERMIND_LIVE_RETRIEVAL_PROVIDER=azure` and the server-only Search/OpenAI settings in `.env.example`.
It queries a pre-populated Azure Search index with both the authorized project ID and document ID as filters, selecting IDs only.
The API rejects mismatched results and fetches fresh evidence from Supabase before asking Azure OpenAI to select a passage by number.
It never uses text from Search or free-form text from the model as the answer.
The request does not expose source titles or IDs to the model and declares no tools.
Provider errors return 503 without falling back to demo results.

Azure provisioning, writes, and calls require separate approval and a spending ceiling.
Before a live check, obtain a designated Azure Search sandbox endpoint and index with a key field, retrievable/filterable string fields `project_id` and `document_id`, and a searchable fixture text field.
Use an approved indexing identity to populate only the synthetic fixture with the matching Supabase IDs, then give the runtime a query-only Search credential.
Use an approved Azure OpenAI endpoint and chat deployment compatible with JSON-object responses and the configured Chat Completions API version, with a server-only credential.
The current lexical Search contract does not implement embeddings, hybrid ranking, file upload/storage, automatic indexing, or a worker.

## Run the browser in live mode

Run FastAPI and the web dev server on explicitly loopback-bound ports.
For example, set `MASTERMIND_WEB_ORIGIN=http://127.0.0.1:5173` and `MASTERMIND_LIVE_RETRIEVAL_PROVIDER=extractive` on the Python server.
Before starting the web build or dev server, export:

```sh
export NEXT_PUBLIC_MASTERMIND_MODE=live
export NEXT_PUBLIC_MASTERMIND_API_URL=http://127.0.0.1:8000
export NEXT_PUBLIC_SUPABASE_URL=http://127.0.0.1:54321
export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY='<local publishable or anon key>'
```

The four `NEXT_PUBLIC_` values are bundled in the browser; never put an admin or service key in them.
Use a confirmed, fictional email/password account with appropriate project membership.
From [the local workspace](http://127.0.0.1:5173/), select an authorized project and ask a question.
A project creator can use **Add a text source** to upload a small UTF-8 `.txt` file.
Click the returned source title to reload the document under current permissions and verify the highlighted passage.
Reload, select the project again, and read your previous entries in **Question history**.
A recoverable submission failure keeps the draft and its key in the current project view; retry without editing the question to reuse that key.
A shared project's eligible senders can explicitly hand off a gap from question history when a verified receiving team is configured.
Questions, drafts and source data are not written to browser storage.
Removing `NEXT_PUBLIC_MASTERMIND_MODE` restores the original demo; live mode returns 404 from the demo API and never falls back to demo data.
The local proof does not establish enterprise OAuth or live provider compatibility.

## Local setup and tests

Use a dedicated local Supabase stack and fictional data only.
Install the Supabase CLI and start an isolated instance using its current documentation at https://supabase.com/docs/guides/local-development.
Apply all migrations under `supabase/migrations/` in order using the Supabase migration workflow.
Do not reset or otherwise administer any shared instance.
Obtain the local API URL, publishable or anon key, and service-role key from the local stack status; the latter is only used by the integration test to provision and clean up its own random fixtures.
Never expose the service-role key to a browser or use it as the API's publishable key.

From the repository root, use Python 3.14 with the hash-pinned dependency lock:

```sh
python3.14 -m venv /tmp/mastermind-identity-venv
/tmp/mastermind-identity-venv/bin/pip install --require-hashes -r backend/requirements.txt
export SUPABASE_URL=http://127.0.0.1:54321
export SUPABASE_PUBLISHABLE_KEY='<local publishable or anon key>'
export SUPABASE_SERVICE_ROLE_KEY='<local service-role key, integration tests only>'
(cd backend && /tmp/mastermind-identity-venv/bin/uvicorn app.main:app --port 8000)
```

Run the tests separately:

```sh
(cd backend && /tmp/mastermind-identity-venv/bin/python -m pytest -q)
(cd backend && RUN_SUPABASE_INTEGRATION=1 /tmp/mastermind-identity-venv/bin/python -m pytest -q)
```

The first command includes simulated HTTP contract tests and skips the real integration test unless explicitly enabled.
The opt-in identity test uses three fictional accounts to exercise real Auth, PostgREST and FastAPI project permissions, forbidden writes and revocation.
The opt-in retrieval test signs in two real fictional accounts and uploads one synthetic text fixture through FastAPI.
It checks exact citation offsets for the authorized account, direct RLS protection and no source data or downstream provider request for the outsider.
Its local extractive run uses no model; its Azure transport responses are simulated only to check the allow-listed Search query and model request and response contracts.
The opt-in history test checks concurrent retry, recovery from a failed attempt, fresh-client replay, privacy between teammates, and masking after source removal or project revocation.
These tests delete only their generated records and refuse non-local URLs.
A skipped test or simulated Azure response does not prove a live integration.
Local Auth and PostgREST must both be running; no Azure or Jira resources are involved.
