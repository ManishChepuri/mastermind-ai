# Visitor demo

Open `/demo` to try MasterMind without an account, or choose **Try the visitor demo** on the pilot sign-in screen.
Alex Chen, Jordan Lee, and Priya Shah share one fictional workspace in your browser.
They are role switches, not pilot logins.

## Try the handoff

1. **Alex Chen:** Start in Fraud Scoring Service. Ask **Why do we need test and production environments?** and open its citation for an answer from existing knowledge.
2. Still as Alex, ask **What access does our VM need to read restricted transaction data?**. MasterMind can't answer from the permitted examples, so it opens a simulated Jira story in Security Architecture.
3. **Jordan Lee:** Use **Play as**, open **Team inbox → Incoming**, and select the request. Mark it in review, then write a fictional reply or choose **Use sample answer**. Send it and choose **Approve for knowledge reuse** in the answered request.
4. **Priya Shah:** Return to Fraud Scoring Service and ask the same restricted-data question. The answer cites Jordan's approved reply, with no second story. **Insights → This workspace** shows the reuse event.
5. **Jordan Lee:** Reopen the request in **Team inbox → Answered** and choose **Withdraw approval**. Jordan's original reply remains in the request and conversation history, but it no longer appears in Knowledge or answers new questions. Ask again as Priya to see a fresh handoff instead of reuse.

**Demo guide** has shortcuts to Alex, Jordan, and Priya.
The Alex and Priya shortcuts fill the question without sending it.

## What is simulated

- Projects, people, source documents, and permission checks are fictional.
  The example sources are bundled with the app, so demo persona filtering is not a security boundary.
- Search matches topics using local rules, not an LLM.
  Known gaps automatically route within the demo; unknown topics ask for clarification.
  The pilot, by contrast, uses authenticated project permissions and explicit sharing consent.
- The Jira board tracks the demo's own requests.
  To watch a handoff across tabs, open `/demo?view=jira` in a second tab of the same browser profile.
  That board reflects the workspace's state at its next refresh, within a few seconds.
- **Infrastructure request** lets you review and simulate a Platform handoff.
  Nothing is provisioned, and no ticket or message is sent outside the browser.
- Demo actions don't call a backend, a provider, or a hosted database.
  The explicit public demo build serves its assets from the same site and uses system fonts.
  The other builds may fetch public Google Fonts.
  There's no per-action provider cost; hosting has not been set up or priced as part of this change.

## Where work is saved

The visitor workspace uses IndexedDB on the current origin and browser profile.
Switching roles, opening another tab, or reloading doesn't reset it.
A different browser profile (or an independent private session) starts with its own copy of the fictional project.
Tabs in the same profile share the workspace; different people using that same profile do not get separate copies.
Closing a private session or clearing the site's data can remove its work.
**Reset demo** replaces the saved workspace with the seed project, including for other visitor tabs on the same origin and profile.
Use fictional inputs only; this isn't a place for sensitive or company data.

The authenticated pilot is still at `/` in live mode.
It uses Supabase Auth and FastAPI, and demo roles cannot grant access to it.
See the [pilot runbook](PILOT.md) for that environment.
The older Sites demo on its own Worker retains its cookie-scoped D1 storage at `/`; it does not share records with `/demo`.

## Run locally

After `npm ci`, start native Next without a pilot configuration:

```sh
npm exec -- next dev --hostname 127.0.0.1 --port 3000
```

Open <http://127.0.0.1:3000/demo>.
The visitor route requires no API URL, credentials, database migration, or provider configuration.

## Public demo build settings for Vercel

Use a separate project from the authenticated pilot.
Keep the pilot set to `live`; its service configuration is unchanged.

- Framework preset: **Next.js**.
- Root directory: repository root.
- Node.js version: **24.x**.
- Install command: `npm ci` with build dependencies.
- Build command: `npm run build:next`.
- Output directory: use the Next.js preset default.
- Environment: set `NEXT_PUBLIC_MASTERMIND_MODE=demo` at build time and expose Vercel's system environment variables so `VERCEL=1` enforces a mode choice.

Do not add Supabase, FastAPI, Azure, Jira, or Cloudflare settings to this project.
Do not use `npm run build` or `npm start`; those commands belong to the legacy Worker.
The explicit demo mode redirects `/` to `/demo` and does not expose the legacy workspace API.
Confirm the intended project, release path, and hosting limits before linking or deploying.

## Verify two profiles locally

In a fresh checkout with dependencies installed and no local `.env` overrides, build and preview without any service settings.
Set `VERCEL=1` locally to exercise the hosted build guard:

```sh
export VERCEL=1 NEXT_TELEMETRY_DISABLED=1 NEXT_PUBLIC_MASTERMIND_MODE=demo
npm run build:next
npm run start:next -- --hostname 127.0.0.1 --port 31941
```

In another terminal at the repository root, run the smoke script with `chrome-devtools-axi` and installed Chrome.
Use fresh directories so both profiles start empty:

```sh
VISITOR_PROOF="$(mktemp -d)"
visitor_stage() {
  { cat tests/visitor-browser.mjs; printf '\nawait visitorJourney("%s", "http://127.0.0.1:31941", "demo");\n' "$2"; } |
    CHROME_DEVTOOLS_AXI_SESSION="visitor-$(basename "$VISITOR_PROOF")-$1" \
    CHROME_DEVTOOLS_AXI_USER_DATA_DIR="$VISITOR_PROOF/$1" chrome-devtools-axi run
}
visitor_stage a a-start && visitor_stage b b-independent && visitor_stage a a-revisit
```

The check opens the demo from `/`, exercises all three roles, and verifies a second profile can't see or alter the first profile's work.
It checks that withdrawal keeps the original reply but stops future reuse, and that the demo makes no fetch, XHR, or third-party resource requests.
To exercise the pilot's demo link instead of the redirect, run against a local live build.
Pass its origin and `"live"` as the second and third arguments to `visitorJourney`.
See the [pilot runbook](PILOT.md) for local pilot setup.
Stop the two Chrome sessions and the local Next server when finished.
