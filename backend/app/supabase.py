"""Verify identities with Supabase Auth and scope every data request with the user token."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import httpx
from fastapi import Request


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str, retry: bool = False):
        self.status, self.code, self.message, self.retry = status, code, message, retry


def unauthorized():
    return ServiceError(401, "unauthorized", "A valid sign-in is required.")


def unavailable():
    return ServiceError(503, "dependency_unavailable", "The project service is unavailable.", True)


def check_pilot_admission(response: httpx.Response) -> None:
    if response.status_code not in (429, 503):
        return
    try:
        code = response.json().get("message")
    except (ValueError, AttributeError):
        return
    if response.status_code == 429 and code == "pilot_daily_limit":
        raise ServiceError(429, code, "This action has reached its daily pilot limit (UTC).")
    if response.status_code == 503 and code == "pilot_reset":
        raise ServiceError(503, code, "The fictional pilot is resetting. Try again shortly.", True)


def trusted_origin(value: str, *, allow_loopback: bool = False) -> str:
    url = httpx.URL(value)
    if (not url.host or url.userinfo or url.fragment or url.query or url.path not in ("", "/")
            or (url.scheme != "https" and not (allow_loopback and url.scheme == "http"
                and url.host in ("127.0.0.1", "::1")))):
        raise ValueError("Invalid service origin")
    return str(url).rstrip("/")


@dataclass(frozen=True)
class SupabaseSession:
    client: httpx.AsyncClient
    origin: str
    headers: dict[str, str]
    subject: UUID

    async def rows(self, table: str, **params) -> list[dict]:
        response = await self.client.get(f"{self.origin}/rest/v1/{table}", headers=self.headers, params=params)
        if response.status_code in (401, 403):
            raise unauthorized()
        if response.status_code != 200:
            raise unavailable()
        rows = response.json()
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("Invalid Supabase row response")
        return rows

    async def rpc(self, function: str, **params):
        response = await self.client.post(f"{self.origin}/rest/v1/rpc/{function}", headers=self.headers, json=params)
        if response.status_code == 401:
            raise unauthorized()
        if response.status_code == 403:
            raise ServiceError(404, "not_found", "Project not found.")
        check_pilot_admission(response)
        if response.status_code != 200:
            raise unavailable()
        return response.json()

    async def ingest(self, project_id: UUID, title: str, content: str, source_format: str, is_policy: bool) -> dict:
        response = await self.client.post(
            f"{self.origin}/rest/v1/project_documents",
            headers={**self.headers, "Prefer": "return=representation"},
            json={"project_id": str(project_id), "title": title, "content": content,
                  "source_format": source_format, "is_policy": is_policy},
        )
        if response.status_code == 401:
            raise unauthorized()
        if response.status_code == 403:
            raise ServiceError(403, "forbidden", "Only the project creator can ingest a document.")
        if response.status_code == 409 and response.json().get("code") == "23505":
            raise ServiceError(409, "document_exists", "The project already has this document.")
        check_pilot_admission(response)
        if response.status_code != 201:
            raise unavailable()
        [row] = response.json()
        return row


@asynccontextmanager
async def verified_session(request: Request) -> AsyncIterator[SupabaseSession]:
    parts = request.headers.get("authorization", "").split()
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].isascii():
        raise unauthorized()
    key = os.environ.get("SUPABASE_PUBLISHABLE_KEY", "")
    if not key or key.startswith("sb_secret_") or key == os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        raise unavailable()
    try:
        origin = trusted_origin(os.environ.get("SUPABASE_URL", ""), allow_loopback=True)
        headers = {"apikey": key, "Authorization": f"Bearer {parts[1]}"}
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            identity = await client.get(f"{origin}/auth/v1/user", headers=headers)
            if identity.status_code in (401, 403):
                raise unauthorized()
            if identity.status_code != 200:
                raise unavailable()
            subject = UUID(identity.json()["id"])
            yield SupabaseSession(client, origin, headers, subject)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError, AttributeError):
        raise unavailable() from None
