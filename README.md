# MasterMind

MasterMind helps people find answers across teams, send the gaps to the team that owns them, and reuse the replies that team approves.
It's a fictional hackathon project, not an official Mastercard product, and every person, project and document in it is made up.

**[Try the instant demo](https://mastermind-demo-pi.vercel.app/)** - no sign-up, about three minutes.

![Alex gets a cited answer, a gap goes to Security, Jordan replies and approves it, Priya reuses the reply, and Insights counts the reuse](docs/readme/hero.gif)

## Pick an experience

| | Instant demo | Connected pilot |
| --- | --- | --- |
| Where | <https://mastermind-demo-pi.vercel.app/> | <https://mastermind-connected-pilot.vercel.app/> |
| Sign-in | None; switch roles with **Play as** | **Try as Alex**, **Jordan** or **Priya** |
| Your work | Your own workspace, saved in this browser | One shared fictional workspace, reset nightly |
| Answers | Local rules over bundled fictional sources | Azure AI Search and Azure OpenAI, with verified citations |
| Jira | Simulated `DEMO-…` stories inside the demo | Real issues in a private Jira sandbox, for Platform requests |

Start with the instant demo.
The connected pilot tells the same story against real services.

## Instant demo in five steps

You start as **Alex Chen** from Fraud Engineering, in the **Fraud Scoring Service** project.
Numbers in the pictures match the numbers in the steps.

### 1. Ask something MasterMind already knows

Click the suggested question **Why do we need test and production environments?**
MasterMind answers from existing team knowledge; open the source chip (1) to see the document behind the answer.

<img src="docs/readme/01-cited-answer.png" width="636" alt="Alex's question with MasterMind's answer and the Environment tiers and release path source chip circled as 1">

### 2. Ask something it doesn't know

Type **What access does our VM need to read restricted transaction data?** into the question box and send it.
The permitted sources don't cover this, so MasterMind sends the question to Security Architecture with the project context (1) and opens a simulated Jira story for them.

<img src="docs/readme/02-security-handoff.png" width="636" alt="MasterMind explains it sent the question to Security Architecture, with the REQ-101 request card circled as 1">

### 3. Answer it as Jordan

Pick **Jordan Lee** in **Play as** (1), open **Team inbox** (2) and select the request (3).

![Jordan's team inbox with Play as circled as 1, Team inbox circled as 2 and the incoming request circled as 3](docs/readme/03-jordan-inbox.png)

Choose **Use sample answer** (1), tick **Approve this answer for reuse** (2), then **Send answer** (3).

<img src="docs/readme/04-reply-and-approve.png" width="680" alt="The reply form with Use sample answer circled as 1, the Approve this answer for reuse checkbox circled as 2 and Send answer circled as 3">

### 4. Ask again as Priya

Pick **Priya Shah** in **Play as**, open **Workspace**, and ask the same restricted-data question.
This time the answer comes straight back and cites Jordan's approved reply (1), so nothing new goes to Security.

<img src="docs/readme/05-priya-reuse.png" width="636" alt="Priya's question answered from Jordan's approved reply, with the approved-answer citation circled as 1">

### 5. See the reuse

Open **Insights** (1) and choose **This workspace** (2); **Answers reused** (3) now counts Priya's answer.

![Insights with the Insights menu item circled as 1, This workspace circled as 2 and the Answers reused count circled as 3](docs/readme/06-insights.png)

### More to explore

- As Jordan, reopen the request under **Team inbox → Answered** and choose **Withdraw approval**; Priya's next ask goes back to Security.
- **Infrastructure request** walks through a Platform request with review before sending; nothing is provisioned.
- **Jira board** shows the simulated stories, and **Demo guide** has shortcuts for each role.
- **Reset demo** at the bottom of the page puts the workspace back to the start.

Different browser profiles get separate workspaces, so you won't see anyone else's activity.
More detail is in the [visitor walkthrough](docs/DEMO.md).

## Connected pilot

The pilot is always available at <https://mastermind-connected-pilot.vercel.app/>.
It sleeps when no one is using it, so after a quiet period the page shows **Waking up the live pilot** for about 20 seconds before the workspace opens (see [availability](docs/PUBLIC_PILOT.md#availability)).
It's one shared fictional workspace, so don't enter real data; daily limits and a nightly reset apply.
Screenshots for these steps are pending until a hosted capture is cleared for publication.

1. **Try as Alex.** Open **Fraud Scoring Service** and ask **Why do we need test and production environments?**; the answer quotes and cites the exact passage it came from.
2. Still as Alex, tick **Send to the verified owner if no answer is found** and ask the restricted-data question; with no permitted evidence, it goes to Security Architecture (or review it and choose **Send team request**).
3. **Sign out**, then **Try as Jordan.** Open the request in **Team inbox**, write a reply with **Send reply**, and approve it with **Approve version 1**.
4. **Sign out**, then **Try as Priya.** Ask the same question; once the approval is indexed (usually within a minute), the answer cites Jordan's reply instead of opening a new request.
5. **As Alex again**, choose **Infrastructure request**, fill in a fictional Platform request, then **Review request** and **Submit to Platform**.

When the connected pilot is running with Jira delivery enabled, submitting a Platform infrastructure request queues a real issue in our private Jira sandbox.
Once the issue is delivered, its key and a link to open it in Jira appear on the request in MasterMind.
For security reasons, only invited reviewers can sign in to Jira and open the issue; everyone else can follow the request in MasterMind.
The visitor and legacy Sites demos only simulate Jira and never create real issues.

Security questions stay in **Team inbox**, where Jordan replies and approves; Jira holds the Platform issue and a link back, not the question or the reply.

<details>
<summary>Pilot limits and caveats</summary>

- Daily limits per UTC day, per visitor and for the whole pilot: 6 and 30 new questions; 2 and 8 uploads and newly approved replies combined; 1 and 4 Jira issues.
- A reset at 05:00 UTC puts the workspace back to its fictional starting point; it doesn't delete Jira issues, and it doesn't refill that day's limits.
- After a quiet period the pilot takes about 20 seconds to wake up, and the page tells you while it waits.
- A Platform request is reviewed, never provisioned, and no access is granted.
- Only invited reviewers can open the Jira sandbox; there's no shared Jira login.

</details>

## How it's built

Each numbered box is described below: what it does, and why we picked it.

```mermaid
flowchart TB
  subgraph demo ["Instant demo"]
    direction LR
    A["1 · Next.js in the browser"] --> B["2 · IndexedDB"]
  end
  subgraph pilot ["Connected pilot"]
    direction LR
    C["3 · Next.js on Vercel"] --> D["4 · FastAPI on Azure Container Apps"]
    D --> E["5 · Supabase Auth + Postgres"]
    D --> F["6 · Azure AI Search"]
    D --> G["7 · Azure OpenAI"]
    D -- wake --> H["8 · Maintenance worker"]
    E -- queue --> H
    H -- index --> F
    H --> I["9 · Jira Cloud sandbox"]
  end
  demo ~~~ pilot
```

### In the instant demo

#### 1 · Next.js in the browser

- **What it does:** serves the same interface as the pilot and runs the fictional workflow engine (`lib/engine.ts`) entirely in the visitor's browser.
- **Why we chose it:** anyone gets the whole Alex, Jordan and Priya story in one click, with no sign-in, no server that can be down, and no cost per visit.

#### 2 · IndexedDB

- **What it does:** saves each visitor's fictional workspace in their own browser profile.
- **Why we chose it:** every visitor gets a private sandbox without accounts or a database, and it survives a reload.

### In the connected pilot

#### 3 · Next.js on Vercel

- **What it does:** the signed-in interface, plus the server route behind the **Try as** buttons that signs in as the fictional persona and keeps the session in an encrypted HttpOnly cookie.
- **Why we chose it:** it reuses the demo's interface and keeps persona passwords and tokens out of browser code.

#### 4 · FastAPI on Azure Container Apps

- **What it does:** the Python API for questions, uploads, cited answers, team requests, replies and approvals; it checks the sign-in on every call and uses idempotency keys so a retried click never creates duplicates.
- **Why we chose it:** Python suits search and model work, and Container Apps scales it to zero when idle, at the cost of a short wake-up after a quiet period.

#### 5 · Supabase Auth + Postgres

- **What it does:** signs people in and stores projects, memberships, questions, requests, replies, approvals, daily limits and the Jira delivery queue.
- **Why we chose it:** row-level security rules in the database decide who can see what, and the API passes along the user's own token rather than an all-powerful key.

#### 6 · Azure AI Search

- **What it does:** indexes the fictional sources and approved replies, and runs hybrid keyword and vector search limited to what the signed-in role may see.
- **Why we chose it:** hybrid ranking catches reworded questions, and the permission filter applies before anything reaches the model.

#### 7 · Azure OpenAI

- **What it does:** creates the embeddings used by search and drafts the answer from the retrieved evidence.
- **Why we chose it:** MasterMind keeps only exact, verified quotes as citations, and withholds the whole answer if a source has changed, so a model mistake means no answer rather than a wrong citation.

#### 8 · Maintenance worker (Container Apps)

- **What it does:** wakes when the API queues work, to index uploads and newly approved replies and deliver Jira issues, and once a day between 05:00 and 06:00 UTC, when a Vercel cron asks it to reset the fictional data; it sleeps the rest of the time.
- **Why we chose it:** nothing runs while no one is using the pilot, and only the worker holds search-write and Jira credentials, so the public API never does.

#### 9 · Jira Cloud sandbox

- **What it does:** receives a generic issue for each eligible Platform request, with a link back to MasterMind.
- **Why we chose it:** teams already track work in Jira, and one private sandbox project with individually invited reviewers keeps it safe to show.

### Running cost

The instant demo has no per-visit cost: it makes no backend or provider calls, and all the work happens in the visitor's browser.
The pilot uses free tiers and scale-to-zero where they're available, and the whole-pilot daily limits cap the pay-per-use Azure OpenAI calls.
Both Container Apps scale to zero when idle, and light use stays inside their monthly free grant; the Azure OpenAI tokens for one question cost a small fraction of a cent.
Free tiers and scale-to-zero don't guarantee a $0 bill, which is why those limits are per day and shared across every visitor.

## Where it came from

We started MasterMind at a hackathon, to stop teams answering the same cross-team questions over and over.
I finished developing it after the hackathon, including the connected pilot.

## Run it yourself

Local setup, tests and the screenshot refresh steps are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).
The [pilot runbook](docs/PILOT.md), [public pilot](docs/PUBLIC_PILOT.md) and [Jira sandbox](docs/JIRA_PILOT.md) docs cover operating the connected pilot.
[DESIGN.md](DESIGN.md) records the design tokens.
