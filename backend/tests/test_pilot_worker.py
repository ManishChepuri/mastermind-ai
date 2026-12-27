"""Scale-to-zero worker wake-ups: authorization, coalescing and the API's wake-up triggers. No cloud calls."""

import asyncio
import time
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app import pilot_worker, worker_wake
from app.main import app as api
from app.pilot_worker import Drains, app as worker
from app.worker_wake import WorkerWake

TOKEN = "t" * 43


def test_wake_up_requires_the_exact_token_and_never_echoes_failures(monkeypatch):
    calls = []

    async def drain(nightly, now):
        calls.append(nightly)
        if len(calls) == 2:
            raise httpx.ConnectError("private provider detail")
        return {"reset": None, "passes": 1, "next_in": None}

    monkeypatch.setattr(pilot_worker, "drains", Drains(drain))
    client = TestClient(worker)
    assert client.get("/healthz").json() == {"status": "ok"}
    monkeypatch.setenv("MASTERMIND_WORKER_WAKE_TOKEN", "short")
    assert client.post("/v1/wake", headers={"Authorization": "Bearer short"}).status_code == 401
    monkeypatch.setenv("MASTERMIND_WORKER_WAKE_TOKEN", TOKEN)
    for header in ({}, {"Authorization": TOKEN}, {"Authorization": f"Bearer {TOKEN}x"}, {"Authorization": "Bearer " + "u" * 43}):
        assert client.post("/v1/wake", headers=header, json={"nightly": True}).status_code == 401
    assert calls == []
    good = {"Authorization": f"Bearer {TOKEN}"}
    assert client.post("/v1/wake", headers=good, json={"nightly": "yes"}).status_code == 422
    assert client.post("/v1/wake", headers=good, json={"nightly": False, "extra": 1}).status_code == 422
    ok = client.post("/v1/wake", headers=good)
    assert ok.status_code == 200 and ok.json() == {"reset": None, "passes": 1, "next_in": None}
    failed = client.post("/v1/wake", headers=good, json={"nightly": True})
    assert failed.status_code == 503 and failed.json() == {"error": {"code": "maintenance_incomplete"}}
    assert "private" not in failed.text
    assert calls == [False, True]


def test_concurrent_wake_ups_share_a_drain_that_started_after_them_but_nightly_always_runs():
    async def scenario():
        started, release, runs = asyncio.Event(), asyncio.Event(), []

        async def drain(nightly, now):
            runs.append(nightly)
            if len(runs) == 1:
                started.set()
                await release.wait()
            return {"run": len(runs)}

        drains = Drains(drain)
        now = datetime.now(UTC)
        first = asyncio.create_task(drains.run(False, now))
        await started.wait()
        # These arrive while the first drain may already have missed their work, so one more drain covers them all.
        waiting = [asyncio.create_task(drains.run(False, now)) for _ in range(3)]
        nightly = asyncio.create_task(drains.run(True, now))
        await asyncio.sleep(0)
        release.set()
        results = [await first, *[await task for task in waiting], await nightly]
        assert results[0] == {"run": 1}
        assert results[1:4] == [{"run": 2}] * 3
        assert results[4] == {"run": 3}
        assert runs == [False, False, True]

    asyncio.run(scenario())


def test_api_wake_ups_never_wait_and_coalesce_into_one_follow_up():
    async def scenario():
        seen, gate = [], asyncio.Event()

        async def handler(request):
            seen.append((request.url, request.headers["authorization"], request.content))
            await gate.wait()
            return httpx.Response(200, json={"reset": None, "passes": 1, "next_in": None})

        wake = WorkerWake("https://worker.example", TOKEN, transport=httpx.MockTransport(handler))
        # Requests made before the wake-up is sent are covered by it.
        wake.request()
        wake.request()
        await asyncio.sleep(0.05)
        assert len(seen) == 1
        # Requests made while it is in flight share one follow-up.
        for _ in range(3):
            wake.request()
        await asyncio.sleep(0.05)
        assert len(seen) == 1
        gate.set()
        await wake.task
        assert [str(url) for url, _, _ in seen] == ["https://worker.example/v1/wake"] * 2
        assert {auth for _, auth, _ in seen} == {f"Bearer {TOKEN}"}
        assert {body for _, _, body in seen} == {b'{"nightly":false}'}

    asyncio.run(scenario())
    with pytest.raises(ValueError):
        WorkerWake("http://worker.example", TOKEN)
    with pytest.raises(ValueError):
        WorkerWake("https://worker.example", "short")


def test_a_nightly_wake_up_is_judged_by_its_arrival_not_by_when_its_drain_starts(monkeypatch):
    async def scenario():
        release, seen = asyncio.Event(), []

        async def drain(nightly, now):
            seen.append((nightly, now, datetime.now(UTC)))
            if not nightly:
                await release.wait()
            return {"reset": None, "passes": 1, "next_in": None}

        monkeypatch.setattr(pilot_worker, "drains", Drains(drain))
        monkeypatch.setenv("MASTERMIND_WORKER_WAKE_TOKEN", TOKEN)
        good = {"Authorization": f"Bearer {TOKEN}"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=worker), base_url="https://worker.example") as client:
            busy = asyncio.create_task(client.post("/v1/wake", headers=good))
            while not seen:
                await asyncio.sleep(0.01)
            arrived = datetime.now(UTC)
            nightly = asyncio.create_task(client.post("/v1/wake", headers=good, json={"nightly": True}))
            await asyncio.sleep(0.2)
            release.set()
            assert (await busy).status_code == 200 and (await nightly).status_code == 200
        _, now, started = seen[1]
        # The nightly drain waited behind the first one, but the reset window is checked at its arrival time.
        assert arrived <= now and (started - now).total_seconds() >= 0.2

    asyncio.run(scenario())


def test_the_api_wakes_the_worker_again_when_a_requeued_retry_falls_due(monkeypatch):
    monkeypatch.setattr(worker_wake, "FOLLOW_UP_MIN", 0.2)

    async def scenario():
        replies, sent = [{"next_in": 0}, {"next_in": None}], []

        async def handler(request):
            sent.append(time.monotonic())
            return httpx.Response(200, json={"reset": None, "passes": 1, **replies.pop(0)})

        wake = WorkerWake("https://worker.example", TOKEN, transport=httpx.MockTransport(handler))
        wake.request()
        await asyncio.wait_for(wake.task, 5)
        # The retry was due at once, but follow-ups stay spaced, and nothing further is due afterwards.
        assert len(sent) == 2 and sent[1] - sent[0] >= 0.2

    asyncio.run(scenario())


def test_a_write_during_a_follow_up_wait_wakes_the_worker_at_once_and_distant_work_waits_for_the_next_trigger():
    async def scenario():
        replies, sent = [{"next_in": 600}, {"next_in": 20 * 60 + 1}], []

        async def handler(request):
            sent.append(request)
            return httpx.Response(200, json=replies.pop(0))

        wake = WorkerWake("https://worker.example", TOKEN, transport=httpx.MockTransport(handler))
        wake.request()
        while not sent:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert not wake.task.done()
        wake.request()
        # Work due beyond the 20-minute visit horizon does not keep the API waking the worker.
        await asyncio.wait_for(wake.task, 5)
        assert len(sent) == 2

    asyncio.run(scenario())


def test_a_failed_wake_up_is_retried_until_the_worker_answers_and_then_gives_up(monkeypatch):
    monkeypatch.setattr(worker_wake, "FOLLOW_UP_MIN", 0.02)

    async def scenario(answers, chains=1):
        sent = []

        async def handler(request):
            sent.append(request)
            answer = answers[min(len(sent), len(answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer

        wake = WorkerWake("https://worker.example", TOKEN, transport=httpx.MockTransport(handler))
        counts = []
        for _ in range(chains):
            wake.request()
            await asyncio.wait_for(wake.task, 5)
            counts.append(len(sent) - sum(counts))
        return counts

    # A drain that hit a transient error, then a cold-start connection failure, still leaves its requeued work to a retry.
    recovered = [httpx.Response(503, json={"error": {"code": "maintenance_incomplete"}}), httpx.ConnectError("starting"),
                 httpx.Response(200, json={"reset": None, "passes": 1, "next_in": None})]
    assert asyncio.run(scenario(recovered)) == [3]
    # A worker that keeps failing stops being retried after three attempts, until the next write or API start,
    # and that later wake-up gets its own three retries.
    assert asyncio.run(scenario([httpx.Response(503, json={})], chains=2)) == [1 + worker_wake.FAILED_RETRIES] * 2


def test_a_write_that_joins_a_failing_chain_still_gets_every_retry(monkeypatch):
    monkeypatch.setattr(worker_wake, "FOLLOW_UP_MIN", 0.02)

    async def scenario():
        sent, last_attempt, joined = [], asyncio.Event(), asyncio.Event()

        async def handler(request):
            sent.append(request)
            if len(sent) == 1 + worker_wake.FAILED_RETRIES:
                # The chain's last allowed attempt is still in flight when a new write arrives.
                last_attempt.set()
                await joined.wait()
            return httpx.Response(503, json={})

        wake = WorkerWake("https://worker.example", TOKEN, transport=httpx.MockTransport(handler))
        wake.request()
        await asyncio.wait_for(last_attempt.wait(), 5)
        wake.request()
        joined.set()
        await asyncio.wait_for(wake.task, 5)
        return len(sent)

    # The in-flight attempt fails, then the joined write still gets its own three retries.
    assert asyncio.run(scenario()) == 1 + 2 * worker_wake.FAILED_RETRIES


class Recorder:
    def __init__(self):
        self.count = 0

    def request(self):
        self.count += 1


def test_api_wakes_the_worker_on_start_and_after_successful_writes_but_not_questions(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr("app.main.worker_wake", lambda: recorder)
    with TestClient(api) as client:
        assert recorder.count == 1
        assert client.get("/v1/health").status_code == 200
        assert client.post("/v1/ask", headers={"Idempotency-Key": str(uuid4())}, json={}).status_code == 422
        assert client.post("/v1/requests", json={}).status_code == 422
        assert recorder.count == 1

        @api.post("/v1/__test_write")
        async def write():
            return {}

        try:
            assert client.post("/v1/__test_write").status_code == 200
            assert recorder.count == 2
        finally:
            api.router.routes.pop()


def test_wake_up_is_disabled_until_configured(monkeypatch):
    monkeypatch.delenv("MASTERMIND_WORKER_URL", raising=False)
    monkeypatch.delenv("MASTERMIND_WORKER_WAKE_TOKEN", raising=False)
    assert worker_wake.worker_wake() is None
    monkeypatch.setenv("MASTERMIND_WORKER_URL", "https://worker.example")
    monkeypatch.setenv("MASTERMIND_WORKER_WAKE_TOKEN", TOKEN)
    configured = worker_wake.worker_wake()
    assert configured is not None and configured is worker_wake.worker_wake()
