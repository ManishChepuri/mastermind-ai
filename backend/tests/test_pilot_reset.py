"""Nightly reset keeps working when Jira housekeeping fails. Jira runs through MockTransport."""

import asyncio
from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx

from app.jira import SYNTHETIC_ORIGIN
from app.pilot_maintenance import reset_pilot
from test_jira import SyntheticJira


class ResetDatabase:
    """Models the pilot_reset_step and archive RPC contract from the pilot reset migration."""

    def __init__(self, org: UUID, archive: list[dict]):
        self.org = org
        self.phase = None
        self.lease = None
        self.archive = {row["request_id"]: {**row, "labeled": False, "checked": 0} for row in archive}
        self.clock = 0
        self.seed = {
            "id": str(uuid4()), "project_id": str(uuid4()), "organization_id": str(org), "title": "Fictional note",
            "content": "Fictional content.", "kind": "document", "owner": "Fictional owner", "source_format": "text",
            "published_at": datetime.now(timezone.utc).isoformat(), "version": 1, "revision": "c" * 64,
        }

    def next_night(self):
        self.phase = self.lease = None

    async def rpc(self, name, **args):
        if "p_org" in args:
            assert args["p_org"] == str(self.org)
        if name == "pilot_reset_step":
            step = args["p_step"]
            if step == "claim":
                if self.lease not in (None, args["p_lease"]) and self.phase is not None:
                    return {"phase": "busy"}
                self.lease, self.phase = args["p_lease"], self.phase or "draining"
            elif step == "release":
                self.lease = None
                return {"phase": self.phase}
            else:
                assert args["p_lease"] == self.lease
                self.phase = {("clear", "draining"): "cleared", ("rebuild", "cleared"): "rebuilding",
                              ("finish", "rebuilding"): None}[(step, self.phase)]
                if step == "finish":
                    self.lease = None
                    return {"phase": "done"}
            return {"phase": self.phase, "wait": 0, "seed": self.seed if self.phase == "rebuilding" else None}
        if name == "record_knowledge_index_job":
            return True
        assert args["p_lease"] == self.lease and self.phase in ("cleared", "rebuilding")
        if name == "pilot_jira_archive_jobs":
            pending = [row for row in self.archive.values() if not row["labeled"]]
            pending.sort(key=lambda row: row["checked"])
            return [{key: row[key] for key in ("request_id", "mode", "origin", "project_key", "issue_type_id", "issue_id")}
                    for row in pending[:12]]
        if name == "record_pilot_jira_archive":
            row = self.archive[args["p_request"]]
            self.clock += 1
            row["checked"], row["labeled"] = self.clock, args["p_labeled"]
            return True
        raise AssertionError(name)


class EmptySearch:
    profile = "a" * 64

    async def _search(self, _provider, action, _data):
        assert action == "search"
        return {"value": []}

    async def index_source(self, _provider, _source):
        return None


class RejectingJira(SyntheticJira):
    def __init__(self):
        super().__init__()
        self.revoked: set[str] = set()

    def request(self, request):
        if any(request.url.path.endswith(f"/{issue_id}") for issue_id in self.revoked):
            self.requests.append(request)
            return httpx.Response(401)
        return super().request(request)


def test_failed_jira_labels_stay_pending_and_never_pause_the_reset():
    org = uuid4()
    jira_backend = RejectingJira()
    names = ("healthy", "deleted", "revoked", "unlabeled")
    receipts = {name: str(uuid4()) for name in names}
    rows = []
    for n, name in enumerate(names, start=1):
        issue_id = str(jira_backend.issue_id_base + n)
        jira_backend.issues[f"mastermind-{receipts[name]}"] = {"id": issue_id, "key": f"PILOT-{n}", "fields": {
            "project": {"key": "PILOT"}, "issuetype": {"id": "10001"}, "labels": [f"mastermind-{receipts[name]}"],
            "status": {"statusCategory": {"key": "new"}},
        }}
        rows.append({"request_id": receipts[name], "mode": "synthetic", "origin": SYNTHETIC_ORIGIN,
                     "project_key": "PILOT", "issue_type_id": "10001", "issue_id": issue_id})
    # The owner deletes one issue (404), revokes access to another (401) and strips the receipt label from a third.
    del jira_backend.issues[f"mastermind-{receipts['deleted']}"]
    jira_backend.revoked.add(rows[2]["issue_id"])
    jira_backend.issues[f"mastermind-{receipts['unlabeled']}"]["fields"]["labels"] = []
    database = ResetDatabase(org, rows)

    async def nights():
        async with httpx.AsyncClient(transport=jira_backend.transport(), auth=("fixture", "fictional")) as client:
            jira = jira_backend.adapter(client, project_key="PILOT")
            first = await reset_pilot(database, None, EmptySearch(), org, jira)
            assert first == {"phase": "done", "search_entries_removed": 0, "jira_labeled": 1, "jira_pending": 3}
            assert database.phase is None and database.lease is None
            healthy = jira_backend.issues[f"mastermind-{receipts['healthy']}"]["fields"]["labels"]
            assert "mastermind-pilot-reset" in healthy
            assert {name for name in names if database.archive[receipts[name]]["labeled"]} == {"healthy"}

            # Once the owner restores access, the next nightly reset retries only the pending label.
            jira_backend.revoked.clear()
            database.next_night()
            second = await reset_pilot(database, None, EmptySearch(), org, jira)
            assert second == {"phase": "done", "search_entries_removed": 0, "jira_labeled": 1, "jira_pending": 2}
            assert {name for name in names if database.archive[receipts[name]]["labeled"]} == {"healthy", "revoked"}
            assert database.phase is None

    asyncio.run(nights())
