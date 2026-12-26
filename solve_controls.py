"""Bound native solve work and store atomic, cross-worker retry receipts."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager, suppress
import hashlib
import json
import logging
import os
import re
import threading

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from models import SolveRequest

logger = logging.getLogger("indoflow.planning")
EXPIRED_SCHEDULE_RECEIPT = {"schedule_history_expired": True}


class SearchTurns:
    """People search first; early planning fills the gaps.

    Small factories stop a search by the clock, so two at once would quietly give somebody a worse
    plan. An early search starts only while no planning request is open and no planner's search runs.
    A planner's search waits for the early one already running, and no other follows until it is done.
    """

    def __init__(self):
        self._changed = threading.Condition()
        self._people = 0
        self._searching_early = False
        # The newest list of early searches. An older list stops when this changes.
        self._early: list | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="indoflow-early")

    def arrive(self) -> None:
        with self._changed:
            self._people += 1

    def leave(self) -> None:
        with self._changed:
            self._people -= 1
            self._changed.notify_all()

    @contextmanager
    def person(self):
        self.arrive()
        try:
            yield
        finally:
            self.leave()

    def run_for_person(self, function, wait_for_early: bool):
        """Run in a planning slot, after arrive()."""
        if wait_for_early:
            with self._changed:
                self._changed.wait_for(lambda: not self._searching_early)
        return function()

    def start_early(self, searches: list) -> None:
        """Run these one by one in the background, instead of whatever is left of an earlier list."""
        with self._changed:
            self._early = searches
            self._changed.notify_all()
        # The plan somebody asked for is already saved; failing to start the extra ones must not hide it.
        with suppress(RuntimeError):
            self._executor.submit(self._run_early, searches)

    def stop_early(self) -> None:
        """Start no further early search. One that is running ends by its own limit."""
        with self._changed:
            self._early = None
            self._changed.notify_all()

    def _run_early(self, searches: list) -> None:
        for search in searches:
            with self._changed:
                self._changed.wait_for(lambda: self._early is not searches or not self._people)
                if self._early is not searches:
                    return
                self._searching_early = True
            try:
                search()
            except Exception:
                logger.warning("Early planning skipped a goal", exc_info=True)
            finally:
                with self._changed:
                    self._searching_early = False
                    self._changed.notify_all()
        with self._changed:
            if self._early is searches:
                self._early = None
                self._changed.notify_all()


search_turns = SearchTurns()


class SolvePool:
    """No queued jobs; cancellation never releases a still-running native job."""

    def __init__(self, capacity: int):
        self._slots = threading.BoundedSemaphore(capacity)
        self._executor = ThreadPoolExecutor(max_workers=capacity, thread_name_prefix="indoflow-solve")

    async def run(self, function, *, wait_for_early: bool = True):
        """A short check passes ``wait_for_early=False``: nobody should wait for a whole search to get it."""
        if not self._slots.acquire(blocking=False):
            raise HTTPException(503, "Solve capacity is busy; retry shortly", headers={"Retry-After": "1"})
        search_turns.arrive()
        try:
            future = self._executor.submit(search_turns.run_for_person, function, wait_for_early)
        except BaseException:
            self._finish()
            raise
        future.add_done_callback(lambda _: self._finish())
        # shield preserves the physical job and its slot when a request times out.
        wrapped = asyncio.wrap_future(future)
        wrapped.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return await asyncio.shield(wrapped)

    def _finish(self) -> None:
        search_turns.leave()
        self._slots.release()


solve_pool = SolvePool(max(1, int(os.getenv("INDOFLOW_SOLVE_CONCURRENCY", "2"))))


def solve_deadline_seconds() -> float:
    return float(os.getenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "30"))


@asynccontextmanager
async def request_deadline(session):
    """Cover DB load, model construction, solve, validation and persistence."""
    deadline = asyncio.get_running_loop().time() + solve_deadline_seconds()
    with search_turns.person():
        try:
            async with asyncio.timeout_at(deadline):
                yield deadline
                check_deadline(deadline)
        except TimeoutError as exc:
            await session.rollback()
            raise HTTPException(
                504, "Scheduling request deadline exceeded; retry with the same Idempotency-Key",
            ) from exc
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
