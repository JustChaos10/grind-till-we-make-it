"""Keep finished plans in memory while the factory data stays the same.

A plan depends only on the stored factory, the goal and a few settings. Compare goals and Optimize
ask for the same searches, so a plan one of them made can answer the other. Every request hashes the
factory it has just read, so nothing has to be told about a change: a new fingerprint matches no plan.
"""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import os
import threading
from typing import NamedTuple

import solver
from domain import PlanningGrid
from schedule_utils import ScheduleResult


class PlanKey(NamedTuple):
    snapshot_id: str
    goal: str
    time_limit_seconds: float
    step_minutes: int
    deterministic: bool
    transport: str


def capped_seconds(time_limit_seconds: float) -> float:
    """The limit a search really gets: requests for 3 and 5 seconds are the same search under a 1.8 second cap."""
    return min(time_limit_seconds, solver.MAX_SOLVER_SECONDS)


def plan_key(
    snapshot_id: str, goal: str, time_limit_seconds: float, grid: PlanningGrid, deterministic: bool,
) -> PlanKey:
    transport = os.getenv("INDOFLOW_TRANSPORT_CAPACITY", "").strip()
    return PlanKey(
        snapshot_id, goal, capped_seconds(time_limit_seconds), grid.step_minutes, deterministic, transport,
    )


@dataclass(frozen=True)
class Plan:
    result: ScheduleResult
    elapsed_ms: float
    solved_at: str
    reused: bool = False


@dataclass
class _Kept:
    key: PlanKey
    plan: Plan
    used_by: set[str]


@dataclass(eq=False)
class _Search:
    key: PlanKey
    button: str | None
    crowded: bool  # Another search ran beside it, so the clock stopped both sooner.
    plan: Plan | None = None
    done: threading.Event = field(default_factory=threading.Event)


def _copy(plan: Plan) -> Plan:
    """The same plan in new objects: callers may change operations and metrics."""
    result = plan.result
    return replace(plan, reused=True, result=replace(
        result, operations=[replace(operation) for operation in result.operations], metrics=deepcopy(result.metrics),
        late_order_ids=list(result.late_order_ids), completion_hours=dict(result.completion_hours),
        explanations=dict(result.explanations),
    ))


class KeptPlans:
    """The best plan of each goal, for one state of the factory.

    A repeatable plan can be reused freely. Any other plan answers each button once: pressing the
    same button again asks for a new try, and the better of the two plans is the answer.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._snapshot_id: str | None = None
        self._plans: dict[str, _Kept] = {}
        self._searches: list[_Search] = []

    def use_snapshot(self, snapshot_id: str | None) -> None:
        """Name the factory a request has just read, under the factory lock. Plans for any other are dropped."""
        with self._lock:
            if snapshot_id != self._snapshot_id:
                self._snapshot_id = snapshot_id
                self._plans.clear()

    def clear(self) -> None:
        self.use_snapshot(None)

    def find_or_solve(self, key: PlanKey, button: str, solve: Callable[[], tuple[ScheduleResult, float]]) -> Plan:
        """Return the kept plan for this search, or run ``solve`` for its result and milliseconds. Blocks."""
        with self._lock:
            kept = self._take(key, button)
            # Join a search that is already running, unless this button would need its own try anyway.
            running = next((search for search in self._searches if search.key == key
                            and (key.deterministic or search.button != button)), None)
        if kept is None and running is not None:
            running.done.wait()
            with self._lock:
                kept = self._take(key, button)
            if kept is None and running.plan is not None:
                return _copy(running.plan)
        return _copy(kept.plan) if kept is not None else self._solve(key, button, solve)

    def prepare(self, key: PlanKey, solve: Callable[[], tuple[ScheduleResult, float]]) -> None:
        """Search before anyone asks, unless the plan is already kept or the factory has changed since."""
        with self._lock:
            wanted = key.snapshot_id == self._snapshot_id and not self._holds(key)
        if wanted:
            self._solve(key, None, solve)

    def _holds(self, key: PlanKey) -> bool:
        kept = self._plans.get(key.goal)
        return kept is not None and kept.key == key

    def _take(self, key: PlanKey, button: str) -> _Kept | None:
        if not self._holds(key):
            return None
        kept = self._plans[key.goal]
        if button in kept.used_by and not kept.plan.result.metrics.get("reproducible"):
            return None
        kept.used_by.add(button)
        return kept

    def _solve(self, key, button, solve) -> Plan:
        with self._lock:
            for other in self._searches:
                other.crowded = True
            search = _Search(key, button, crowded=bool(self._searches))
            self._searches.append(search)
        try:
            result, elapsed_ms = solve()
            plan = Plan(result, elapsed_ms, datetime.now(timezone.utc).isoformat())
            search.plan = _copy(plan)
            with self._lock:
                return self._keep(search) or plan
        finally:
            with self._lock:
                self._searches.remove(search)
            search.done.set()

    def _keep(self, search: _Search) -> Plan | None:
        """Keep the plan of a finished search, or return the kept one if that is at least as good."""
        key, metrics = search.key, search.plan.result.metrics
        # A search can outlive its request. By now another request may have read newer data.
        if key.snapshot_id != self._snapshot_id:
            return None
        buttons = set() if search.button is None else {search.button}
        if self._holds(key):
            kept = self._plans[key.goal]
            if kept.plan.result.metrics["objective_value"] <= metrics["objective_value"]:
                kept.used_by |= buttons
                return _copy(kept.plan)
        # A search that had to share the computer may have found a poor plan; do not hand it on.
        if metrics.get("reproducible") or not search.crowded:
            self._plans[key.goal] = _Kept(key, search.plan, buttons)
        return None


kept_plans = KeptPlans()
