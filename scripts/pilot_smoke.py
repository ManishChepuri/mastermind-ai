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

from pilot_seed import DRAFT, FRAUD, PASSAGE, SOURCE, UNRELATED, loopback_origin


ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "backend"
GAP = "What access does our VM need to read restricted transaction data?"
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
    environment = dict(line.split("=", 1) for line in (stack / "pilot.env").read_text().splitlines())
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


def api_checks(client, api, web, supabase, key, pilot):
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
    check(client.get(f"{api}/v1/me/projects").status_code == 401, "FastAPI accepted an anonymous project read.")

    actors = {}
    for role, expected in (("alex", {FRAUD, DRAFT}), ("priya", {FRAUD}), ("jordan", set()), ("outsider", {UNRELATED})):
        sign_in = client.post(f"{supabase}/auth/v1/token", params={"grant_type": "password"},
                              headers={"apikey": key}, json=pilot["accounts"][role])
        check(sign_in.status_code == 200, f"Supabase Auth did not sign in {role}.")
        actors[role] = {"Authorization": f"Bearer {sign_in.json()['access_token']}"}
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
    print("PASS exact-origin preflight, live/demo isolation, real Auth and project/source RLS", flush=True)
    return actors


def browser_journey(stage, role, web, pilot, env, log):
    data = {"origin": web, "login": pilot["accounts"][role] if stage == role else None, "shared": FRAUD,
            "privateDraft": DRAFT, "unrelated": UNRELATED, "citation": SOURCE, "passage": PASSAGE,
            "answerable": "Why do we need test and production environments?", "gap": GAP, "reply": REPLY}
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
                actors = api_checks(client, api, web, supabase, key, pilot)
                browser("alex", "alex")
                browser("jordan", "jordan")
            # The reply and receipts must come from Supabase, not from FastAPI process memory.
            with api_server():
                browser("alex-reload", "alex")
                browser("jordan-approve", "jordan")
                browser("priya", "priya")
                browser("outsider", "outsider")
                response = client.get(f"{api}/v1/projects/{pilot['projects']['shared']}/requests", headers=actors["alex"])
                check(response.status_code == 200, "Could not verify persisted request count.")
                requests = response.json()["requests"]
                check(len(requests) == 1, "Expected exactly one internal request.")
                path = f"{api}/v1/requests/{requests[0]['id']}"
                visible = client.get(path, headers=actors["alex"])
                check(visible.status_code == 200 and visible.json()["replies"][0]["body"] == REPLY,
                      "The persisted expert reply did not match.")
                check(client.get(path, headers=actors["outsider"]).status_code == 404,
                      "Outsider could read a protected handoff or reply.")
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
