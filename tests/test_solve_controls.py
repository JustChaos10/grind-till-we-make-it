from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading
import uuid

from fastapi import HTTPException
import pytest

from solve_controls import SolvePool


def counts(client):
    with sqlite3.connect(client.app.state.database_path) as connection:
        return tuple(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                     for table in ("schedule_versions", "solve_requests"))


def test_durable_retry_reuses_response_and_rejects_changed_payload(client):
    assert client.post("/api/seed").status_code == 200
    before = counts(client)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    first = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)
    assert first.status_code == 200, first.text
    second = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)
    assert second.status_code == 200
    assert second.json() == first.json()
    assert counts(client) == (before[0] + 2, before[1] + 1)
    conflict = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.2}, headers=headers)
    assert conflict.status_code == 409
    assert counts(client) == (before[0] + 2, before[1] + 1)


def test_concurrent_retry_has_one_committed_pair(client):
    assert client.post("/api/seed").status_code == 200
    before = counts(client)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    barrier = threading.Barrier(2)

    def submit():
        barrier.wait(timeout=5)
        return client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(submit) for _ in range(2)]
        first, second = [future.result(timeout=30) for future in futures]
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert counts(client) == (before[0] + 2, before[1] + 1)


@pytest.mark.asyncio
async def test_cancelled_waiter_keeps_physical_worker_slot():
    pool = SolvePool(1)
    entered = threading.Event()
    release = threading.Event()

    def blocked():
        entered.set()
        release.wait(timeout=10)

    task = asyncio.create_task(pool.run(blocked))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(HTTPException) as busy:
            await pool.run(lambda: None)
        assert busy.value.status_code == 503
        assert busy.value.headers == {"Retry-After": "1"}
    finally:
        release.set()
        await asyncio.to_thread(pool._executor.shutdown, wait=True)


def test_deadline_includes_factory_load_and_rolls_back_claim(client, monkeypatch):
    import main

    before = counts(client)
    original = main._load_factory

    async def slow_load(session):
        await asyncio.sleep(1)
        return await original(session)

    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "0.05")
    monkeypatch.setattr(main, "_load_factory", slow_load)
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    response = client.post("/api/schedule/optimize", json={}, headers=headers)
    assert response.status_code == 504
    assert counts(client) == before
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "30")
    monkeypatch.setattr(main, "_load_factory", original)
    retry = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)
    assert retry.status_code == 200, retry.text


def test_invalid_retry_key_is_rejected(client):
    response = client.post("/api/schedule/optimize", json={}, headers={"Idempotency-Key": "invalid key"})
    assert response.status_code == 422


def test_failed_validation_rolls_back_receipt_and_allows_retry(client, monkeypatch):
    import main

    assert client.post("/api/seed").status_code == 200
    before = counts(client)
    original = main._validate_generated_schedule

    def reject(*args, **kwargs):
        raise HTTPException(500, "invalid schedule")

    headers = {"Idempotency-Key": str(uuid.uuid4())}
    monkeypatch.setattr(main, "_validate_generated_schedule", reject)
    response = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)
    assert response.status_code == 500
    assert counts(client) == before
    monkeypatch.setattr(main, "_validate_generated_schedule", original)
    retry = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}, headers=headers)
    assert retry.status_code == 200
    assert counts(client) == (before[0] + 2, before[1] + 1)


def test_http_timeout_keeps_worker_busy_and_does_not_persist(client, monkeypatch):
    import main

    assert client.post("/api/seed").status_code == 200
    before = counts(client)
    entered, release = threading.Event(), threading.Event()
    pool = SolvePool(1)
    original = main.run_baseline

    def blocked(*args, **kwargs):
        entered.set()
        release.wait(timeout=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(main, "solve_pool", pool)
    monkeypatch.setattr(main, "run_baseline", blocked)
    # Allow the seeded snapshot to load before the deliberately blocked worker uses the deadline.
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "2")
    try:
        timed_out = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
        assert entered.is_set()
        assert timed_out.status_code == 504
        busy = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
        assert busy.status_code == 503
        assert counts(client) == before
    finally:
        release.set()
        pool._executor.shutdown(wait=True)
