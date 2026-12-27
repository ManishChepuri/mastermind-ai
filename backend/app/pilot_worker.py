"""Wake-on-request pilot maintenance worker.

Runs in its own scale-to-zero Container App with the worker credentials, never in the public FastAPI app.
A wake-up resumes or runs the nightly reset when due, then drains index and Jira work and returns.
Holding the wake-up request open keeps the replica running until the work is done.
"""

import asyncio
import hmac
import json
import os
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from .pilot_maintenance import TRANSIENT, maintenance, wake

# Stays below the 240-second Container Apps ingress timeout, so every caller receives the result.
WAKE_TIMEOUT = 225

app = FastAPI(title="MasterMind pilot worker", docs_url=None, redoc_url=None, openapi_url=None)


class Wake(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    nightly: bool = False


class Drains:
    """Runs one drain at a time. A wake-up already covered by a drain that started after it arrived returns that result."""

    def __init__(self, drain=None):
        self.lock = asyncio.Lock()
        self.requested = self.started = 0
        self.last: dict | None = None
        self.drain = drain or self._drain

    @staticmethod
    async def _drain(nightly: bool, now: datetime) -> dict:
        async with asyncio.timeout(WAKE_TIMEOUT), maintenance() as pilot:
            return await wake(pilot, nightly=nightly, now=now)

    async def run(self, nightly: bool, now: datetime) -> dict:
        self.requested += 1
        ticket = self.requested
        async with self.lock:
            if not nightly and self.last is not None and self.started >= ticket:
                return self.last
            self.started, self.last = self.requested, None
            self.last = await self.drain(nightly, now)
            return self.last


drains = Drains()


def authorized(header: str | None) -> bool:
    token = os.environ.get("MASTERMIND_WORKER_WAKE_TOKEN", "")
    # A missing or weak token rejects every wake-up rather than accepting anyone.
    if len(token) < 32 or header is None:
        return False
    return hmac.compare_digest(header.encode(), f"Bearer {token}".encode())


def problem(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code}}, headers={"Cache-Control": "no-store"})


@app.get("/healthz")
async def health():
    return {"status": "ok"}


@app.post("/v1/wake")
async def wake_up(request: Request):
    arrived = datetime.now(UTC)
    if not authorized(request.headers.get("authorization")):
        return problem(401, "unauthorized")
    try:
        body = Wake.model_validate(json.loads(await request.body() or b"{}"))
    except (ValueError, ValidationError):
        return problem(422, "invalid_request")
    try:
        report = await drains.run(body.nightly, arrived)
    except (KeyError, *TRANSIENT):
        # Provider and SQL exceptions can contain private content or credential details; the next wake-up retries.
        return problem(503, "maintenance_incomplete")
    return JSONResponse(content=report, headers={"Cache-Control": "no-store"})
