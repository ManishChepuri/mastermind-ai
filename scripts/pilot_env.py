#!/usr/bin/env python3
"""Create an owner-only environment file for the loopback-only Compose pilot."""

import argparse
import base64
import hmac
import json
import os
import secrets
import time
from pathlib import Path


def local_jwt(secret: str, role: str) -> str:
    """Issue a short-lived Supabase legacy API key for this disposable local stack only."""
    def encode(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")

    header = encode(b'{"alg":"HS256","typ":"JWT"}')
    payload = encode(json.dumps({"role": role, "exp": int(time.time()) + 7 * 24 * 3600}).encode())
    body = f"{header}.{payload}"
    return f"{body}.{encode(hmac.digest(secret.encode(), body.encode(), 'sha256'))}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Existing private directory outside the checkout")
    parser.add_argument("--port-base", type=int, required=True, help="Three free consecutive ports for Supabase, FastAPI and Next")
    args = parser.parse_args()
    directory = args.directory.resolve()
    if (not directory.is_dir() or directory.is_relative_to(Path(__file__).resolve().parents[1])
            or directory.stat().st_mode & 0o077):
        parser.error("Use an existing owner-only directory outside the checkout.")
    if not 1024 <= args.port_base <= 65533:
        parser.error("Choose a base port from 1024 to 65533.")
    secret = secrets.token_hex(32)
    settings = {
        "COMPOSE_PROJECT_NAME": f"mm-pilot-{secrets.token_hex(5)}",
        "PILOT_DB_PASSWORD": secrets.token_hex(24),
        "PILOT_AUTH_PASSWORD": secrets.token_hex(24),
        "PILOT_REST_PASSWORD": secrets.token_hex(24),
        "PILOT_JWT_SECRET": secret,
        "PILOT_SUPABASE_PORT": args.port_base,
        "PILOT_API_PORT": args.port_base + 1,
        "PILOT_WEB_PORT": args.port_base + 2,
        "SUPABASE_URL": f"http://127.0.0.1:{args.port_base}",
        "SUPABASE_PUBLISHABLE_KEY": local_jwt(secret, "anon"),
        "SUPABASE_SERVICE_ROLE_KEY": local_jwt(secret, "service_role"),
    }
    target = directory / "pilot.env"
    try:
        with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            for name, value in settings.items():
                stream.write(f"{name}={value}\n")
    except FileExistsError:
        parser.error("pilot.env already exists; use a new private directory for a fresh stack.")
    print("Generated private local pilot configuration; no credentials were printed.")


if __name__ == "__main__":
    main()
