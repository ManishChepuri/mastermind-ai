"""Wake the separate scale-to-zero pilot worker when the API queues work for it.

The API holds only the wake-up token, never the worker's database, Search-write or Jira credentials.
"""

import asyncio
import os

import httpx

from .supabase import trusted_origin

# While the API is awake for a visitor, it wakes the worker again for retries and status checks due this soon.
FOLLOW_UP_HORIZON = 20 * 60
# Spaces follow-ups so work that stays due cannot keep the worker busy in a loop.
FOLLOW_UP_MIN = 15
# Failed wake-ups are retried with doubling waits this many times before waiting for the next trigger.
FAILED_RETRIES = 3


class WorkerWake:
    def __init__(self, origin: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self.url = f"{trusted_origin(origin, allow_loopback=True)}/v1/wake"
        if len(token) < 32:
            raise ValueError("The worker wake-up token is too short")
        self.token = token
        self.transport = transport
        self.task: asyncio.Task | None = None
        self.again = asyncio.Event()
        self.failures = 0

    def request(self) -> None:
        """Start a wake-up without delaying the caller; one more follows if work is queued during it."""
        self.failures = 0
        self.again.set()
        if self.task is None or self.task.done():
            self.task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while True:
            self.again.clear()
            delay = await self._wake()
            if delay is not None:
                try:
                    await asyncio.wait_for(self.again.wait(), delay)
                except TimeoutError:
                    pass
            elif not self.again.is_set():
                return

    async def _wake(self) -> float | None:
        """Wake the worker and return how long to wait before waking it again, or None when nothing is due soon."""
        try:
            # The worker answers when its drain finishes, which keeps its replica running until then.
            async with httpx.AsyncClient(timeout=httpx.Timeout(240, connect=30), follow_redirects=False,
                                         trust_env=False, transport=self.transport) as client:
                response = await client.post(self.url, headers={"Authorization": f"Bearer {self.token}"},
                                             json={"nightly": False})
            response.raise_for_status()
            due = response.json()["next_in"]
            if due is not None and (not isinstance(due, int) or isinstance(due, bool) or due < 0):
                raise ValueError("Invalid worker schedule")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            # A failed drain leaves its work queued, so retry a few times; after that the next write, API start or nightly run does.
            self.failures += 1
            return FOLLOW_UP_MIN * 2 ** (self.failures - 1) if self.failures <= FAILED_RETRIES else None
        self.failures = 0
        if due is None or due > FOLLOW_UP_HORIZON:
            return None
        return max(due, FOLLOW_UP_MIN)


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
