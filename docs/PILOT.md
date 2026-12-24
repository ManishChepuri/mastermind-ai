# Authenticated fictional pilot

The authenticated pilot uses native Next.js for the web UI, FastAPI for live commands, and Supabase Auth and Postgres for identities, access control and persistence.
Live builds return 404 for `/demo`, so the pilot does not ship the simulated visitor workspace or its mock Jira board.
Run the [visitor demo](DEMO.md) as its own demo-mode deployment.
A dedicated connected pilot can separately opt in to [shared fictional sign-in with limits and a nightly reset](PUBLIC_PILOT.md).

The original Sites demo stays on Vinext/Cloudflare Workers with D1.
A native Next build does not include the D1 adapter: `/api/workspace` returns 404 under native Next and in live mode on a Worker.
The [visitor demo](DEMO.md) does not rely on that API.

## Isolated local setup

Use a clean checkout, a supported Node 22.x release at or above 22.13.0, Python 3.14, Docker Compose v2 and `chrome-devtools-axi` with Chrome for the browser check.
Start from the repository root.
Pick three consecutive free ports for Supabase, FastAPI and Next, respectively (the commands below use 27688 through 27690).
The Compose project name, Postgres credentials and test signing key are generated per run.
Only the Supabase HTTP gateway publishes a Docker port, bound explicitly to `127.0.0.1`; GoTrue, PostgREST and Postgres use the isolated Compose network.
The gateway supports only Auth and the Data API, not Storage, Studio or Realtime.

```sh
umask 077
PILOT_DIR="$(mktemp -d)"
export PILOT_DIR
npm ci
python3.14 -m venv "$PILOT_DIR/venv"
PILOT_PY="$PILOT_DIR/venv/bin/python"
"$PILOT_PY" -m pip install --require-hashes -r backend/requirements.txt
"$PILOT_PY" scripts/pilot_env.py "$PILOT_DIR" --port-base 27688
(
  set -ea
  . "$PILOT_DIR/pilot.env"
  set +a
  docker compose --env-file "$PILOT_DIR/pilot.env" -f pilot/compose.yaml up -d --wait --wait-timeout 180
  published="$(docker compose --env-file "$PILOT_DIR/pilot.env" -f pilot/compose.yaml port gateway 8080)"
  test "$published" = "127.0.0.1:$PILOT_SUPABASE_PORT"
  "$PILOT_PY" scripts/pilot_seed.py --confirm-dedicated-local-stack --output "$PILOT_DIR/accounts.json"
)
```

`up -d --wait` starts only this Compose project and waits for its services.
Confirm the port command reports `127.0.0.1:<selected port>` before seeding.
All numbered `supabase/migrations/` are applied in filename order when the empty data volume is initialized.
The seed refuses non-loopback URLs and refuses an instance that already has accounts or organizations.
Never expose or forward this local gateway, point the seed at a tunnel, or use it against a hosted or shared instance.
`pilot.env` and `accounts.json` are mode 0600 outside the checkout.
Keep them private; the generated keys expire after seven days and account passwords are randomized on every seed.
The seed uses a local service-role key to provision Auth accounts and memberships, but neither the browser nor the FastAPI runtime uses that key.
The seed uses `psql` inside the verified task-owned Compose database to opt the Platform route into `mastermind_private.infrastructure_routes`.
This does not expose that table or add Data API grants.
No baseline reply, approval, Jira mapping or Jira issue is seeded.

| Fictional account | Workspace access |
| --- | --- |
| Alex Chen, Fraud Engineering | Owns the shared **Fraud Scoring Service**, its **Environment tiers & release path** source, and a separate private lab draft. |
| Priya Shah, Fraud Engineering | Can access the shared project, but not Alex’s private draft or personal question history. |
| Jordan Lee, Security Architecture | Can review, reply and approve a configured Security handoff without access to its project. |
| Morgan Reed, Security Architecture | Can review and reply, but cannot approve. |
| Taylor Singh, Infrastructure Platform | Can receive and review Platform intake without an originating project grant or approval rights. |
| Casey Brooks, Settlement Operations | Can work on **Settlement Reconciliation**, but cannot read the Fraud project, source, request or reply. |

## Native production smoke

```sh
"$PILOT_PY" scripts/pilot_smoke.py "$PILOT_DIR"
```

Run this against a fresh seed, with no checkout-local `.env` overrides.
It checks real Auth and identity reads before spending time on the build; a green GoTrue liveness request does not prove a working database connection.
It then builds and starts native Next and FastAPI on loopback using only the necessary environment variables.
The smoke exercises exact-origin CORS, disabled demo endpoints, independent sign-in, citation expansion, handoff and reply, persistence after restarting FastAPI, approval and withdrawal, reviewed Platform intake, and outsider denial.
It uses four isolated Chrome profiles, with a separate account for each; it does not use the demo persona switcher or share Auth sessions.
It also checks authorized and denied access directly through FastAPI and Supabase’s RLS-filtered Data API.
Logs and Chrome profiles stay in the private pilot directory.
The automated browser scenarios are desktop coverage, not an accessibility certification.

Run API authorization and provider-contract tests on a *separate, unseeded* Compose project with the same migrations.
The simulated Azure worker indexes the entire test database, so a seeded pilot would add an unrelated index job to that test.
Choose another free port range and start the stack without running `pilot_seed.py`:

```sh
PILOT_TEST_DIR="$(mktemp -d)"
"$PILOT_PY" scripts/pilot_env.py "$PILOT_TEST_DIR" --port-base 27762
(
  set -ea
  . "$PILOT_TEST_DIR/pilot.env"
  set +a
  docker compose --env-file "$PILOT_TEST_DIR/pilot.env" -f pilot/compose.yaml up -d --wait --wait-timeout 180
  export RUN_SUPABASE_INTEGRATION=1
  (cd backend && "$PILOT_PY" -m pytest -q)
)
```

The regular browser smoke uses `extractive` mode, a deterministic local passage selector that does not invoke Azure or make a Jira call.
It does not prove Azure hybrid ranking, model quality, or real Jira sandbox delivery.
Check the [pilot acceptance matrix](PILOT_ACCEPTANCE.md) for the boundary between local, simulated and hosted evidence.

### Pause or reset

To stop the containers and keep the persistent volume, use `docker compose --env-file "$PILOT_DIR/pilot.env" -f pilot/compose.yaml stop` from the same checkout and environment.
To reset, use a new private directory and fresh ports, or verify the Compose project name and run `docker compose --env-file "$PILOT_DIR/pilot.env" -f pilot/compose.yaml down --volumes` **only for your disposable pilot project**.
`down --volumes` permanently removes that project’s synthetic database, including its users, questions and requests.
Keep no old profiles or password files in use after resetting; create new credentials with the setup above.
Never use a broad Docker prune, reset a shared Supabase instance, or point Compose at a shared project name.
If Docker Desktop cannot mount recently rebased files, copy the committed `pilot/` and `supabase/migrations/` directories together into private scratch and use that copy for all Compose commands.
Keep the Compose files and migrations at the same commit.
Pass `--compose-file` to the seed if the Compose file is outside the checkout.

## Build the FastAPI image locally

```sh
docker build --platform linux/amd64 --tag mastermind-api:pilot backend
docker image inspect mastermind-api:pilot --format '{{.Os}}/{{.Architecture}} {{.Config.User}}'
```

Use `backend` as the build context, not the repository root.
Expect `linux/amd64 10001:10001` from the inspection.
The pinned Python 3.14 base and hashed lock are installed at build time; the image contains only the backend's runtime sources and lock from the checkout.
Inject settings at runtime, not with build arguments or files in the context.
The default command listens on container port 8000; `/v1/health` is process liveness, not Supabase readiness.

For a container smoke against the seeded Compose stack, attach with `--network container:<gateway-container-id>` and set `SUPABASE_URL=http://127.0.0.1:8080`, the gateway's internal loopback listener.
Use `docker compose ps -q gateway` with the same Compose file and private env file to get that ID.
Pass only `SUPABASE_PUBLISHABLE_KEY`, the exact local `MASTERMIND_WEB_ORIGIN`, and `MASTERMIND_LIVE_RETRIEVAL_PROVIDER=extractive` in addition to that URL; do not pass the full `pilot.env`.
Do not publish another port; probe `http://127.0.0.1:8000` from inside the API container with its Python `httpx` client via `docker exec`.
Run the health, CORS, bearer and outsider checks below with local values, then stop the API container before stopping the Compose gateway.
This keeps the existing loopback protections intact and requires no Azure or Jira credentials.

## Hosted topology and authority gates

The intended Vercel project serves only the native Next web UI.
Host FastAPI separately using the Linux amd64 image or the equivalent pinned Python 3.14 runtime from `backend/`.
For Azure Container Apps, target port 8000 and start with Consumption, zero minimum replicas and one maximum replica if the approved budget and cold-start tolerance support it.
Provide an HTTPS origin (directly or through that host’s TLS ingress), not a loopback URL, path-prefixed URL or redirect.
Use a dedicated Supabase sandbox on an approved account, apply the migrations in order and enforce that `mastermind_private` is not exposed via the Data API.
Use a separate sandbox and identity boundary from the Sites demo, any existing deployment, and production data.
No deployment, linking, account provisioning or hosted secret changes are done by this runbook’s local commands.

**Next build settings:** Next.js framework preset, repository root, Node 22.x or another Vercel-supported major that meets the package minimum, `npm ci` with build dependencies, and `npm run build:next`.
Do not use the repository’s Worker commands `npm run build` or `npm start` for this project.
Native live builds reject a missing or invalid public key before bundling.
Use `live` on the pilot project, not the `demo` mode intended for a separate public site.
Expose Vercel’s system environment variables so `VERCEL=1` requires a recognized mode and non-loopback HTTPS service origins in live builds.
The following four values are public and fixed into the compiled client, so changing an origin requires a rebuilt deployment:

| Web environment variable | Intended value |
| --- | --- |
| `NEXT_PUBLIC_MASTERMIND_MODE` | `live` |
| `NEXT_PUBLIC_MASTERMIND_API_URL` | Exact HTTPS FastAPI origin |
| `NEXT_PUBLIC_SUPABASE_URL` | Exact HTTPS Supabase project origin |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Public project publishable key, never a service-role or secret key |

**FastAPI runtime settings:** `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` for the same sandbox project; `MASTERMIND_WEB_ORIGIN` set to the single exact HTTPS pilot web origin without a path; and explicitly choose the approved `MASTERMIND_LIVE_RETRIEVAL_PROVIDER`.
Use a stable, restricted preview hostname so branch URLs do not force wildcard CORS.
Allow GET/POST with `Authorization`, `Content-Type` and `Idempotency-Key`; CORS is not authorization.
The browser sends a bearer access token, not an API cookie; FastAPI verifies it against Supabase Auth and forwards the same identity for RLS.
Ensure the Python ingress preserves `Authorization` and `Idempotency-Key`, forwards `OPTIONS` without an HTTP login redirect, and does not cache private responses.
Enable Supabase email/password for the current sign-in screen, restrict self-registration, and provision individual confirmed accounts and roles through a trusted administrative process.
Do not publish or share working passwords, use a service-role key at runtime, or grant extra read privileges to make a smoke test succeed.
Enterprise OAuth and refresh-token behavior on a real domain are not established by this procedure.

Before any action that could publish:

1. Confirm the exact Vercel team, project, Git repo, preview protection/authorized participants, deploy branch, auto-deploy behavior, cost owner and limits.
2. Confirm authority for a dedicated Supabase sandbox, separate HTTPS Python runtime, approved migrations and named pilot accounts.
3. Obtain separate approvals for Azure Search/OpenAI (bounded usage, least-privilege runtime and indexing identities) and Jira sandbox (recipient visibility, restricted credentials, delivery worker and reconciliation policy) before enabling those providers.
4. Confirm the registry, log retention, existing quotas or plan limits, stop procedure and cost owner before provisioning.
   Scale-to-zero and free tiers do not guarantee a $0 bill.
   Do not enable Git auto-deploy or hosted CI for this pilot.

### Hosted acceptance, in order

1. **Supabase and seed.** On the approved empty sandbox, apply every file in `supabase/migrations/` in filename order, record the applied versions and keep `mastermind_private` out of the Data API exposed schemas.
   Disable public signup and create six independent confirmed email/password accounts through the Auth admin UI or API.
   Map their new Auth UUIDs to the existing roster and rows in `scripts/pilot_seed.py` using trusted administrative writes; do not run or adapt the loopback-only seed against the hosted service.
   Keep Alex's two projects, Priya's shared grant only, Jordan's Security approval grant only, Morgan's Security reply access, Taylor's opted-in Platform route, and Casey's separate Settlement project.
   Start with the fictional environment document, manual Security handoff, and no pre-existing replies, approvals or Jira mappings.
   Verify a signup attempt returns `signup_disabled` and that `GET /rest/v1/jira_deliveries?select=request_id&limit=1` with `Accept-Profile: mastermind_private` returns a schema rejection (`406`, `PGRST106`), both with the publishable key alone and with a signed-in pilot bearer.
2. **Web and API with providers off.** Restrict the stable preview to approved reviewers and set FastAPI to `extractive` without a Jira worker.
   From the real HTTPS origins, check `GET /v1/health` returns `200` and `{"status":"ok"}`.
   Send `OPTIONS /v1/ask` with the preview `Origin`, `Access-Control-Request-Method: POST`, and `Access-Control-Request-Headers: authorization,content-type,idempotency-key`; expect the exact origin and allowed headers, with no login redirect.
   Repeat with a different origin; expect no `Access-Control-Allow-Origin`.
   `GET /v1/me/projects` with no token or an invalid token must return `401` and `Cache-Control: no-store`; the same request with each valid token must list only that account's permitted projects.
   In separate browser profiles, check Alex's exact document citation, Security reply and Platform intake; check that Casey cannot open those project, source or request URLs (`404`).
   Repeat a submitted `POST /v1/ask` with the same bearer and idempotency key and expect the same receipt; change the question and expect `409`.
   Test sign-out, token expiry and refresh, immediate membership revocation, and restore before widening access.
3. **Azure hybrid.** Use the schema, matching embedding settings and worker procedure in `docs/LIVE_KNOWLEDGE.md`.
   Prefer Entra authentication with an index-scoped reader for FastAPI's Azure Container Apps identity and a separate index-scoped contributor for the operator-run indexer.
   If using an approved key-based sandbox instead, keep the write-capable Search key isolated to the indexer and use only a Search query key in FastAPI.
   The earlier Entra-authenticated one-document BM25 check did not exercise these adapters, vectors or OpenAI.
   Confirm model deployment, region, dimensions, data handling and a bounded call budget before sending fictional data.
   Run a bounded index batch, require ready receipts and verify that the approved document query sends both text and a vector with the authorized prefilter.
   Check that the citation offsets and excerpts resolve to the canonical source, that an unapproved reply is never reused, and that Priya's paraphrase cites the newly approved version without creating another request.
   Revise and reapprove to verify the new version, then withdraw it and verify that the old source and stored answer are suppressed even while the index retains its rows.
   Check that Casey's denied query sends nothing to embedding, Search or chat.
   Record provider compatibility and the labeled evaluation results separately from the local fixtures.
4. **Jira sandbox.** After the separate sandbox, audience, restricted account and notification checks in `docs/JIRA_PILOT.md`, add only the approved mappings and run the isolated worker with `--once` for the first bounded test.
   Submit one fictional Platform receipt and intentionally withhold the successful create response from the worker in a controlled test; confirm one issue was actually created in the approved destination.
   Run reconciliation, including an authorized retry, and require the same receipt label and issue ID, one issue total and no second create while searches are empty or delayed.
   Confirm the issue contains only the minimal routing fields and sign-in-required link; Casey cannot open the receipt and changing Jira's status does not answer or approve it in MasterMind.
   If the uncertain-create case cannot be exercised safely, record it as unverified rather than forcing a resend.

Local Compose uses real Auth, PostgREST and PostgreSQL.
Local Azure and Jira contract tests use their real adapters with synthetic HTTP responses; neither these nor the earlier live BM25 check prove hosted hybrid retrieval or delivery.
No hosted pilot steps are implied by a local image build.

Rollback the web/API together to the last compatible version or put the pilot in maintenance mode.
Disable authorized external dispatch before any data repair, preserve committed work and inspect existing effects before retrying.
The API must not send pilot users to the legacy demo as a fallback.

See https://vercel.com/docs/frameworks/full-stack/nextjs, https://vercel.com/docs/functions/runtimes/node-js/node-js-versions, and https://supabase.com/docs/guides/api/securing-your-api for host-specific details.
