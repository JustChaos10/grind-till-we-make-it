"""Bound native solve work and store atomic, cross-worker retry receipts."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hashlib
import json
import os
import re
import threading

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from models import SolveRequest

EXPIRED_SCHEDULE_RECEIPT = {"schedule_history_expired": True}


class SolvePool:
    """No queued jobs; cancellation never releases a still-running native job."""

    def __init__(self, capacity: int):
        self._slots = threading.BoundedSemaphore(capacity)
        self._executor = ThreadPoolExecutor(max_workers=capacity, thread_name_prefix="indoflow-solve")

    async def run(self, function):
        if not self._slots.acquire(blocking=False):
            raise HTTPException(503, "Solve capacity is busy; retry shortly", headers={"Retry-After": "1"})
        try:
            future = self._executor.submit(function)
        except BaseException:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        # shield preserves the physical job and its slot when a request times out.
        wrapped = asyncio.wrap_future(future)
        wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return await asyncio.shield(wrapped)


solve_pool = SolvePool(max(1, int(os.getenv("INDOFLOW_SOLVE_CONCURRENCY", "2"))))


def solve_deadline_seconds() -> float:
    return float(os.getenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "30"))


@asynccontextmanager
async def request_deadline(session):
    """Cover DB load, model construction, solve, validation and persistence."""
    deadline = asyncio.get_running_loop().time() + solve_deadline_seconds()
    try:
        async with asyncio.timeout_at(deadline):
            yield deadline
            check_deadline(deadline)
    except TimeoutError as exc:
        await session.rollback()
        raise HTTPException(504, "Scheduling request deadline exceeded; retry with the same Idempotency-Key") from exc
    except BaseException:
        await session.rollback()
        raise


def check_deadline(deadline: float) -> None:
    if asyncio.get_running_loop().time() >= deadline:
        raise TimeoutError


async def claim_request(session, key: str | None, payload: dict) -> SolveRequest | None:
    """Claim inside the schedule transaction; conflicting inserts wait for its commit.

    A crash rolls back the claim and schedules together. A committed claim carries
    the exact response, so retries after a lost HTTP response cannot add schedules.
    """
    if key is None:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
        raise HTTPException(422, "Idempotency-Key must contain 1–128 letters, digits, dots, colons, underscores or hyphens")
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    payload_hash = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    await session.execute(insert(SolveRequest).values(
        key_hash=key_hash, payload_hash=payload_hash, response=None,
    ).on_conflict_do_nothing(index_elements=["key_hash"]))
    record = (await session.scalars(select(SolveRequest).where(SolveRequest.key_hash == key_hash))).one()
    if record.payload_hash != payload_hash:
        raise HTTPException(409, "Idempotency-Key was already used for a different scheduling request")
    if record.response == EXPIRED_SCHEDULE_RECEIPT:
        raise HTTPException(410, "The saved schedule from this request has expired")
    return record
