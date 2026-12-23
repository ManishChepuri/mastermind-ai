# Original MasterMind pilot acceptance

This checklist tracks the original authenticated product, not the Cloudflare persona demo or the later connector release.
**Local** means real services and state on an isolated machine, **simulated** means a provider response or transport supplied by a test, and **hosted** means an authorized test on the actual HTTPS services.
An integration rehearsal does not qualify an exact combined `main` revision.
Run the [native smoke and sandbox procedure](PILOT.md) on that revision before release, and record the full SHA and the independent profiles/roles used without publishing login details.

## Reference journey

| Step | Local evidence and limits | Hosted requirement |
| --- | --- | --- |
| Alex selects Fraud Scoring Service | Seeded Auth identity, real project membership and private draft. The outside account starts in a separate project. Connect/share commands are not equivalent to trusted setup. | Separate confirmed accounts and exact project grants in the sandbox. |
| Alex asks why test and production are needed | `extractive` selects the exact seeded passage, opens the authorized source and creates no request. No Azure call. | Verify permission-trimmed hybrid retrieval with the actual indexed source and answer/excerpt. |
| Alex asks about restricted VM access | The source deliberately omits the answer. Browser smoke explicitly sends a reviewed question to the configured Security team. This seed disables automatic sends; the manual handoff is not proof of automatic routing. | Verify authorized routing/consent and real sandbox issue delivery without disclosing restricted context. |
| Repeat the pending question | The team integration test checks same-sender equivalent pending requests link to one internal record. That does not prove one external issue. | Reconcile a lost create response and demonstrate one issue, including during retries. |
| Jordan reviews and responds | Separate browser and real persisted reply; no project grant for the receiving team. Alex retrieves the unapproved reply after FastAPI restarts. | Confirm independent sessions, no unapproved search reuse, and correct inbox/project scope. |
| Jordan approves the reply | Explicit versioned approval and audience in Postgres; local extractive mode does not index it. | Run the approved index workflow with actual Azure and verify index readiness. |
| Priya asks a paraphrase | Teammate access to the original request and independent history are covered by native smoke. The provider test exercises paraphrase matching and current-version reuse with simulated Azure; local extractive mode is document-only. | Cite the approved reply with the current authorized version, record reuse, and prove request and Jira counts do not increase. |
| Withdrawal and unrelated account | Direct and browser access checks use real local Auth/RLS. The integration suite exercises revocation and withdrawal; provider simulations do not prove removal from a hosted index. | Repeat access and withdrawal while old search entries remain, and verify no leakage through history, citations, inbox, search, or links. |

## PRD test matrix

| ID | Status on the pilot path | Gap, limit or follow-up |
| --- | --- | --- |
| AT-01 | Partial local: shared team membership, private draft and independent browser sign-ins. | Trusted provisioning only for the seed; do not credit an end-user project connect/share journey without running it. |
| AT-02 | Local API and RLS tests check identity and authorization, including denied project/source/request reads and blocked privileged writes. | Verify expired/renewed sessions and a cross-organization negative test on the actual hosted topology. |
| AT-03 | Local browser journey opens the exact stored source passage; no handoff for this answer. | Repeat with real Azure evidence indexing and generation. |
| AT-04 | Partial: provider contract covers verified ownership outside selected scope. | An end-user scope edit followed by resubmission is not covered by the native smoke. |
| AT-05 | Partial: explicit verified handoff locally; provider contract tests cover additional retrieval decisions. | Record false escalations and unknown-owner cases with real provider behavior before pilot acceptance. |
| AT-06 | Partial: local retries/concurrency and internal pending deduplication. | Real external exactly-once and uncertain delivery are unverified. |
| AT-07 | Local: wrong-team reply denial in API tests; authorized reply before approval in two native browser profiles. | Repeat on the sandbox for permission scope and no pre-approval indexing. |
| AT-08 | Simulated Azure: approved version, paraphrase and material-question distinctions. | No hosted indexing, Azure evaluation, or live reuse proof. |
| AT-09 | Local RLS and withdrawal tests; Azure access and history checks use simulated provider responses. | Repeat on hosted HTTPS with stale index entries and verify scope through all surfaces. |
| AT-10 | Partial simulated: provider error and invalid evidence checks. | Verify real provider failures and no spurious external effects; stale connector access is later connector scope. |
| AT-11 | Jira feature branch has an outbox, reconciliation logic and provider simulations, but no real sandbox or webhook replay proof. | Repeat lost-response delivery against the authorized sandbox. Inbound connector/webhook sync is a later release. |
| AT-12 | Partial local: scoped text, Markdown and text-based PDF ingestion and version/access tests. | The browser seed is not upload proof. Repeat file/version/delete tests against a hosted private file and index workflow. |
| AT-13 | The combined feature branch seeds an opted-in Platform route that the native smoke exercises with reviewed and edited fields. This is not combined-main proof. | Verify validation and duplicate submissions on the release revision, one receipt for Platform, and no resource provisioning. |
| AT-14 | Partial local: desktop browser panels and reload after request/reply persistence. | Complete keyboard, focus, narrow-width and device coverage. |
| AT-15 | Combined feature branch exposes stored request, approval and Jira delivery events and provider state; complete live Insights not verified. | Reconcile latency and reuse counts to committed events and verify provider degradation labels. No demo count qualifies. |

## Release gates

- [ ] Retest the exact combined `main` SHA after the prerequisite branches land, with no duplicate prerequisite diffs in the delivery branch.
- [ ] Confirm external deployment and publication authority before triggering a push that could deploy, and record the exact pipeline head and checks.
- [ ] Prove the full hosted reference journey, including independent accounts, verified sandbox issue and reconciliation, indexing, approved reuse, withdrawal, and outsider denial.
- [ ] Run the labeled evaluation set against the actual chosen Azure deployments, and report denominators and failures for retrieval, grounded answers, routing and reuse rather than transferring simulated scores.
- [ ] Exercise restore and rollback in the approved sandbox, and document account ownership, capacity, cost, retention and operations sign-off.

Do not mark the pilot complete because localhost or the persona demo works.
The repeatable local seed needs no hosted resources; the actual hosted acceptance gates require authority and access.
