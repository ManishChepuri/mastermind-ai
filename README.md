# MasterMind

MasterMind helps people on existing projects find answers across teams, request missing information, and reuse approved replies.
It guides infrastructure requests through review but never provisions resources.
It is a fictional hackathon project, not an official Mastercard product.

## Try the visitor demo

Open `/demo` to play Alex, Jordan, or Priya without signing in.
Ask a question, hand it off, reply, and approve the answer for reuse.
Withdrawing approval stops future reuse without deleting the original reply.
Roles share your workspace, but different browser profiles start with separate copies.

Use Node.js 22.13 or later and run from the repository root:

```sh
npm ci
npm exec -- next dev --hostname 127.0.0.1 --port 3000
```

Open <http://127.0.0.1:3000/demo>.
No backend, database setup, or API key is needed for the visitor route.
See the [visitor walkthrough](docs/DEMO.md) for the full handoff, public demo build settings, and two-profile smoke test.

## Three separate experiences

| Entry point | Identity and state | Workflow |
| --- | --- | --- |
| Visitor demo at `/demo` in demo mode | Fictional roles; IndexedDB in the current browser profile | Deterministic retrieval, simulated Jira and infrastructure requests; no backend or model calls |
| Authenticated pilot at `/` in live mode | Supabase Auth and Postgres project permissions | FastAPI for scoped ingestion, retrieval and team requests, with real Jira sandbox issues; no `/demo` route |
| [Legacy Sites demo](https://mastermind.hello566104.chatgpt.site) at `/` on its Worker | Fictional roles; cookie-scoped Cloudflare D1 workspace | Demo engine over `GET` and `POST /api/workspace` |

When the connected pilot is running with Jira delivery enabled, submitting a Platform infrastructure request queues a real issue in our private Jira sandbox.
Once the issue is delivered, its key and a link to open it in Jira appear on the request in MasterMind.
For security reasons, only invited reviewers can sign in to Jira and open the issue; everyone else can follow the request in MasterMind.
The visitor and legacy Sites demos only simulate Jira and never create real issues.

`lib/engine.ts` implements the fictional workflow for both demos.
`lib/browser-demo-workspace-client.ts` runs that workflow in the visitor's browser, while the Sites client uses its own API and repository.
The demos don't share records, create pilot credentials or grant access to live projects.

See the [pilot runbook](docs/PILOT.md) and [acceptance checklist](docs/PILOT_ACCEPTANCE.md) for the separate local pilot stack and hosted prerequisites.
[Identity](docs/IDENTITY_FOUNDATION.md), [team requests](docs/TEAM_REQUESTS.md), and [retrieval and indexing](docs/LIVE_KNOWLEDGE.md) describe the live API contracts.
[DESIGN.md](DESIGN.md) records the design tokens, including the original CPU-chip mark; the pre-redesign interface remains at `7f76e97`.

## Run the legacy Sites demo locally

The original D1 demo continues to use the Worker build.
From a fresh checkout:

```sh
npm ci
npm run build
node --import ./scripts/sites-env.mjs ./node_modules/wrangler/bin/wrangler.js d1 execute DB --local --config dist/server/wrangler.json --persist-to .wrangler/state --file drizzle/0000_gigantic_gressill.sql
npm run dev
```

Open <http://127.0.0.1:5173/>.
The initial build creates the local Wrangler configuration.
Apply the migration once per fresh local database; do not replay it against an already initialized database.
Development and built previews share `.wrangler/state`; the first workspace request seeds its fictional project.
`npm start` previews the built Worker locally at its printed URL.
`npm run install:ci` is the starter's portable wrapper around a locked npm install.

## Verify and extend

```sh
npm test
npm run typecheck
npm run lint
# With the local legacy Worker running:
node tests/api.smoke.mjs
```

Engine tests cover cited answers, gap routing, duplicate requests, idempotency, approval and withdrawal, audience checks, redaction, team selection, unknown ownership, personal workspaces, and infrastructure validation.
Client tests cover request shapes and error propagation.
Use the [demo walkthrough](docs/DEMO.md) for visitor browser checks and the [Azure handoff](docs/AZURE_HANDOFF.md) for legacy integration notes.

Do not commit populated environment files or enter credentials into either demo.
`.sites-runtime`, `.vinext`, `.wrangler`, `node_modules`, and build output are local artifacts, not source to commit.
A local D1 migration does not initialize a hosted database.
