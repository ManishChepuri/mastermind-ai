# Authenticated fictional pilot

The authenticated pilot uses native Next.js for the web UI, FastAPI for live commands, and Supabase Auth and Postgres for identities, access control and persistence.
The live sign-in at `/` links to `/demo`, a separate visitor workspace with fictional personas and browser-only state.
Visitor roles do not sign anyone in or grant pilot access.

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

## Hosted topology and authority gates

The intended Vercel project serves only the native Next web UI.
Deploy FastAPI separately to an approved Python host running the hash-pinned `backend/requirements.txt` with Python 3.14 and `uvicorn app.main:app`, working directory `backend/`.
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
4. Repeat the journeys on the **actual** HTTPS origins with fresh profiles and check provider health, denied access, permissions revocation, cost controls and a restore drill before calling this a hosted pilot.

Rollback the web/API together to the last compatible version or put the pilot in maintenance mode.
Disable authorized external dispatch before any data repair, preserve committed work and inspect existing effects before retrying.
The API must not send pilot users to the legacy demo as a fallback.

See https://vercel.com/docs/frameworks/full-stack/nextjs, https://vercel.com/docs/functions/runtimes/node-js/node-js-versions, and https://supabase.com/docs/guides/api/securing-your-api for host-specific details.
