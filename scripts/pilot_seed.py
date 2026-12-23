#!/usr/bin/env python3
"""Bootstrap one fictional workspace in an empty, dedicated local Supabase stack."""

import argparse
import json
import os
import re
import secrets
import subprocess
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import httpx


COMPANY = "Northstar Clearing (fictional)"
FRAUD = "Fraud Scoring Service"
DRAFT = "Fraud Scoring Lab Draft"
UNRELATED = "Settlement Reconciliation"
PLATFORM = "Infrastructure Platform"
SOURCE = "Environment tiers & release path"
PASSAGE = ("We need separate test and production environments so engineers can validate changes with "
           "fictional transactions before releasing to the production service.")


def seed(db: httpx.Client, enable_platform: Callable[[str], None]) -> dict:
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
        "platform": ("Taylor Singh", "platform"),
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
    teams = {kind: str(uuid4()) for kind in ("fraud", "security", "platform", "settlement")}
    route, platform_route, source = (str(uuid4()) for _ in range(3))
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
            ("fraud", "Fraud Engineering"), ("security", "Security Architecture"),
            ("platform", PLATFORM), ("settlement", "Settlement Operations"),
        )
    ])
    insert("team_members", [
        {"organization_id": org, "team_id": teams[team], "user_id": users[role], "can_approve": role == "jordan"}
        for role, (_, team) in people.items()
    ])
    insert("project_request_routes", [
        {"id": route_id, "organization_id": org, "project_id": projects["shared"],
         "sending_team_id": teams["fraud"], "receiving_team_id": teams[destination], "shared_context": FRAUD,
         "topic": topic, "selected": True, "automatic_handoff": False}
        for route_id, destination, topic in ((route, "security", "restricted_data"), (platform_route, "platform", None))
    ])
    enable_platform(platform_route)
    # Do not preload any reply, approval, or evidence that answers the gap question.
    insert("project_documents", {"id": source, "project_id": projects["shared"], "title": SOURCE, "content": PASSAGE})
    return {"accounts": accounts, "projects": projects, "route": route, "platform_route": platform_route, "source": source}


def loopback_origin(value: str) -> httpx.URL:
    url = httpx.URL(value)
    if (url.scheme != "http" or url.host != "127.0.0.1" or url.port is None or url.userinfo
            or url.path != "/" or url.query or url.fragment):
        raise ValueError("SUPABASE_URL must be an HTTP 127.0.0.1 origin with an explicit local port.")
    return url


def read_env(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def platform_bootstrap(compose_file: Path, env_file: Path, port: int) -> Callable[[str], None]:
    project = read_env(env_file)["COMPOSE_PROJECT_NAME"]
    if not re.fullmatch(r"mm-pilot-[0-9a-f]{10}", project):
        raise ValueError("Expected the project name generated by pilot_env.py.")
    cmd = ["docker", "compose", "--project-name", project, "--env-file", str(env_file), "-f", str(compose_file)]

    def run(args, statement=None):
        result = subprocess.run([*cmd, *args], input=statement, text=True, capture_output=True, timeout=30)
        if result.returncode:
            raise RuntimeError(f"The dedicated Compose {args[0]} command failed; check the task-owned stack.")
        return result.stdout.strip()

    if run(["port", "gateway", "8080"]) != f"127.0.0.1:{port}":
        raise ValueError("The dedicated Compose gateway is not on the expected local port.")
    psql = ["exec", "-T", "db", "psql", "-X", "--username", "postgres", "--dbname", "postgres", "--set=ON_ERROR_STOP=1"]
    if run([*psql, "-At"], "select to_regclass('mastermind_private.infrastructure_routes');\n") != "mastermind_private.infrastructure_routes":
        raise RuntimeError("The dedicated Compose stack is missing the Platform intake migration.")

    def enable(route_id: str):
        # The private table has no Data API write grants, including for service_role.
        run([*psql, f"--set=route_id={route_id}"],
            "insert into mastermind_private.infrastructure_routes (route_id) values (:'route_id'::uuid);\n")

    return enable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-dedicated-local-stack", required=True, action="store_true")
    parser.add_argument("--compose-file", type=Path, default=Path(__file__).resolve().parents[1] / "pilot/compose.yaml",
                        help="Compose file used to start this dedicated stack")
    parser.add_argument("--output", required=True, type=Path, help="New credentials file next to the private pilot.env")
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    target = options.output.resolve()
    if target.is_relative_to(root) or not target.parent.is_dir() or target.parent.stat().st_mode & 0o077:
        parser.error("Use an owner-only directory outside the checkout.")
    try:
        env_file = target.parent / "pilot.env"
        settings = read_env(env_file)
        base = loopback_origin(settings["SUPABASE_URL"])
        assert base.port is not None
        service = settings["SUPABASE_SERVICE_ROLE_KEY"]
        enable_platform = platform_bootstrap(options.compose_file.resolve(), env_file, base.port)
        # Reserve a new owner-only file before mutating Auth or Postgres. Never print credentials.
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
            with httpx.Client(base_url=base, trust_env=False, timeout=20,
                              headers={"apikey": service, "Authorization": f"Bearer {service}"}) as db:
                json.dump({"supabase_url": str(base).rstrip("/"), **seed(db, enable_platform)}, output, indent=2)
                output.write("\n")
    except (KeyError, ValueError, OSError, RuntimeError, httpx.HTTPError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Pilot seed failed: {exc}. For partial state, reset only the dedicated pilot stack.\n")
    print("Seeded one fictional workspace, six separate accounts, and the Security and Platform routes. No Jira mapping was added.")


if __name__ == "__main__":
    main()
