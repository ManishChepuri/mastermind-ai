#!/usr/bin/env python3
"""Build/start native Next and FastAPI, then run the seeded journey in fresh Chrome profiles."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx

from pilot_seed import DRAFT, FRAUD, PASSAGE, PLATFORM, SOURCE, UNRELATED, loopback_origin, read_env


ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "backend"
GAP = "What access does our VM need to read restricted transaction data?"
INFRA_PURPOSE = "Run synthetic scoring load tests before release"
PROJECTS_BY_ROLE = {"alex": {FRAUD, DRAFT}, "priya": {FRAUD}, "jordan": set(), "platform": set(), "outsider": {UNRELATED}}
REPLY = ("Use a managed identity scoped to the dataset, obtain Data Governance and Security Architecture approval, "
         "use a private network, and log access.")


def check(condition, description):
    if not condition:
        raise RuntimeError(description)


def wait_ready(process, client, url):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and process.poll() is None:
        try:
            if client.get(url).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Service did not become ready: {url}")


@contextmanager
def serve(command, cwd, env, log, client, url):
    with log.open("a") as stream, subprocess.Popen(command, cwd=cwd, env=env, stdout=stream,
                                                     stderr=subprocess.STDOUT) as process:
        try:
            wait_ready(process, client, url)
            yield
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def require_free(port):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))


def setup(stack):
    for source in (".env", ".env.local", ".env.production", ".env.production.local"):
        check(not (ROOT / source).exists(), f"Remove checkout-local {source} before running the isolated smoke.")
    environment = read_env(stack / "pilot.env")
    pilot = json.loads((stack / "accounts.json").read_text())
    supabase = str(loopback_origin(environment["SUPABASE_URL"])).rstrip("/")
    check(pilot["supabase_url"] == supabase, "Seed accounts are for a different Supabase origin.")
    key = environment["SUPABASE_PUBLISHABLE_KEY"]
    check(key and key != environment["SUPABASE_SERVICE_ROLE_KEY"], "Expected a separate public API key.")
    api_port, web_port = (int(environment[name]) for name in ("PILOT_API_PORT", "PILOT_WEB_PORT"))
    for port in (api_port, web_port):
        require_free(port)
    api, web = (f"http://127.0.0.1:{port}" for port in (api_port, web_port))
    # No inherited service-role, Azure, Jira, or Supabase control-plane credentials.
    base_env = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "LANG") if name in os.environ}
    web_env = {**base_env, "NEXT_TELEMETRY_DISABLED": "1", "NEXT_PUBLIC_MASTERMIND_MODE": "live",
               "NEXT_PUBLIC_MASTERMIND_API_URL": api, "NEXT_PUBLIC_SUPABASE_URL": supabase,
               "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY": key}
    api_env = {**base_env, "MASTERMIND_WEB_ORIGIN": web, "MASTERMIND_LIVE_RETRIEVAL_PROVIDER": "extractive",
               "SUPABASE_URL": supabase, "SUPABASE_PUBLISHABLE_KEY": key}
    return pilot, base_env, web_env, api_env, api_port, web_port, api, web, supabase, key


def auth_preflight(client, supabase, web, key, pilot):
    preflight = client.options(f"{supabase}/auth/v1/token", params={"grant_type": "password"}, headers={
        "Origin": web, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "apikey,authorization,content-type,x-client-info,x-supabase-api-version",
    })
    allowed_headers = {item.strip().lower() for item in preflight.headers.get("access-control-allow-headers", "").split(",")}
    check(preflight.is_success and preflight.headers.get("access-control-allow-origin") in ("*", web)
          and "apikey" in allowed_headers, "Local Auth does not allow the Supabase SDK's browser sign-in preflight.")
    actors = {}
    for role in PROJECTS_BY_ROLE:
        sign_in = client.post(f"{supabase}/auth/v1/token", params={"grant_type": "password"},
                              headers={"apikey": key}, json=pilot["accounts"][role])
        check(sign_in.status_code == 200, f"Supabase Auth did not sign in {role} (HTTP {sign_in.status_code}).")
        actors[role] = {"Authorization": f"Bearer {sign_in.json()['access_token']}"}
        identity = client.get(f"{supabase}/auth/v1/user", headers={**actors[role], "apikey": key})
        check(identity.status_code == 200, f"Supabase Auth could not read the new session for {role}.")
    print("PASS isolated Auth browser preflight, real sign-in and database-backed identity reads", flush=True)
    return actors


def api_checks(client, api, web, supabase, key, pilot, actors):
    methods = {"Access-Control-Request-Method": "POST",
               "Access-Control-Request-Headers": "authorization,content-type,idempotency-key"}
    allowed = client.options(f"{api}/v1/ask", headers={**methods, "Origin": web})
    denied = client.options(f"{api}/v1/ask", headers={**methods, "Origin": "https://unrelated.example"})
    check(allowed.status_code == 200 and allowed.headers.get("access-control-allow-origin") == web,
          "FastAPI must accept preflight from the exact pilot web origin.")
    check(denied.status_code == 400 and "access-control-allow-origin" not in denied.headers,
          "FastAPI must not grant CORS to a foreign origin.")
    for method in ("GET", "POST"):
        response = client.request(method, f"{web}/api/workspace")
        check(response.status_code == 404 and "set-cookie" not in response.headers,
              "Native live runtime must not open demo workspaces.")
    check(client.get(f"{web}/demo").status_code == 404, "Native live runtime must not serve the simulated visitor demo.")
    check(client.get(f"{api}/v1/me/projects").status_code == 401, "FastAPI accepted an anonymous project read.")

    for role, expected in PROJECTS_BY_ROLE.items():
        visible = client.get(f"{api}/v1/me/projects", headers=actors[role])
        check(visible.status_code == 200 and {p["name"] for p in visible.json()["projects"]} == expected,
              f"Incorrect project audience for {role}.")
    for endpoint in (f"projects/{pilot['projects']['shared']}", f"documents/{pilot['source']}"):
        response = client.get(f"{api}/v1/{endpoint}", headers=actors["outsider"])
        check(response.status_code == 404, "Outsider could read a protected project or source through FastAPI.")
    for table, record in (("projects", pilot["projects"]["shared"]), ("project_documents", pilot["source"])):
        direct = client.get(f"{supabase}/rest/v1/{table}", headers={**actors["outsider"], "apikey": key},
                            params={"id": f"eq.{record}"})
        check(direct.status_code == 200 and direct.json() == [], f"Direct PostgREST read exposed {table}.")
    print("PASS exact-origin preflight, live/demo isolation, and project/source RLS", flush=True)


def browser_journey(stage, role, web, pilot, env, log):
    data = {"origin": web, "login": pilot["accounts"][role] if stage == role else None, "shared": FRAUD,
            "privateDraft": DRAFT, "unrelated": UNRELATED, "citation": SOURCE, "passage": PASSAGE,
            "answerable": "Why do we need test and production environments?", "gap": GAP, "reply": REPLY,
            "securityRoute": pilot["route"], "platform": PLATFORM, "infraPurpose": INFRA_PURPOSE}
    script = (ROOT / "scripts/pilot_browser.mjs").read_text() + f"\nawait journey({json.dumps(stage)}, {json.dumps(data)});\n"
    result = subprocess.run(["chrome-devtools-axi", "run"], input=script, text=True,
                            env=env, capture_output=True, timeout=180)
    # Do not persist browser output: failed commands could echo fixture credentials.
    with log.open("a") as stream:
        stream.write(f"{stage}: exit={result.returncode}\n")
    if result.returncode != 0:
        # Surface only the controlled assertion label, never tool output or page data.
        diagnostic = result.stdout + "\n" + result.stderr
        reason = next((line.split("Timed out waiting for ", 1)[1] for line in diagnostic.splitlines()
                       if "Timed out waiting for " in line and len(line) < 140), None)
        raise RuntimeError(f"Browser stage failed: {stage}" + (f" (waiting for {reason})" if reason else ""))
    print(f"PASS browser stage: {stage}", flush=True)


def run(stack, proof):
    pilot, base_env, web_env, api_env, api_port, web_port, api, web, supabase, key = setup(stack)
    commands = {
        "build": ["npm", "run", "build:next"],
        "next": ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "127.0.0.1", "--port", str(web_port)],
        "api": [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port), "--no-access-log"],
    }
    with httpx.Client(timeout=20, trust_env=False) as client:
        actors = auth_preflight(client, supabase, web, key, pilot)
    with (proof / "next-build.log").open("x") as log:
        subprocess.run(commands["build"], cwd=ROOT, env=web_env, stdout=log, stderr=subprocess.STDOUT,
                       timeout=300, check=True)
    print("PASS native Next production build", flush=True)
    prefix = f"mm-pilot-{uuid4().hex[:12]}"
    browser_envs = {role: {**base_env, "CHROME_DEVTOOLS_AXI_SESSION": f"{prefix}-{role}",
                           "CHROME_DEVTOOLS_AXI_BRIDGE_TIMEOUT_MS": "120000",
                           "CHROME_DEVTOOLS_AXI_USER_DATA_DIR": str(proof / f"chrome-{role}")}
                    for role in ("alex", "jordan", "priya", "outsider")}
    if executable := os.getenv("CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH"):
        for env in browser_envs.values():
            env["CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH"] = executable
    used_browsers = set()

    def browser(stage, role):
        used_browsers.add(role)
        browser_journey(stage, role, web, pilot, browser_envs[role], proof / "browser.log")

    try:
        with httpx.Client(timeout=20, trust_env=False) as client, serve(commands["next"], ROOT, web_env,
                proof / "next-start.log", client, web):
            def api_server():
                return serve(commands["api"], API, api_env, proof / "fastapi.log", client, f"{api}/v1/health")

            with api_server():
                api_checks(client, api, web, supabase, key, pilot, actors)
                browser("alex", "alex")
                browser("jordan", "jordan")
            # The reply and receipts must come from Supabase, not from FastAPI process memory.
            with api_server():
                browser("alex-reload", "alex")
                browser("jordan-approve", "jordan")
                browser("alex-platform", "alex")
                browser("priya", "priya")
                browser("jordan-withdraw", "jordan")
                browser("outsider", "outsider")
                response = client.get(f"{api}/v1/projects/{pilot['projects']['shared']}/requests", headers=actors["alex"])
                check(response.status_code == 200, "Could not verify persisted request count.")
                requests = response.json()["requests"]
                by_kind = {item["kind"]: item for item in requests}
                check(len(requests) == 2 and set(by_kind) == {"infrastructure", "question"},
                      "Expected one internal question handoff and one Platform request.")
                check(all(item["jira_status"] == "not_connected" and item["jira_url"] is None for item in requests),
                      "The isolated pilot must not create Jira jobs or links.")
                question, intake = (f"{api}/v1/requests/{by_kind[kind]['id']}" for kind in ("question", "infrastructure"))
                visible = client.get(question, headers=actors["alex"])
                check(visible.status_code == 200 and visible.json()["replies"][0]["body"] == REPLY
                      and visible.json()["replies"][0]["approval_status"] == "withdrawn",
                      "The persisted expert reply or its withdrawn approval did not match.")
                received = client.get(intake, headers=actors["platform"])
                check(received.status_code == 200 and received.json()["receiving_team"] == PLATFORM
                      and received.json()["infrastructure"]["purpose"] == INFRA_PURPOSE
                      and not received.json()["can_approve"], "Platform could not read its reviewed intake receipt safely.")
                for path, roles in ((question, ("outsider", "platform")), (intake, ("outsider", "jordan"))):
                    for role in roles:
                        check(client.get(path, headers=actors[role]).status_code == 404,
                              f"Account {role} could read a protected request outside its team.")
    finally:
        for role in used_browsers:
            subprocess.run(["chrome-devtools-axi", "stop"], env=browser_envs[role], capture_output=True, timeout=20)
    print("PASS persisted handoff and reply after FastAPI restart; no hosted or paid provider was used.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack", type=Path, help="Private directory with pilot.env and accounts.json")
    options = parser.parse_args()
    stack = options.stack.resolve()
    if stack.is_relative_to(ROOT) or not stack.is_dir() or stack.stat().st_mode & 0o077:
        parser.error("Run with a private stack directory outside the checkout.")
    if not shutil.which("chrome-devtools-axi"):
        parser.error("Install chrome-devtools-axi and make it available on PATH.")
    proof = Path(tempfile.mkdtemp(prefix="native-smoke-", dir=stack))
    print(f"Local proof directory: {proof}", flush=True)
    try:
        run(stack, proof)
    except httpx.HTTPError as exc:
        parser.exit(1, f"Pilot smoke could not reach a local service: {type(exc).__name__}\n")
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Pilot smoke failed: {exc}\n")


if __name__ == "__main__":
    main()
