# Development

How to run MasterMind locally, check it, and keep the README screenshots current.
For what the product does, start with the [README](../README.md).

## Three builds from one repository

| Entry point | Identity and state | Workflow |
| --- | --- | --- |
| Visitor demo at `/demo` in demo mode | Fictional roles; IndexedDB in the current browser profile | Deterministic retrieval, simulated Jira and infrastructure requests; no backend or model calls |
| Authenticated pilot at `/` in live mode | Supabase Auth and Postgres project permissions | FastAPI for scoped ingestion, retrieval and team requests, with real Jira sandbox issues; no `/demo` route |
| [Legacy Sites demo](https://mastermind.hello566104.chatgpt.site) at `/` on its Worker | Fictional roles; cookie-scoped Cloudflare D1 workspace | Demo engine over `GET` and `POST /api/workspace` |

`lib/engine.ts` implements the fictional workflow for both demos.
`lib/browser-demo-workspace-client.ts` runs that workflow in the visitor's browser, while the Sites client uses its own API and repository.
The demos don't share records, create pilot credentials or grant access to live projects.

## Run the visitor demo

Use Node.js 22.13 or later and run from the repository root:

```sh
npm ci
npm exec -- next dev --hostname 127.0.0.1 --port 3000
```

Open <http://127.0.0.1:3000/demo>.
No backend, database setup, or API key is needed for the visitor route.
See the [visitor walkthrough](DEMO.md) for the full handoff, public demo build settings, and two-profile smoke test.

## Run the connected pilot

The pilot needs Supabase, FastAPI and, for live answers, Azure AI Search and Azure OpenAI.
See the [pilot runbook](PILOT.md) and [acceptance checklist](PILOT_ACCEPTANCE.md) for the local stack and hosted prerequisites.
[Public pilot](PUBLIC_PILOT.md) covers the Try as buttons, daily limits and the nightly reset.
[Identity](IDENTITY_FOUNDATION.md), [team requests](TEAM_REQUESTS.md), [retrieval and indexing](LIVE_KNOWLEDGE.md) and [Jira](JIRA_PILOT.md) describe the live API contracts.

## Run the legacy Sites demo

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
Use the [demo walkthrough](DEMO.md) for visitor browser checks and the [Azure handoff](AZURE_HANDOFF.md) for legacy integration notes.

Do not commit populated environment files or enter credentials into either demo.
`.sites-runtime`, `.vinext`, `.wrangler`, `node_modules`, and build output are local artifacts, not source to commit.
A local D1 migration does not initialize a hosted database.

## Refresh the README screenshots

The images in `docs/readme/` come from the public instant demo, not the connected pilot.
Retake them whenever the demo UI changes in a way the README steps would no longer match.

1. Open <https://mastermind-demo-pi.vercel.app/> in a fresh browser profile with a 1440×900 viewport, device scale 2 and the light color scheme.
2. Follow the five README steps exactly, with the sample answer rather than your own text.
3. Take one viewport screenshot at each step, then crop tightly around the area the step talks about.
4. Mark at most three controls per image with numbered red (`#eb001b`) rings, using the same numbers as the written step.
5. Rebuild `hero.gif` from the uncropped frames: six frames at 960 pixels wide with a one-line caption each, about 2 seconds per frame, no sound.
6. Check every crop and ring by eye before committing; update the alt text if a control's label changed.

The connected pilot is deliberately not captured: its shots stay marked as pending until a permitted hosted capture exists.
