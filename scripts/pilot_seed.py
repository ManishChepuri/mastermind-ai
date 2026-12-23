#!/usr/bin/env python3
"""Bootstrap one fictional workspace in an empty, dedicated local Supabase stack."""

import argparse
import json
import os
import secrets
from pathlib import Path
from uuid import uuid4

import httpx


COMPANY = "Northstar Clearing (fictional)"
FRAUD = "Fraud Scoring Service"
DRAFT = "Fraud Scoring Lab Draft"
UNRELATED = "Settlement Reconciliation"
SOURCE = "Environment tiers & release path"
PASSAGE = ("We need separate test and production environments so engineers can validate changes with "
           "fictional transactions before releasing to the production service.")


def seed(db: httpx.Client) -> dict:
    def checked(method, path, **kwargs):
        response = db.request(method, path, **kwargs)
        if not response.is_success:
            raise RuntimeError(f"{method} {path}: HTTP {response.status_code}")
        return response

    def insert(table, rows):
        checked("POST", f"/rest/v1/{table}", json=rows)

    if (checked("GET", "/auth/v1/admin/users?per_page=1").json()["users"]
            or checked("GET", "/rest/v1/organizations?select=id&limit=1").json()):
        raise RuntimeError("Use an empty, dedicated stack. This command never modifies an existing workspace.")

    people = {
        "alex": ("Alex Chen", "fraud"),
        "priya": ("Priya Shah", "fraud"),
        "jordan": ("Jordan Lee", "security"),
        "responder": ("Morgan Reed", "security"),
        "outsider": ("Casey Brooks", "settlement"),
    }
    run = secrets.token_hex(6)
    accounts, users = {}, {}
    for role, (name, _) in people.items():
        login = {"email": f"{role}.{run}@northstar-clearing.test", "password": secrets.token_urlsafe(32)}
        users[role] = checked("POST", "/auth/v1/admin/users", json={
            **login, "email_confirm": True, "user_metadata": {"full_name": name},
        }).json()["id"]
        accounts[role] = login

    org = str(uuid4())
    projects = {kind: str(uuid4()) for kind in ("shared", "draft", "unrelated")}
    teams = {kind: str(uuid4()) for kind in ("fraud", "security", "settlement")}
    route, source = str(uuid4()), str(uuid4())
    insert("organizations", {"id": org, "name": COMPANY})
    insert("organization_members", [
        {"organization_id": org, "user_id": user, "role": "member"} for user in users.values()
    ])
    insert("projects", [
        {"id": projects[kind], "organization_id": org, "name": name, "creator_id": users[creator],
         "visibility": visibility, "external_reference": ref}
        for kind, name, creator, visibility, ref in (
            ("shared", FRAUD, "alex", "shared", "NORTH-FRAUD"),
            ("draft", DRAFT, "alex", "private", None),
            ("unrelated", UNRELATED, "outsider", "shared", "NORTH-SETTLE"),
        )
    ])
    insert("project_members", {"organization_id": org, "project_id": projects["shared"], "user_id": users["priya"]})
    insert("teams", [
        {"id": teams[kind], "organization_id": org, "name": name} for kind, name in (
            ("fraud", "Fraud Engineering"), ("security", "Security Architecture"), ("settlement", "Settlement Operations"),
        )
    ])
    insert("team_members", [
        {"organization_id": org, "team_id": teams[team], "user_id": users[role], "can_approve": role == "jordan"}
        for role, (_, team) in people.items()
    ])
    insert("project_request_routes", {"id": route, "organization_id": org, "project_id": projects["shared"],
        "sending_team_id": teams["fraud"], "receiving_team_id": teams["security"], "shared_context": FRAUD,
        "topic": "restricted_data", "selected": True, "automatic_handoff": False})
    # Do not preload any reply, approval, or evidence that answers the gap question.
    insert("project_documents", {"id": source, "project_id": projects["shared"], "title": SOURCE, "content": PASSAGE})
    return {"accounts": accounts, "projects": projects, "route": route, "source": source}


def loopback_origin(value: str) -> httpx.URL:
    url = httpx.URL(value)
    if (url.scheme != "http" or url.host != "127.0.0.1" or url.port is None or url.userinfo
            or url.path != "/" or url.query or url.fragment):
        raise ValueError("SUPABASE_URL must be an HTTP 127.0.0.1 origin with an explicit local port.")
    return url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-dedicated-local-stack", required=True, action="store_true")
    parser.add_argument("--output", required=True, type=Path, help="New private credentials file outside the checkout")
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = options.output.resolve()
    if target.is_relative_to(root):
        parser.error("Put the credentials file outside the checkout.")
    try:
        base = loopback_origin(os.environ["SUPABASE_URL"])
        service = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
        # Reserve a new owner-only file before mutating Auth or Postgres. Never print credentials.
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
            with httpx.Client(base_url=base, trust_env=False, timeout=10,
                              headers={"apikey": service, "Authorization": f"Bearer {service}"}) as db:
                json.dump({"supabase_url": str(base).rstrip("/"), **seed(db)}, output, indent=2)
                output.write("\n")
    except (KeyError, ValueError, OSError, RuntimeError, httpx.HTTPError) as exc:
        parser.exit(1, f"Pilot seed failed: {exc}. For partial state, reset only the dedicated pilot stack.\n")
    print("Created one fictional workspace and five separate accounts; credentials are in the private output file.")


if __name__ == "__main__":
    main()
