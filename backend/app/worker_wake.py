"""Wake the separate scale-to-zero pilot worker when the API queues work for it.

The API holds only the wake-up token, never the worker's database, Search-write or Jira credentials.
"""

import asyncio
import os

import httpx

from .supabase import trusted_origin


class WorkerWake:
    def __init__(self, origin: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = f"{trusted_origin(origin, allow_loopback=True)}/v1/wake"
        if len(token) < 32:
            raise ValueError("The worker wake-up token is too short")
        self.token = token
        self.transport = transport
        self.task: asyncio.Task | None = None
        self.again = False

    def request(self) -> None:
        """Start a wake-up without delaying the caller; one more follows if work is queued during it."""
        if self.task is not None and not self.task.done():
            self.again = True
            return
        self.task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while True:
            self.again = False
            try:
                # The worker answers when its drain finishes, which keeps its replica running until then.
                async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=30), follow_redirects=False,
                                             trust_env=False, transport=self.transport) as client:
                    await client.post(self.url, headers={"Authorization": f"Bearer {self.token}"}, json={"nightly": False})
            except httpx.HTTPError:
                # The next queued write, API start or nightly run wakes the worker again.
                pass
            if not self.again:
                return


_configured: tuple[str, str] | None = None
_wake: WorkerWake | None = None


def worker_wake() -> WorkerWake | None:
    """Return the configured waker, or None when the worker runs on its own (local development and tests)."""
    global _configured, _wake
    settings = (os.getenv("MASTERMIND_WORKER_URL", ""), os.getenv("MASTERMIND_WORKER_WAKE_TOKEN", ""))
    if settings != _configured:
        _configured = settings
        _wake = WorkerWake(*settings) if settings[0] else None
    return _wake
