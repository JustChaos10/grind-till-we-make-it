"""Constraint-aware multi-stage scheduling with Google OR-Tools CP-SAT."""

from __future__ import annotations

import os
import re
import threading
import time
from bisect import bisect_left, insort
from dataclasses import replace
from typing import Literal

from ortools.sat.python import cp_model

from domain import (
    DEFAULT_PLANNING_GRID, MAX_PLANNING_HOURS, UNSCHEDULABLE_ORDER_STATUSES, ContinuousFurnaceLane,
    OperationResult, OrderSpec, PlanningGrid, continuous_feed, duration_ticks, eligible_resources,
    continuous_recipe, is_discrete_stage, route_for, stage_plants, transfer_ticks,
)
from schedule_utils import ScheduleResult, calculate_metrics, explain_waits
from transport_capacity import TransferLeg, TransportLedger, add_joint_transfers

MAX_SOLVER_SECONDS = 1.8  # Leave time for model construction and API serialization.
CP_SAT_MODEL_UNIT_BUDGET = 30_000
CP_SAT_SEARCH_WORKERS = 4
CP_SAT_RANDOM_SEED = 29
# Deterministic search counts solver work, not seconds, on one worker: this much work takes
# about a second of an ordinary core. The clock is only a safety stop, this many times the
# time limit; a run it ends is recorded as not reproducible.
DETERMINISTIC_WORK_PER_SECOND = 0.2
DETERMINISTIC_WALL_FACTOR = 6
DETERMINISTIC_MIN_WALL_SECONDS = 6.0  # Loading the model takes time whatever the limit is.
# One worker takes turns between searches. These full-model searches used most of the turns
# and found almost no better plans; the neighbourhood searches that remain find nearly all.
DETERMINISTIC_SKIPPED_SEARCHES = (
    "core", "max_lp", "pseudo_costs", "quick_restart", "quick_restart_no_lp", "reduced_costs",
)
# Bounds for the operator settings below. Larger budgets trade response time
# for plan quality; the request deadline must cover the slowest solve.
SOLVER_SECONDS_RANGE = (0.5, 60.0)
CP_SAT_BUDGET_RANGE = (1_000, 300_000)


def configured_solver_limits(environ=os.environ) -> tuple[float, int]:
    """Read INDOFLOW_MAX_SOLVER_SECONDS and INDOFLOW_CP_SAT_MODEL_BUDGET, or the defaults."""
    limits = []
    for name, default, (low, high), kind in (
        ("INDOFLOW_MAX_SOLVER_SECONDS", MAX_SOLVER_SECONDS, SOLVER_SECONDS_RANGE, float),
        ("INDOFLOW_CP_SAT_MODEL_BUDGET", CP_SAT_MODEL_UNIT_BUDGET, CP_SAT_BUDGET_RANGE, int),
    ):
        raw = environ.get(name, "").strip()
        if not raw:
            limits.append(default)
            continue
        try:
            value = kind(raw)
        except ValueError:
            value = None
        if value is None or not low <= value <= high:
            raise RuntimeError(f"{name} must be a number from {low:g} to {high:g}")
        limits.append(value)
    return limits[0], limits[1]


def apply_configured_limits(environ=os.environ) -> tuple[float, int]:
    """Apply operator limits at startup. Unset variables keep the module defaults."""
    global MAX_SOLVER_SECONDS, CP_SAT_MODEL_UNIT_BUDGET
    MAX_SOLVER_SECONDS, CP_SAT_MODEL_UNIT_BUDGET = configured_solver_limits(environ)
    return MAX_SOLVER_SECONDS, CP_SAT_MODEL_UNIT_BUDGET


def deterministic_wall_seconds(time_limit_seconds: float) -> float:
    """The longest a repeatable search may run before the safety clock ends it."""
    return max(time_limit_seconds * DETERMINISTIC_WALL_FACTOR, DETERMINISTIC_MIN_WALL_SECONDS)


ObjectiveProfile = Literal["balanced", "due_dates", "earlier_completion", "on_time_delivery", "fewer_furnace_runs"]
# Lateness, completion and makespan are weighted per planning step. A furnace run is weighted
# per hour of steps, so its worth in hours is the same on every planning grid:
# * balanced, due_dates: a run saved is worth 40 order-hours of waiting, and never 15 minutes
#   of lateness, even on a lowest-priority order.
# * earlier_completion: furnace runs are free.
# * fewer_furnace_runs: a run saved is worth a lowest-priority order finishing a day late.
OBJECTIVE_WEIGHTS: dict[ObjectiveProfile, dict[str, int]] = {
    "balanced": {"weighted_tardiness": 1000, "total_completion": 6, "makespan": 80, "furnace_run": 240},
    "due_dates": {"weighted_tardiness": 4000, "total_completion": 6, "makespan": 40, "furnace_run": 240},
    "earlier_completion": {"weighted_tardiness": 250, "total_completion": 30, "makespan": 160, "furnace_run": 0},
    # A deliberately separate objective: minimize the number of late orders.
    # It does not trade an extra late order for fewer late hours elsewhere.
    "on_time_delivery": {"late_order_count": 1},
    "fewer_furnace_runs": {"weighted_tardiness": 1000, "total_completion": 6, "makespan": 80, "furnace_run": 24_000},
}


class SchedulingError(RuntimeError):
    pass


def _add_blackout_constraints(model, start, end, resource, literal, prefix: str, grid: PlanningGrid) -> None:
    for index, (blackout_start, blackout_end) in enumerate(getattr(resource, "blackout_windows", None) or []):
        before = model.NewBoolVar(f"before_blackout_{prefix}_{index}")
        model.Add(end <= grid.blackout_start_tick(float(blackout_start))).OnlyEnforceIf([literal, before])
        model.Add(start >= grid.hours_to_ticks(float(blackout_end))).OnlyEnforceIf([literal, before.Not()])


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", value)


def _closed_windows(resource, lock_hours: float, grid: PlanningGrid) -> list[tuple[int, int]]:
    """Merge a resource's work-in-progress lock and calendar closures into disjoint tick windows."""
    windows = [
        (grid.blackout_start_tick(float(start)), grid.hours_to_ticks(float(end)))
        for start, end in getattr(resource, "blackout_windows", None) or []
    ]
    if lock_hours > 0:
        windows.append((0, grid.hours_to_ticks(lock_hours)))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(window for window in windows if window[1] > window[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _first_gap(
    booked: list[tuple[int, int, str | None]], ready: int, duration: int, resource, grid: PlanningGrid,
    part_id: str | None = None, setup: int = 0, tool: list[tuple[int, int]] = (),
) -> int:
    """The earliest start on a machine between its booked work, outside closures and with its mold free.

    ``booked`` is sorted (start, end, part). ``setup`` applies next to work on a different part.
    """
    start = grid.next_open_tick(ready, duration, resource)
    while True:
        for booked_from, booked_until, other in booked[max(0, bisect_left(booked, (start,)) - 1):]:
            gap = setup if other != part_id else 0
            if start + duration + gap <= booked_from:
                break
            if start < booked_until + gap:
                start = grid.next_open_tick(booked_until + gap, duration, resource)
        busy_until = next((until for since, until in tool if start < until and start + duration > since), None)
        if busy_until is None:
            return start
        start = grid.next_open_tick(busy_until, duration, resource)


class _LateForSharedRun(Exception):
    """A lot reached the furnace after the shared run it was meant to join."""


def _dispatch_orders(
    ordered_orders, available, parts_by_id, durations, grid: PlanningGrid, retained=(), hold_ticks: int = 0,
    ledger: TransportLedger | None = None, shared_runs: dict[str, dict] | None = None,
):
    """Dispatch lots in ranked order, each operation in the first gap where it fits.

    With ``hold_ticks`` > 0 a sintering lot that would open a new furnace run may
    start later, by at most ``hold_ticks``, so that not-yet-dispatched lots of
    the same recipe that can reach the furnace inside that window join the run.
    The delay is added on top of a start that already satisfies readiness, the
    WIP lock, furnace availability and the calendar, and it is applied only if
    the later start is itself calendar-feasible inside the window; otherwise the
    original start stands. Joiners are admitted by the same rule as before (ready
    before the run starts, capacity remains, cycle fits), so a held run is just a
    new run with a later start. Lots with work in progress at sintering and
    retained (pinned) operations are never held.

    ``shared_runs`` maps lots to a run they must share: the first of them to reach
    sintering places the run once every member is ready, and the others join it.
    """
    placed_runs: dict[int, dict] = {}
    free_at = {resource.id: 0 for resource in available}
    lanes = {
        resource.id: ContinuousFurnaceLane(resource, grid)
        for resource in available if continuous_feed(resource) is not None
    }
    resource_by_id = {resource.id: resource for resource in available}
    last_part: dict[str, str] = {}
    tool_free_at: dict[str, int] = {}
    tool_booked: dict[str, list[tuple[int, int]]] = {}
    # Batch-furnace runs created in this pass: a later lot with the same recipe
    # can join one when it is ready before the run starts, capacity remains and
    # its own cycle fits inside the run. Retained (pinned) runs stay as saved.
    furnace_runs: dict[str, list[dict]] = {}
    # Work placed in this pass. free_at and tool_free_at only cover locks and retained work.
    booked: dict[str, list[tuple[int, int, str | None]]] = {resource.id: [] for resource in available}
    for order in ordered_orders:
        if order.locked_resource_id:
            free_at[order.locked_resource_id] = max(
                free_at.get(order.locked_resource_id, 0), grid.hours_to_ticks(order.locked_until_hour)
            )

    orders_by_id = {order.id: order for order in ordered_orders}
    retained_by_operation = {(op.work_order_id, op.stage): op for op in retained}
    for op in sorted(retained, key=lambda op: op.end_hour):
        end = grid.hours_to_ticks(op.end_hour)
        free_at[op.resource_id] = max(free_at[op.resource_id], end)
        part = parts_by_id[orders_by_id[op.work_order_id].part_id]
        if lane := lanes.get(op.resource_id):
            lane.next_feed = max(lane.next_feed, grid.hours_to_ticks(op.start_hour) + lane.cadence)
            lane.last_exit = end
            lane.active_recipe = continuous_recipe(part, op.stage)
        if is_discrete_stage(op.stage):
            last_part[op.resource_id] = part.id
        if op.stage == "Molding" and part.tool_id:
            tool_free_at[part.tool_id] = end

    operations: list[OperationResult] = []
    completion_ticks: dict[str, int] = {}
    # Lots of each recipe still to be dispatched, with the earliest tick each
    # could reach sintering (no queueing upstream). A run is held only to meet
    # lots that could plausibly be ready inside the hold window.
    unplaced_lots: dict[str, dict[str, tuple[int, int]]] = {}
    if hold_ticks > 0:
        for order in ordered_orders:
            upstream = 0
            for stage, duration, _ in durations[order.id]:
                upstream += transfer_ticks(order, stage, grid)
                if stage == "Sintering":
                    if (order.id, stage) not in retained_by_operation and stage != order.current_stage:
                        recipe = parts_by_id[order.part_id].sintering_recipe_id
                        unplaced_lots.setdefault(recipe, {})[order.id] = (upstream, order.quantity)
                    break
                upstream += duration

    def place(order, part, stage, duration, resource, ready):
        """The first start for this lot on a machine that takes one lot at a time."""
        setup = grid.minutes_to_ticks(resource.setup_changeover_mins) if is_discrete_stage(stage) else 0
        start = max(ready, free_at[resource.id])
        if last_part.get(resource.id, part.id) != part.id:
            start = max(start, free_at[resource.id] + setup)
        if stage == order.current_stage:
            start = max(start, grid.hours_to_ticks(order.locked_until_hour))
        tool = ()
        if stage == "Molding" and part.tool_id:
            start = max(start, tool_free_at.get(part.tool_id, 0))
            tool = tool_booked.get(part.tool_id, ())
        return _first_gap(booked[resource.id], start, duration, resource, grid, part.id, setup, tool)

    def book(part, stage, resource_id, start, end):
        insort(booked[resource_id], (start, end, part.id))
        if stage == "Molding" and part.tool_id:
            insort(tool_booked.setdefault(part.tool_id, []), (start, end))

    # A lot already on its machine goes first there, whatever its rank.
    in_progress: dict[str, int] = {}
    for order in sorted(ordered_orders, key=lambda order: (order.locked_until_hour, order.wo_number)):
        if not (order.locked_resource_id and durations[order.id]):
            continue
        stage, duration, _ = durations[order.id][0]
        resource = resource_by_id.get(order.locked_resource_id)
        if (
            resource is None or resource.stage != stage or stage == "Sintering" or resource.id in lanes
            or stage != order.current_stage or (order.id, stage) in retained_by_operation
        ):
            continue
        part = parts_by_id[order.part_id]
        start = place(order, part, stage, duration, resource, transfer_ticks(order, stage, grid))
        book(part, stage, resource.id, start, start + duration)
        in_progress[order.id] = start

    for order in ordered_orders:
        part = parts_by_id[order.part_id]
        if hold_ticks > 0:
            unplaced_lots.get(part.sintering_recipe_id, {}).pop(order.id, None)
        ready = 0
        previous_plant = None
        for position, (stage, duration, plant) in enumerate(durations[order.id]):
            retained_op = retained_by_operation.get((order.id, stage))
            if retained_op is not None:
                operations.append(retained_op)
                ready = grid.hours_to_ticks(retained_op.end_hour)
                previous_plant = plant
                continue
            transfer = (order.stage_transfers or {}).get(stage)
            if ledger is not None and position > 0 and transfer and previous_plant != plant:
                # Book the move on the fleet and docks; the stage waits for the delivery.
                ready = ledger.reserve(
                    previous_plant or "", plant or "", ready, grid.hours_to_ticks(transfer["hours"]),
                    transfer.get("loading_minutes", 0), transfer.get("unloading_minutes", 0),
                )
            else:
                ready += transfer_ticks(order, stage, grid)
            previous_plant = plant
            candidates = eligible_resources(
                available, part, stage, plant=plant, quantity=order.quantity
            )
            if stage == order.current_stage and order.locked_resource_id:
                candidates = [resource for resource in candidates if resource.id == order.locked_resource_id]
            if not candidates:
                compatible_but_undersized = (
                    stage == "Debinding"
                    and eligible_resources(available, part, stage, plant=plant)
                )
                if compatible_but_undersized:
                    raise SchedulingError(
                        f"No compatible debinding vessel can hold {order.quantity} units for {order.wo_number}"
                    )
                raise SchedulingError(f"No active compatible resource for {order.wo_number} at {stage}")
            shared = shared_runs.get(order.id) if shared_runs and stage == "Sintering" else None
            if shared is not None:
                run = placed_runs.get(id(shared))
                if run is None:
                    # The first member places the run for all of them.
                    earliest = max(ready, shared["ready"])
                    end, start, resource_id = min(
                        (start + shared["duration"], start, resource.id)
                        for resource in shared["furnaces"]
                        for start in [_first_gap(
                            booked[resource.id], max(earliest, free_at[resource.id]), shared["duration"], resource, grid,
                        )]
                    )
                    run = placed_runs[id(shared)] = {
                        "start": start, "end": end, "resource_id": resource_id, "batch_id": f"SCALE-{order.id}",
                    }
                    insort(booked[resource_id], (start, end, None))
                    furnace_runs.setdefault(resource_id, []).append({
                        "start": start, "end": end, "load": shared["load"],
                        "recipe": part.sintering_recipe_id, "batch_id": run["batch_id"],
                    })
                if ready > run["start"]:
                    raise _LateForSharedRun
                operations.append(OperationResult(
                    work_order_id=order.id, resource_id=run["resource_id"], stage=stage,
                    start_hour=grid.ticks_to_hours(run["start"]), end_hour=grid.ticks_to_hours(run["end"]),
                    batch_id=run["batch_id"],
                ))
                ready = run["end"]
                continue
            choices = []
            for resource in candidates:
                lane = lanes.get(resource.id)
                if position == 0 and order.id in in_progress:
                    start = in_progress[order.id]
                elif lane or stage == "Sintering":
                    start = max(ready, free_at[resource.id])
                    if stage == order.current_stage:
                        start = max(start, grid.hours_to_ticks(order.locked_until_hour))
                    start = (
                        lane.next_start(start, duration, order.quantity, continuous_recipe(part, stage))
                        if lane else _first_gap(booked[resource.id], start, duration, resource, grid)
                    )
                else:
                    start = place(order, part, stage, duration, resource, ready)
                # Rank by finish time; a new run is never preferred over an equal join.
                choices.append((start + duration, 1, start, resource.id, None))
                if stage == "Sintering" and not lane:
                    earliest = ready
                    if stage == order.current_stage:
                        earliest = max(earliest, grid.hours_to_ticks(order.locked_until_hour))
                    for run in furnace_runs.get(resource.id, []):
                        if (
                            run["recipe"] == part.sintering_recipe_id
                            and run["start"] >= earliest
                            and run["load"] + order.quantity <= resource.capacity_units
                            and duration <= run["end"] - run["start"]
                        ):
                            choices.append((run["end"], 0, run["start"], resource.id, run))
            _, _, start, resource_id, joined = min(choices, key=lambda choice: choice[:4])
            lane = lanes.get(resource_id)
            if joined is not None:
                end = joined["end"]
                joined["load"] += order.quantity
                batch_id = joined["batch_id"]
            else:
                if hold_ticks > 0 and stage == "Sintering" and not lane and stage != order.current_stage:
                    capacity = resource_by_id[resource_id].capacity_units
                    load, target = order.quantity, start
                    for arrival, quantity in sorted(unplaced_lots.get(part.sintering_recipe_id, {}).values()):
                        if arrival > start + hold_ticks:
                            break
                        if arrival > start and load + quantity <= capacity:
                            load += quantity
                            target = arrival
                    held = _first_gap(booked[resource_id], target, duration, resource_by_id[resource_id], grid)
                    if held <= start + hold_ticks:
                        start = held
                end = start + duration
                batch_id = f"SCALE-{order.id}" if stage == "Sintering" and not lane else None
            if lane:
                lane.reserve(start, end, order.quantity, continuous_recipe(part, stage))
            elif joined is None:
                if batch_id is None:
                    if not (position == 0 and order.id in in_progress):
                        book(part, stage, resource_id, start, end)
                else:
                    insort(booked[resource_id], (start, end, None))
                    furnace_runs.setdefault(resource_id, []).append({
                        "start": start, "end": end, "load": order.quantity,
                        "recipe": part.sintering_recipe_id, "batch_id": batch_id,
                    })
            operations.append(OperationResult(
                work_order_id=order.id,
                resource_id=resource_id,
                stage=stage,
                start_hour=grid.ticks_to_hours(start),
                end_hour=grid.ticks_to_hours(end),
                batch_id=batch_id,
            ))
            ready = end
        if durations[order.id]:
            completion_ticks[order.id] = ready
    return operations, completion_ticks


def _pin_dependencies(durations, pins, source):
    """Retain source placements required to reach a pin on time."""
    by_operation = {(op.work_order_id, op.stage): op for op in source}
    predecessors = {}
    for order_id, route in durations.items():
        for previous, following in zip(route, route[1:]):
            predecessors[(order_id, following[0])] = (order_id, previous[0])
    batches = {}
    for op in source:
        if op.batch_id is not None:
            batches.setdefault((op.batch_id, op.resource_id), []).append((op.work_order_id, op.stage))

    retain = {}
    pending = []
    for pin in pins:
        key = (pin.work_order_id, pin.stage)
        saved = by_operation.get(key)
        if saved is None or (
            pin.resource_id, pin.start_hour, pin.end_hour, pin.batch_id
        ) != (saved.resource_id, saved.start_hour, saved.end_hour, saved.batch_id):
            raise SchedulingError("A pin does not match the source schedule")
        pending.append(key)
    expanded_batches = set()
    while pending:
        key = pending.pop()
        if key in retain:
            continue
        op = by_operation[key]
        retain[key] = op
        if key in predecessors:
            pending.append(predecessors[key])
        if op.batch_id is not None:
            batch_key = (op.batch_id, op.resource_id)
            if batch_key not in expanded_batches:
                pending.extend(batches[batch_key])
                expanded_batches.add(batch_key)
    return tuple(retain.values())


def _group_continuous_recipes(ranked, available, parts_by_id, durations):
    lanes = sorted(
        (resource for resource in available if continuous_feed(resource) is not None),
        key=lambda resource: resource.id,
    )
    positions = {}
    groups = {}
    for position, order in enumerate(ranked):
        part = parts_by_id[order.part_id]
        for stage, duration, plant in durations[order.id]:
            eligible = eligible_resources(lanes, part, stage, plant=plant, quantity=order.quantity)
            if eligible:
                lane = eligible[0].id
                positions.setdefault(lane, []).append(position)
                recipe = (continuous_recipe(part, stage), duration)
                groups.setdefault(lane, {}).setdefault(recipe, []).append(order)
                break

    grouped = list(ranked)
    for lane, slots in positions.items():
        grouped_orders = (order for recipe_orders in groups[lane].values() for order in recipe_orders)
        for position, order in zip(slots, grouped_orders, strict=True):
            grouped[position] = order
    return grouped


def _furnace_runs(operations) -> int:
    return len({
        (op.resource_id, op.batch_id) for op in operations if op.stage == "Sintering" and op.batch_id is not None
    })


def _objective_score(
    orders, completed: dict[str, int], due_ticks: dict[str, int], weights, furnace_runs: int, grid: PlanningGrid,
) -> int:
    """The objective CP-SAT and dispatch heuristic both minimize with shared scoring."""
    if "late_order_count" in weights:
        return sum(
            completed[order.id] > due_ticks[order.id]
            for order in orders if order.id in completed
        )
    weighted_tardiness = sum(
        max(0, completed[order.id] - due_ticks[order.id]) * order.priority
        for order in orders if order.id in completed
    )
    return (
        weighted_tardiness * weights["weighted_tardiness"]
        + sum(completed.values()) * weights["total_completion"]
        + max(completed.values(), default=0) * weights["makespan"]
        + furnace_runs * weights["furnace_run"] * grid.ticks_per_hour
    )


def schedule_objective_value(
    orders, operations, *, objective_profile: ObjectiveProfile,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> int:
    """Score any generated plan, including the FIFO reference, on a solver objective."""
    completed: dict[str, int] = {}
    for op in operations:
        completed[op.work_order_id] = max(completed.get(op.work_order_id, 0), grid.hours_to_ticks(op.end_hour))
    due_ticks = {order.id: grid.due_tick(order.due_date_hours) for order in orders}
    return _objective_score(
        orders, completed, due_ticks, OBJECTIVE_WEIGHTS[objective_profile], _furnace_runs(operations), grid,
    )


# Furnace hold windows tried as extra dispatch candidates (hours). Each adds one
# dispatch pass per ranking, so they are skipped above FURNACE_HOLD_ORDER_LIMIT
# orders to keep large solves fast (about 0.8 s at 600 orders, then superlinear).
FURNACE_HOLD_HOURS = (2, 4, 8)
# Waiting this long only pays when furnace runs are the main cost.
LONG_FURNACE_HOLD_HOURS = (16, 32, 64)
FURNACE_HOLD_ORDER_LIMIT = 600


# Trial plans the furnace-sharing step may build, counted in orders so large workloads try fewer.
FURNACE_SHARING_ORDER_BUDGET = 6_000


def _share_furnace_runs(plan, orders, available, parts_by_id, durations, weights, due_ticks, grid, build):
    """Combine furnace runs of one recipe while the plan's objective keeps improving.

    ``plan`` is (score, operations, completed ticks) and ``build(shared_runs)`` returns another
    such plan, or None when a lot would miss its run. Each trial makes the lots of two runs
    wait for each other and rebuilds the whole plan, so queues after sintering are priced in.
    Trials are ranked by an estimate and capped by a work budget, never by the clock.
    """
    order_map = {order.id: order for order in orders}
    run_cost = weights["furnace_run"] * grid.ticks_per_hour
    furnaces, cycle, group_of = {}, {}, {}
    for order in orders:
        part = parts_by_id[order.part_id]
        for stage, duration, plant in durations[order.id]:
            if stage == "Sintering":
                furnaces[order.id] = [
                    resource for resource in eligible_resources(available, part, stage, plant=plant)
                    if continuous_feed(resource) is None
                    and not (stage == order.current_stage and order.locked_resource_id not in (None, "", resource.id))
                ]
                cycle[order.id], group_of[order.id] = duration, (part.sintering_recipe_id, plant)

    def combine(members, ready):
        load = sum(order_map[order_id].quantity for order_id in members)
        shared = [
            resource for resource in furnaces[members[0]]
            if resource.capacity_units >= load and all(resource in furnaces[order_id] for order_id in members)
        ]
        return shared and {
            "furnaces": shared, "load": load, "members": members,
            "duration": max(cycle[order_id] for order_id in members),
            "ready": max(ready[order_id] for order_id in members),
        }

    trials = max(1, FURNACE_SHARING_ORDER_BUDGET // max(1, len(orders)))
    rejected: set[frozenset] = set()
    while trials > 0:
        score, operations, completed = plan
        runs, ready, previous_end = {}, {}, {}
        for op in operations:
            if op.stage == "Sintering" and op.batch_id is not None:
                order = order_map[op.work_order_id]
                arrival = previous_end.get(order.id, 0) + transfer_ticks(order, op.stage, grid)
                if op.stage == order.current_stage:
                    arrival = max(arrival, grid.hours_to_ticks(order.locked_until_hour))
                ready[order.id] = arrival
                runs.setdefault((op.resource_id, op.batch_id), []).append(op)
            previous_end[op.work_order_id] = grid.hours_to_ticks(op.end_hour)
        by_group: dict[tuple, list] = {}
        for members in runs.values():
            by_group.setdefault(group_of[members[0].work_order_id], []).append(members)
        options = []
        for group in by_group.values():
            group.sort(key=lambda members: (members[0].start_hour, members[0].work_order_id))
            for index, first in enumerate(group):
                for second in group[index + 1:]:
                    lots = [op.work_order_id for op in (*first, *second)]
                    key = frozenset(lots)
                    if key in rejected or not (run := combine(lots, ready)):
                        continue
                    # Estimate: one run saved, against every member leaving when the shared run ends.
                    end = max(run["ready"], grid.hours_to_ticks(first[0].start_hour)) + run["duration"]
                    cost = 0
                    for op in (*first, *second):
                        order = order_map[op.work_order_id]
                        shift = end - grid.hours_to_ticks(op.end_hour)
                        late_by = [max(0, finish - due_ticks[order.id])
                                   for finish in (completed[order.id], completed[order.id] + shift)]
                        cost += shift * weights["total_completion"]
                        cost += (late_by[1] - late_by[0]) * order.priority * weights["weighted_tardiness"]
                    if cost < run_cost:
                        options.append((cost, sorted(lots), key, run))
        improved = False
        for _, _, key, run in sorted(options, key=lambda option: option[:2]):
            if trials <= 0:
                break
            trials -= 1
            assignment = {
                op.work_order_id: shared
                for members in runs.values()
                if key.isdisjoint(op.work_order_id for op in members)
                and (shared := combine([op.work_order_id for op in members], ready))
                for op in members
            }
            assignment.update(dict.fromkeys(run["members"], run))
            candidate = build(assignment)
            if candidate is not None and candidate[0] < score:
                plan, improved = candidate, True
                break
            rejected.add(key)
        if not improved:
            break
    return plan


def _least_furnace_runs(orders, available, parts_by_id, durations) -> int:
    """Runs no plan can avoid: each recipe's total quantity over its largest furnace, when only batch furnaces fit."""
    demand: dict[tuple[str, str | None], list] = {}
    for order in orders:
        part = parts_by_id[order.part_id]
        for stage, _, plant in durations[order.id]:
            if stage == "Sintering":
                group = demand.setdefault((part.sintering_recipe_id, plant), [0, 0, False])
                furnaces = eligible_resources(available, part, stage, plant=plant)
                group[0] += order.quantity
                group[1] = max(group[1], *(resource.capacity_units for resource in furnaces), 1)
                group[2] |= any(continuous_feed(resource) is not None for resource in furnaces)
    return sum(-(-quantity // capacity) for quantity, capacity, lane in demand.values() if not lane)


def _solve_scale_fallback(
    orders, available, parts_by_id, *, time_limit_seconds: float, objective_profile: ObjectiveProfile,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID, pins=(), source=(), calendar_coverage_hours: float | None = None,
    continuous=False, transport=None, transport_origin=None,
) -> ScheduleResult:
    """Score bounded dispatch candidates with the same objective as CP-SAT."""
    started = time.perf_counter()
    durations = {}
    for order in orders:
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        plants = stage_plants(order.plant, route, order.stage_transfers)
        durations[order.id] = [(stage, duration_ticks(order, part, stage, grid), plants[stage]) for stage in route]
    work = {
        order.id: sum(duration + transfer_ticks(order, stage, grid) for stage, duration, _ in durations[order.id])
        for order in orders
    }
    weights = OBJECTIVE_WEIGHTS[objective_profile]
    due_ticks = {order.id: grid.due_tick(order.due_date_hours) for order in orders}
    rankings = {
        "earliest_due": lambda order: (order.due_date_hours, -order.priority, work[order.id]),
        "priority_slack": lambda order: ((due_ticks[order.id] - work[order.id]) / max(1, order.priority), -order.priority),
        "shortest_work": lambda order: (work[order.id], due_ticks[order.id], -order.priority),
        # Critical ratio can surface orders whose remaining work is large
        # compared with their due-date slack; priority-first adds another
        # deterministic candidate for orders sharing similar deadlines.
        "critical_ratio": lambda order: (
            (due_ticks[order.id] - work[order.id]) / max(1, work[order.id]),
            -order.priority, due_ticks[order.id],
        ),
        "priority_first": lambda order: (-order.priority, due_ticks[order.id], work[order.id]),
        # The reference order, so dispatch always evaluates the FIFO sequence too.
        "fifo_order": lambda order: (order.wo_number,),
    }
    candidates = {
        policy: sorted(orders, key=lambda order: (*key(order), order.wo_number, order.id))
        for policy, key in rankings.items()
    }
    if continuous:
        candidates["continuous_recipe_groups"] = _group_continuous_recipes(
            candidates["earliest_due"], available, parts_by_id, durations,
        )

    def score_candidate(completed, furnace_runs):
        return _objective_score(orders, completed, due_ticks, weights, furnace_runs, grid)

    best = None
    retained = ()
    if pins:
        if not source:
            raise SchedulingError("Pinned dispatch plans need a complete, validated source schedule")
        retained = _pin_dependencies(durations, pins, source)
        completed = {}
        for op in source:
            end = grid.hours_to_ticks(op.end_hour)
            completed[op.work_order_id] = max(completed.get(op.work_order_id, 0), end)
        best = (score_candidate(completed, _furnace_runs(source)), source, "source_schedule")

    batch_furnaces = any(
        resource.stage == "Sintering" and continuous_feed(resource) is None for resource in available
    )
    variants = [(policy, ranked, 0) for policy, ranked in candidates.items()]
    if batch_furnaces and len(orders) <= FURNACE_HOLD_ORDER_LIMIT:
        long_holds = LONG_FURNACE_HOLD_HOURS if objective_profile == "fewer_furnace_runs" else ()
        variants.extend(
            (f"{policy}+hold{hold_hours}h", ranked, hold_hours * grid.ticks_per_hour)
            for hold_hours in (*FURNACE_HOLD_HOURS, *long_holds)
            for policy, ranked in candidates.items()
        )
    attempted = set()
    evaluated = int(bool(pins))
    # With fleet and dock capacity configured, every pass books its cross-plant moves.
    transport_note = None
    make_ledger = None
    moves = {
        (durations[order.id][index - 1][2], plant)
        for order in orders for index, (stage, _, plant) in enumerate(durations[order.id])
        if index and (order.stage_transfers or {}).get(stage) and durations[order.id][index - 1][2] != plant
    }
    if transport is not None and moves:
        horizon = MAX_PLANNING_HOURS * grid.ticks_per_hour
        if pins:
            transport_note = "Pinned dispatch plans keep fixed transfer times"
        else:
            try:
                probe = TransportLedger(transport, grid, transport_origin, horizon)
                for origin_plant, destination_plant in sorted(moves, key=str):
                    probe.check(origin_plant or "", destination_plant or "")
                def make_ledger():
                    return TransportLedger(transport, grid, transport_origin, horizon)
            except ValueError as exc:
                transport_note = str(exc)
    best_trips = 0
    best_ranked = None
    best_lateness = 0
    priority_of = {order.id: order.priority for order in orders}
    for policy, ranked, hold_ticks in variants:
        fingerprint = (tuple(order.id for order in ranked), hold_ticks)
        if fingerprint in attempted:
            continue
        attempted.add(fingerprint)
        ledger = make_ledger() if make_ledger else None
        try:
            operations, completed = _dispatch_orders(
                ranked, available, parts_by_id, durations, grid, retained, hold_ticks=hold_ticks, ledger=ledger,
            )
        except ValueError as exc:
            if ledger is None:
                raise
            transport_note = str(exc)
            ledger = None
            operations, completed = _dispatch_orders(
                ranked, available, parts_by_id, durations, grid, retained, hold_ticks=hold_ticks,
            )
        if (
            pins and calendar_coverage_hours is not None
            and grid.ticks_to_hours(max(completed.values(), default=0)) > calendar_coverage_hours
        ):
            continue
        score = score_candidate(completed, _furnace_runs(operations))
        evaluated += 1
        # Equal scores: prefer less lateness, which the late-order count does not see.
        lateness = sum(max(0, end - due_ticks[order_id]) * priority_of[order_id] for order_id, end in completed.items())
        if best is None or (score, lateness) < (best[0], best_lateness):
            best_lateness = lateness
            best = (score, operations, policy)
            best_ranked, best_completed = ranked, completed
            best_trips = ledger.trips if ledger is not None else 0
    assert best is not None
    score, operations, policy = best
    if weights.get("furnace_run") and batch_furnaces and not pins and len(orders) <= FURNACE_HOLD_ORDER_LIMIT:
        def build(shared_runs):
            nonlocal evaluated
            ledger = make_ledger() if make_ledger and not transport_note else None
            try:
                operations, completed = _dispatch_orders(
                    best_ranked, available, parts_by_id, durations, grid, ledger=ledger, shared_runs=shared_runs,
                )
            except (_LateForSharedRun, ValueError):
                return None
            evaluated += 1
            trips[id(operations)] = ledger.trips if ledger is not None else 0
            return score_candidate(completed, _furnace_runs(operations)), operations, completed

        trips = {id(operations): best_trips}
        improved, operations, _ = _share_furnace_runs(
            (score, operations, best_completed), orders, available, parts_by_id, durations, weights, due_ticks, grid, build,
        )
        if improved < score:
            score, policy, best_trips = improved, f"{policy}+shared_runs", trips[id(operations)]
    if pins:
        operations = sorted(
            (replace(op, delay_reason=None) for op in operations),
            key=lambda op: (op.work_order_id, op.start_hour),
        )

    metrics, late_ids, completions = calculate_metrics(orders, available, operations)
    explanations = explain_waits(orders, available, operations, late_ids, grid)
    metrics["solver_status"] = "HEURISTIC_SCALE_FALLBACK"
    metrics["cp_sat_status"] = "NOT_RUN_SCALE_FALLBACK"
    if continuous:
        metrics["solver_status"] = "HEURISTIC_CONTINUOUS_FURNACE"
        metrics["cp_sat_status"] = "NOT_RUN_CONTINUOUS_FURNACE"
    metrics["solver_time_limit_seconds"] = max(0.0, time_limit_seconds)
    metrics["solver_wall_time_seconds"] = round(time.perf_counter() - started, 3)
    metrics["objective_value"] = score
    # Let each route start at zero on unconstrained resources. Operation
    # durations and transfers between stages still apply to every feasible plan.
    optimistic_completion = {
        order.id: durations[order.id][0][1] + sum(
            duration + transfer_ticks(order, stage, grid)
            for stage, duration, _ in durations[order.id][1:]
        )
        for order in orders
    }
    lower_bound = score_candidate(optimistic_completion, _least_furnace_runs(orders, available, parts_by_id, durations))
    metrics["objective_lower_bound"] = lower_bound
    metrics["optimality_gap_pct"] = 100 * (score - lower_bound) / max(1, score)
    metrics["objective_profile"] = objective_profile
    metrics["dispatch_policy"] = policy
    metrics["dispatch_candidates"] = evaluated
    metrics["transport_constrained"] = best_trips > 0
    if best_trips:
        metrics["transport_trips_modeled"] = best_trips
    if transport_note:
        metrics["transport_note"] = transport_note
    if pins:
        metrics["dispatch_retained_operations"] = len(retained)
    return ScheduleResult("INDOFLOW_OPTIMIZED", operations, metrics, late_ids, completions, explanations)


MAX_LANE_LOTS = 60


def continuous_lanes_need_dispatch(orders, resources, parts_by_id, pins=()) -> bool:
    """True when eligible continuous lanes appear in a form the CP-SAT lane model does not cover.

    CP-SAT models lanes for debinding and sintering, including sintering lots that may use
    either a batch furnace or a lane. Pins, locks on a lane and lanes with more than
    MAX_LANE_LOTS candidate lots stay with the dispatch heuristic.
    """
    lanes = {resource.id: resource for resource in resources
             if resource.status == "ACTIVE" and continuous_feed(resource) is not None}
    if not lanes:
        return False
    if pins:
        return True
    lots_per_lane: dict[str, int] = {}
    for order in orders:
        if order.status.upper() in UNSCHEDULABLE_ORDER_STATUSES:
            continue
        if order.locked_resource_id in lanes:
            return True
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        for stage, plant in stage_plants(order.plant, route, order.stage_transfers).items():
            candidates = eligible_resources(resources, part, stage, plant=plant, quantity=order.quantity)
            lane_candidates = [resource for resource in candidates if resource.id in lanes]
            for resource in lane_candidates:
                lots_per_lane[resource.id] = lots_per_lane.get(resource.id, 0) + 1
                if lots_per_lane[resource.id] > MAX_LANE_LOTS:
                    return True
    return False


def _add_lane_constraints(model, resource, lots, grid: PlanningGrid) -> None:
    """Constrain the optional lots assigned to one continuous lane.

    Each lot is (use, start, end, duration, quantity, recipe). Pairwise rules are
    stricter than the validator's consecutive checks, so every solution passes it.
    """
    cadence = max(1, grid.minutes_to_ticks(continuous_feed(resource)))
    setup = grid.minutes_to_ticks(resource.setup_changeover_mins)
    name = _safe_name(resource.id)
    model.AddNoOverlap([
        model.NewOptionalFixedSizeIntervalVar(start, cadence, use, f"lane_feed_{name}_{index}")
        for index, (use, start, _, _, _, _) in enumerate(lots)
    ])
    model.AddCumulative(
        [model.NewOptionalIntervalVar(start, duration, end, use, f"lane_res_{name}_{index}")
         for index, (use, start, end, duration, _, _) in enumerate(lots)],
        [quantity for _, _, _, _, quantity, _ in lots],
        resource.capacity_units,
    )
    blackouts = setup > 0 and bool(getattr(resource, "blackout_windows", None))
    for i, (use_i, start_i, end_i, duration_i, _, recipe_i) in enumerate(lots):
        for j in range(i + 1, len(lots)):
            use_j, start_j, end_j, duration_j, _, recipe_j = lots[j]
            gap = setup if recipe_i != recipe_j else 0
            if duration_i == duration_j and gap == 0:
                continue
            first = model.NewBoolVar(f"lane_order_{name}_{i}_{j}")
            model.Add(end_i + gap <= start_j).OnlyEnforceIf([first, use_i, use_j])
            model.Add(end_j + gap <= start_i).OnlyEnforceIf([first.Not(), use_i, use_j])
            if gap and blackouts:
                # The later lot of a recipe change sets up outside blackouts.
                for later, start, order in ((j, start_j, first), (i, start_i, first.Not())):
                    active = model.NewBoolVar(f"lane_change_{name}_{i}_{j}_{later}")
                    model.AddBoolOr([order.Not(), use_i.Not(), use_j.Not(), active])
                    _add_blackout_constraints(
                        model, start - setup, start, resource, active, f"lane_setup_{name}_{i}_{j}_{later}", grid,
                    )


def uses_continuous_furnace(orders, resources, parts_by_id) -> bool:
    lanes = [resource for resource in resources if resource.status == "ACTIVE" and continuous_feed(resource) is not None]
    if not lanes:
        return False
    for order in orders:
        if order.status.upper() in UNSCHEDULABLE_ORDER_STATUSES:
            continue
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        locations = stage_plants(order.plant, route, order.stage_transfers)
        if any(eligible_resources(lanes, part, stage, plant=plant, quantity=order.quantity)
               for stage, plant in locations.items()):
            return True
    return False


def exceeds_cp_sat_model_budget(
    orders: list[OrderSpec], resources, parts_by_id: dict, *, down_resource_ids: set[str] | None = None,
) -> bool:
    """Bound model construction by eligible assignments, calendar windows and setup arcs."""
    down = down_resource_ids or set()
    stage_resources: dict[tuple[str, str | None], list] = {}
    for resource in resources:
        if resource.status == "ACTIVE" and resource.id not in down:
            stage_resources.setdefault((resource.stage, None), []).append(resource)
            if resource.plant is not None:
                stage_resources.setdefault((resource.stage, resource.plant), []).append(resource)

    units = 0
    setup_counts: dict[str, int] = {}
    setup_parts: dict[str, str] = {}
    mixed_setup_resources: set[str] = set()
    furnace_group_counts: dict[tuple[str, str | None], int] = {}
    for order in orders:
        if order.status.upper() in UNSCHEDULABLE_ORDER_STATUSES:
            continue
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        locations = stage_plants(order.plant, route, order.stage_transfers)
        units += 1 + len(locations)
        for stage, plant in locations.items():
            if stage == "Sintering":
                group = (part.sintering_recipe_id, plant)
                # Every pair of lots in this group may share a run: one literal, two linked times.
                previous = furnace_group_counts.get(group, 0)
                furnace_group_counts[group] = previous + 1
                units += 2 * previous
            candidates = eligible_resources(
                stage_resources.get((stage, plant), ()), part, stage, plant=plant, quantity=order.quantity,
            )
            for resource in candidates:
                if stage == order.current_stage and order.locked_resource_id and order.locked_resource_id != resource.id:
                    continue
                if stage == "Sintering" and resource.capacity_units < order.quantity:
                    continue
                units += 1 + len(getattr(resource, "blackout_windows", None) or [])
                if is_discrete_stage(stage) and resource.setup_changeover_mins > 0:
                    count = setup_counts.get(resource.id, 0) + 1
                    setup_counts[resource.id] = count
                    if resource.id in mixed_setup_resources:
                        units += 2 * count
                    elif setup_parts.setdefault(resource.id, part.id) != part.id:
                        mixed_setup_resources.add(resource.id)
                        units += count * (count + 1)
                if units > CP_SAT_MODEL_UNIT_BUDGET:
                    return True
        if units > CP_SAT_MODEL_UNIT_BUDGET:
            return True
    return False


def solve(
    orders: list[OrderSpec],
    resources,
    parts_by_id: dict,
    *,
    down_resource_ids: set[str] | None = None,
    time_limit_seconds: float = 5.0,
    objective_profile: ObjectiveProfile = "balanced",
    pinned_operations: tuple[OperationResult, ...] = (),
    pin_source_operations: tuple[OperationResult, ...] = (),
    calendar_coverage_hours: float | None = None,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID,
    deterministic: bool = False,
    transport=None,
    transport_origin=None,
) -> ScheduleResult:
    """Solve one schedule. Which lots share a furnace run, the run's furnace and
    its start are all decisions in CP-SAT; a run holds one recipe and never more
    than the furnace capacity. All other stage operations are optional machine
    intervals. The search starts from the best dispatch plan, and the better of
    the two plans is returned.
    """
    orders = [order for order in orders if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES]
    down = down_resource_ids or set()
    available = [
        resource for resource in resources
        if resource.status == "ACTIVE" and resource.id not in down
    ]
    pins = {(pin.work_order_id, pin.stage): pin for pin in pinned_operations}
    if len(pins) != len(pinned_operations):
        raise SchedulingError("Pins must refer to distinct operations")
    resource_map = {resource.id: resource for resource in resources}
    for pin in pinned_operations:
        requires_batch = pin.stage == "Sintering" and continuous_feed(resource_map.get(pin.resource_id)) is None
        if (pin.batch_id is not None) != requires_batch:
            raise SchedulingError("The pinned batch does not match the resource's furnace mode")
        if any(not grid.includes_hour(hour) for hour in (pin.start_hour, pin.end_hour)):
            raise SchedulingError(f"Pinned hours must match the {grid.step_minutes}-minute planning grid")
    continuous = uses_continuous_furnace(orders, available, parts_by_id)
    lanes_by_id = {resource.id: resource for resource in available if continuous_feed(resource) is not None}
    if (
        (continuous and continuous_lanes_need_dispatch(orders, available, parts_by_id, pinned_operations))
        or pin_source_operations or exceeds_cp_sat_model_budget(orders, available, parts_by_id)
    ):
        result = _solve_scale_fallback(
            orders, available, parts_by_id, time_limit_seconds=time_limit_seconds, objective_profile=objective_profile,
            grid=grid, pins=pinned_operations, source=pin_source_operations, calendar_coverage_hours=calendar_coverage_hours,
            continuous=continuous, transport=transport, transport_origin=transport_origin,
        )
        # Dispatch never reads the clock, so the same inputs give the same plan.
        result.metrics["search_mode"] = "dispatch"
        result.metrics["reproducible"] = True
        return result
    horizon_ticks = MAX_PLANNING_HOURS * grid.ticks_per_hour
    model = cp_model.CpModel()
    task_vars: dict[tuple[str, str], dict] = {}
    routes: dict[str, tuple[str, ...]] = {}
    plants_by_order: dict[str, dict[str, str | None]] = {}
    order_map = {order.id: order for order in orders}
    intervals_by_resource: dict[str, list] = {resource.id: [] for resource in available}
    intervals_by_tool: dict[str, list] = {}
    resource_lock_hours: dict[str, float] = {}
    for order in orders:
        if order.locked_resource_id and order.locked_until_hour > 0:
            resource_lock_hours[order.locked_resource_id] = max(
                resource_lock_hours.get(order.locked_resource_id, 0.0), order.locked_until_hour
            )
    for resource in available:
        # Lots overlap on a continuous lane, so lanes keep their closures as per-lot conditions.
        if resource.id in lanes_by_id:
            continue
        for index, (closed_from, closed_until) in enumerate(
            _closed_windows(resource, resource_lock_hours.get(resource.id, 0.0), grid)
        ):
            intervals_by_resource[resource.id].append(model.NewFixedSizeIntervalVar(
                closed_from, closed_until - closed_from, f"closed_{_safe_name(resource.id)}_{index}",
            ))

    # Create a start/end pair for each operation before linking precedence.
    for order in orders:
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        routes[order.id] = route
        plants_by_order[order.id] = stage_plants(order.plant, route, order.stage_transfers)
        for stage in route:
            start = model.NewIntVar(0, horizon_ticks, f"s_{order.id}_{_safe_name(stage)}")
            end = model.NewIntVar(0, horizon_ticks, f"e_{order.id}_{_safe_name(stage)}")
            duration = duration_ticks(order, part, stage, grid)
            # A lot that joins a longer furnace run leaves with that run, so its
            # end may be later than its own cycle.
            sinter_candidates = eligible_resources(
                available, part, stage, plant=plants_by_order[order.id][stage], quantity=order.quantity,
            ) if stage == "Sintering" and continuous else []
            lane_sintering = any(resource.id in lanes_by_id for resource in sinter_candidates)
            locked_here = stage == order.current_stage and bool(order.locked_resource_id)
            # A lot that may use a batch furnace or a lane decides in the model which to use.
            batch_sintering = stage == "Sintering" and not lane_sintering
            if lane_sintering and locked_here:
                lane_sintering = order.locked_resource_id in lanes_by_id
                batch_sintering = not lane_sintering
            elif lane_sintering:
                batch_sintering = any(resource.id not in lanes_by_id for resource in sinter_candidates)
            if batch_sintering:
                model.Add(end >= start + duration)
            else:
                model.Add(end == start + duration)
            task_vars[(order.id, stage)] = {
                "start": start,
                "end": end,
                "duration": duration,
                "assign": {},
                "lane_sintering": lane_sintering,
                "batch_sintering": batch_sintering,
            }

    if pins.keys() - task_vars.keys():
        raise SchedulingError("A pinned operation is missing from the current plan")

    # Non-furnace stages use a compatible active discrete resource. Optional
    # intervals enforce exclusive use of each press, oven, CNC, or station.
    # Continuous lanes collect their candidate lots for lane constraints instead.
    lane_lots: dict[str, list] = {}
    furnace_lots: dict[str, dict] = {}
    for order in orders:
        part = parts_by_id[order.part_id]
        for stage, plant in plants_by_order[order.id].items():
            if stage == "Sintering" and not task_vars[(order.id, stage)]["lane_sintering"]:
                continue
            task = task_vars[(order.id, stage)]
            candidates = eligible_resources(
                available, part, stage, plant=plant, quantity=order.quantity
            )
            if stage == "Sintering":
                candidates = [resource for resource in candidates if resource.id in lanes_by_id]
            if stage == order.current_stage and order.locked_resource_id:
                candidates = [resource for resource in candidates if resource.id == order.locked_resource_id]
                task["locked_until_tick"] = grid.hours_to_ticks(order.locked_until_hour)
                model.Add(task["start"] >= task["locked_until_tick"])
            if not candidates:
                compatible_but_undersized = (
                    stage == "Debinding"
                    and eligible_resources(available, part, stage, plant=plant)
                )
                reason = (
                    f"locked resource {order.locked_resource_id} is unavailable"
                    if stage == order.current_stage and order.locked_resource_id
                    else f"No compatible debinding vessel can hold {order.quantity} units"
                    if compatible_but_undersized
                    else "No active compatible resource"
                )
                raise SchedulingError(f"{reason} for {order.wo_number} at {stage}")
            choices = []
            for resource in candidates:
                use = model.NewBoolVar(f"use_{order.id}_{_safe_name(resource.id)}")
                interval = model.NewOptionalIntervalVar(
                    task["start"], task["duration"], task["end"], use,
                    f"iv_{order.id}_{_safe_name(resource.id)}",
                )
                task["assign"][resource.id] = use
                if resource.id in lanes_by_id:
                    lane_lots.setdefault(resource.id, []).append((
                        use, task["start"], task["end"], task["duration"], order.quantity,
                        continuous_recipe(part, stage),
                    ))
                    _add_blackout_constraints(model, task["start"], task["end"], resource, use, order.id, grid)
                else:
                    intervals_by_resource[resource.id].append(interval)
                if stage == "Molding" and part.tool_id:
                    intervals_by_tool.setdefault(part.tool_id, []).append(interval)
                choices.append(use)
            if not task["batch_sintering"]:
                model.AddExactlyOne(choices)
            pin = pins.get((order.id, stage))
            if pin is not None:
                assignment = task["assign"].get(pin.resource_id)
                if assignment is None:
                    raise SchedulingError("A pinned resource is ineligible for its operation")
                start_tick = grid.hours_to_ticks(pin.start_hour)
                end_tick = grid.hours_to_ticks(pin.end_hour)
                model.Add(task["start"] == start_tick)
                model.Add(task["end"] == end_tick)
                model.Add(assignment == 1)

    for tool_id, tool_intervals in intervals_by_tool.items():
        model.AddNoOverlap(tool_intervals)
    for resource_id, lots in lane_lots.items():
        _add_lane_constraints(model, lanes_by_id[resource_id], lots, grid)

    # Lots of one recipe and plant may share a furnace run, and the model decides
    # which do. The longest lot of a run leads it (ties follow the ranking below):
    # it sets the run length and books the furnace. Every other member joins it.
    furnace_groups: dict[tuple[str, str | None], list[str]] = {}
    pinned_cycles: dict[tuple[str, str, float, float], list[str]] = {}
    for order in orders:
        sinter_task = task_vars.get((order.id, "Sintering"))
        if not sinter_task or not sinter_task["batch_sintering"]:
            continue
        group = (parts_by_id[order.part_id].sintering_recipe_id, plants_by_order[order.id]["Sintering"])
        pin = pins.get((order.id, "Sintering"))
        if pin is not None and pin.batch_id is not None:
            members = pinned_cycles.setdefault((pin.batch_id, pin.resource_id, pin.start_hour, pin.end_hour), [])
            if members and furnace_lots[members[0]]["group"] != group:
                raise SchedulingError("A pinned furnace batch must share one recipe and plant")
            members.append(order.id)
            furnace_lots[order.id] = {"group": group, "pin": pin}
        else:
            furnace_groups.setdefault(group, []).append(order.id)

    for (batch_id, resource_id, start_hour, end_hour), members in pinned_cycles.items():
        recipe_id, plant = furnace_lots[members[0]]["group"]
        load = sum(order_map[order_id].quantity for order_id in members)
        furnaces = [
            resource for resource in available if resource.id == resource_id and resource.capacity_units >= load
        ]
        start_tick, end_tick = grid.hours_to_ticks(start_hour), grid.hours_to_ticks(end_hour)
        for order_id in members:
            order = order_map[order_id]
            if order.current_stage == "Sintering" and (
                (order.locked_resource_id and order.locked_resource_id != resource_id)
                or grid.hours_to_ticks(order.locked_until_hour) > start_tick
            ):
                raise SchedulingError("A pinned furnace batch conflicts with a work order lock")
            furnaces = eligible_resources(furnaces, parts_by_id[order.part_id], "Sintering", plant=plant)
        if not furnaces:
            raise SchedulingError("A pinned furnace cannot process every member or the total batch load")
        duration = max(task_vars[(order_id, "Sintering")]["duration"] for order_id in members)
        if end_tick - start_tick != duration:
            raise SchedulingError("A pinned furnace batch has a different cycle duration")
        for order_id in members:
            model.Add(task_vars[(order_id, "Sintering")]["start"] == start_tick)
            model.Add(task_vars[(order_id, "Sintering")]["end"] == end_tick)
        intervals_by_resource[resource_id].append(
            model.NewFixedSizeIntervalVar(start_tick, duration, f"pinned_run_{_safe_name(resource_id)}_{start_tick}")
        )

    for group, order_ids in furnace_groups.items():
        recipe_id, plant = group
        order_ids.sort(key=lambda order_id: (
            -task_vars[(order_id, "Sintering")]["duration"], order_map[order_id].due_date_hours,
            -order_map[order_id].priority, order_map[order_id].wo_number,
        ))
        for index, order_id in enumerate(order_ids):
            order = order_map[order_id]
            task = task_vars[(order_id, "Sintering")]
            furnaces = {
                resource.id: resource for resource in eligible_resources(
                    available, parts_by_id[order.part_id], "Sintering", plant=plant, quantity=order.quantity,
                )
                if resource.id not in lanes_by_id and (
                    order.current_stage != "Sintering"
                    or not order.locked_resource_id or resource.id == order.locked_resource_id
                )
            }
            if not furnaces:
                raise SchedulingError(f"No compatible furnace has capacity for {order.quantity} parts of recipe {recipe_id}")
            leads = model.NewBoolVar(f"leads_{order_id}")
            books = {}
            for resource_id in furnaces:
                use = model.NewBoolVar(f"run_{order_id}_{_safe_name(resource_id)}")
                books[resource_id] = use
                intervals_by_resource[resource_id].append(model.NewOptionalIntervalVar(
                    task["start"], task["duration"], task["end"], use, f"run_iv_{order_id}_{_safe_name(resource_id)}",
                ))
            model.Add(sum(books.values()) == leads)
            joins = {}
            for leader_id in order_ids[:index]:
                leader = furnace_lots[leader_id]
                load = order.quantity + order_map[leader_id].quantity
                if not any(
                    resource_id in furnaces and resource.capacity_units >= load
                    for resource_id, resource in leader["furnaces"].items()
                ):
                    continue
                join = model.NewBoolVar(f"join_{order_id}_{leader_id}")
                leader_task = task_vars[(leader_id, "Sintering")]
                model.AddImplication(join, leader["leads"])
                model.Add(task["start"] == leader_task["start"]).OnlyEnforceIf(join)
                model.Add(task["end"] == leader_task["end"]).OnlyEnforceIf(join)
                for resource_id, use in leader["books"].items():
                    if resource_id not in furnaces:
                        model.AddBoolOr([join.Not(), use.Not()])
                joins[leader_id] = join
                leader["joined_by"].append((order.quantity, join))
            # Exactly one role: lead a run, join one, or use a continuous lane.
            model.AddExactlyOne([leads, *joins.values(), *task["assign"].values()])
            furnace_lots[order_id] = {
                "group": group, "furnaces": furnaces, "leads": leads, "books": books, "joins": joins, "joined_by": [],
            }
        for order_id in order_ids:
            lot = furnace_lots[order_id]
            if lot["joined_by"]:
                model.Add(
                    order_map[order_id].quantity * lot["leads"]
                    + sum(quantity * join for quantity, join in lot["joined_by"])
                    <= sum(lot["furnaces"][resource_id].capacity_units * use for resource_id, use in lot["books"].items())
                )

    # Stage precedence applies to each work order, including its selected
    # sintering batch interval.
    for order in orders:
        route = routes[order.id]
        for previous, following in zip(route, route[1:]):
            model.Add(
                task_vars[(order.id, following)]["start"]
                >= task_vars[(order.id, previous)]["end"] + transfer_ticks(order, following, grid)
            )

    # With fleet and dock capacity configured, each cross-plant move is a trip
    # that must hold a vehicle and dock slots between its two stages.
    joint_trips = 0
    transport_note = None
    if transport is not None:
        legs = []
        for order in orders:
            route = routes[order.id]
            plants = plants_by_order[order.id]
            for previous, following in zip(route, route[1:]):
                transfer = (order.stage_transfers or {}).get(following)
                if not transfer or plants[previous] == plants[following]:
                    continue
                legs.append(TransferLeg(
                    order.wo_number, following, plants[previous] or "", plants[following] or "",
                    grid.hours_to_ticks(transfer["hours"]),
                    transfer.get("loading_minutes", 0), transfer.get("unloading_minutes", 0),
                    task_vars[(order.id, previous)]["end"], task_vars[(order.id, following)]["start"],
                ))
        if legs:
            try:
                joint_trips = add_joint_transfers(model, legs, transport, grid, transport_origin, horizon_ticks)
            except ValueError as exc:
                transport_note = str(exc)

    # Resource exclusivity and transition setup. Circuits encode immediate
    # predecessor/successor setup gaps on each discrete resource.
    setup_circuits = {}
    for resource_id, intervals in intervals_by_resource.items():
        resource = resource_map[resource_id]
        if intervals:
            model.AddNoOverlap(intervals)
        if not is_discrete_stage(resource.stage) or resource.setup_changeover_mins <= 0:
            continue
        stage = resource.stage
        sequence_orders = [
            order.id for order in orders
            if (order.id, stage) in task_vars
            and resource_id in task_vars[(order.id, stage)]["assign"]
        ]
        if len({order_map[order_id].part_id for order_id in sequence_orders}) < 2:
            continue
        empty = model.NewBoolVar(f"seq_empty_{_safe_name(resource_id)}")
        sequence_uses = [task_vars[(order_id, stage)]["assign"][resource_id] for order_id in sequence_orders]
        model.Add(sum(sequence_uses) == 0).OnlyEnforceIf(empty)
        model.Add(sum(sequence_uses) >= 1).OnlyEnforceIf(empty.Not())
        arcs = [(0, 0, empty)]
        arc_vars = {}
        node_by_order = {order_id: index + 1 for index, order_id in enumerate(sequence_orders)}
        for order_id in sequence_orders:
            node = node_by_order[order_id]
            use = task_vars[(order_id, stage)]["assign"][resource_id]
            arcs.append((node, node, use.Not()))
            start_arc = model.NewBoolVar(f"seq_start_{resource_id}_{order_id}")
            end_arc = model.NewBoolVar(f"seq_end_{resource_id}_{order_id}")
            arcs.extend([(0, node, start_arc), (node, 0, end_arc)])
            arc_vars[(0, order_id)] = start_arc
            arc_vars[(order_id, 0)] = end_arc
        for first_id in sequence_orders:
            for second_id in sequence_orders:
                if first_id == second_id:
                    continue
                arc = model.NewBoolVar(f"seq_next_{resource_id}_{first_id}_{second_id}")
                arcs.append((node_by_order[first_id], node_by_order[second_id], arc))
                arc_vars[(first_id, second_id)] = arc
                first = task_vars[(first_id, stage)]
                second = task_vars[(second_id, stage)]
                first_part = parts_by_id[order_map[first_id].part_id]
                second_part = parts_by_id[order_map[second_id].part_id]
                setup_ticks = (
                    0 if first_part.id == second_part.id
                    else grid.minutes_to_ticks(resource.setup_changeover_mins)
                )
                model.Add(second["start"] >= first["end"] + setup_ticks).OnlyEnforceIf(arc)
        model.AddCircuit(arcs)
        setup_circuits[resource_id] = {
            "empty": empty,
            "orders": sequence_orders,
            "stage": stage,
            "arc_vars": arc_vars,
        }

    weights = OBJECTIVE_WEIGHTS[objective_profile]
    late_vars = {}
    late_order_vars = {}
    end_vars = []
    objective_terms = []
    for order in orders:
        route = routes[order.id]
        if not route:
            continue
        completion = task_vars[(order.id, route[-1])]["end"]
        due_ticks = grid.due_tick(order.due_date_hours)
        late = model.NewIntVar(0, horizon_ticks + max(0, -due_ticks), f"late_{order.id}")
        model.AddMaxEquality(late, [completion - due_ticks, model.NewConstant(0)])
        late_vars[order.id] = late
        if "late_order_count" in weights:
            late_order = model.NewBoolVar(f"late_order_{order.id}")
            model.Add(completion > due_ticks).OnlyEnforceIf(late_order)
            model.Add(completion <= due_ticks).OnlyEnforceIf(late_order.Not())
            late_order_vars[order.id] = late_order
        end_vars.append(completion)
        if "late_order_count" not in weights:
            objective_terms.append(late * order.priority * weights["weighted_tardiness"])
            objective_terms.append(completion * weights["total_completion"])
    makespan = model.NewIntVar(0, horizon_ticks, "makespan")
    if end_vars:
        model.AddMaxEquality(makespan, end_vars)
    if "late_order_count" in weights:
        objective_terms.extend(late_order_vars.values())
    else:
        objective_terms.append(makespan * weights["makespan"])
        run_cost = weights["furnace_run"] * grid.ticks_per_hour
        objective_terms.extend(lot["leads"] * run_cost for lot in furnace_lots.values() if "leads" in lot)
        objective_terms.append(len(pinned_cycles) * run_cost)
    model.Minimize(sum(objective_terms))

    # Start from the best dispatch plan, so the search opens with a feasible schedule
    # and only has to improve on it.
    start_plan = _solve_scale_fallback(
        orders, available, parts_by_id, time_limit_seconds=time_limit_seconds, objective_profile=objective_profile,
        grid=grid, calendar_coverage_hours=calendar_coverage_hours, continuous=continuous,
        transport=transport, transport_origin=transport_origin,
    )
    planned = {(op.work_order_id, op.stage): op for op in start_plan.operations}
    planned.update(pins)
    planned_ticks = {
        key: (grid.hours_to_ticks(op.start_hour), grid.hours_to_ticks(op.end_hour)) for key, op in planned.items()
    }
    for key, task in task_vars.items():
        start, end = planned_ticks[key]
        model.AddHint(task["start"], start)
        model.AddHint(task["end"], end)
        for resource_id, use in task["assign"].items():
            model.AddHint(use, int(resource_id == planned[key].resource_id))
    run_leaders: dict[tuple, str] = {}
    for order_ids in furnace_groups.values():
        for order_id in order_ids:  # In ranking order, so the first member seen leads its run.
            op, lot = planned[(order_id, "Sintering")], furnace_lots[order_id]
            leader_id = None
            if op.resource_id not in lanes_by_id:
                leader_id = run_leaders.setdefault((op.resource_id, op.batch_id), order_id)
            model.AddHint(lot["leads"], int(leader_id == order_id))
            for resource_id, use in lot["books"].items():
                model.AddHint(use, int(leader_id == order_id and resource_id == op.resource_id))
            for other_id, join in lot["joins"].items():
                model.AddHint(join, int(other_id == leader_id))
    for resource_id, circuit in setup_circuits.items():
        stage = circuit["stage"]
        sequence = sorted(
            (order_id for order_id in circuit["orders"] if planned[(order_id, stage)].resource_id == resource_id),
            key=lambda order_id: planned_ticks[(order_id, stage)],
        )
        selected_arcs = set()
        if sequence:
            selected_arcs.add((0, sequence[0]))
            selected_arcs.update(zip(sequence, sequence[1:]))
            selected_arcs.add((sequence[-1], 0))
        model.AddHint(circuit["empty"], int(not sequence))
        for arc_key, arc in circuit["arc_vars"].items():
            model.AddHint(arc, int(arc_key in selected_arcs))
    # The makespan follows from the rest and stays unhinted: OR-Tools 9.15 aborts the whole
    # process when interleaved workers stop just after loading a hint with nothing missing.
    for order in orders:
        route = routes[order.id]
        if not route:
            continue
        completion = planned_ticks[(order.id, route[-1])][1]
        lateness = max(0, completion - grid.due_tick(order.due_date_hours))
        model.AddHint(late_vars[order.id], lateness)
        if order.id in late_order_vars:
            model.AddHint(late_order_vars[order.id], int(lateness > 0))

    cp_solver = cp_model.CpSolver()
    effective_time_limit = max(0.1, min(time_limit_seconds, MAX_SOLVER_SECONDS))
    cp_solver.parameters.random_seed = CP_SAT_RANDOM_SEED
    # Repeated presolve rounds and probing took longer than finding a first plan and
    # rarely changed these models, so the time goes to the search instead.
    cp_solver.parameters.max_presolve_iterations = 1
    cp_solver.parameters.cp_model_probing_level = 0
    clock_stopped = threading.Event()
    if deterministic:
        # An interleaved search with a work limit returns the same solution on every run with
        # the same model and runtime. OR-Tools does not say which limit ended a search, so the
        # clock is kept outside it and the flag is exact.
        cp_solver.parameters.num_search_workers = 1
        cp_solver.parameters.interleave_search = True
        cp_solver.parameters.ignore_subsolvers.extend(DETERMINISTIC_SKIPPED_SEARCHES)
        cp_solver.parameters.max_deterministic_time = effective_time_limit * DETERMINISTIC_WORK_PER_SECOND

        def stop_on_clock() -> None:
            clock_stopped.set()
            cp_solver.StopSearch()

        safety_stop = threading.Timer(deterministic_wall_seconds(effective_time_limit), stop_on_clock)
        safety_stop.daemon = True
        safety_stop.start()
        try:
            status = cp_solver.Solve(model)
        finally:
            safety_stop.cancel()
    else:
        cp_solver.parameters.num_search_workers = CP_SAT_SEARCH_WORKERS
        cp_solver.parameters.max_time_in_seconds = effective_time_limit
        status = cp_solver.Solve(model)
    if status == cp_model.INFEASIBLE or status == cp_model.MODEL_INVALID:
        raise SchedulingError(f"CP-SAT could not find a schedule (status={cp_solver.StatusName(status)})")
    found_plan = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    # Reproducible only when the search ended on proof or on its work limit, never on the clock.
    reproducible = deterministic and not clock_stopped.is_set()

    def keep_start_plan(note: str | None = None) -> ScheduleResult:
        start_plan.metrics.update(
            solver_status="HEURISTIC_FALLBACK", cp_sat_status=cp_solver.StatusName(status),
            solver_time_limit_seconds=effective_time_limit, solver_wall_time_seconds=round(cp_solver.WallTime(), 3),
            search_mode="deterministic" if deterministic else "parallel_time_limit", reproducible=reproducible,
            objective_lower_bound=None, optimality_gap_pct=None,
        )
        if note:
            start_plan.metrics["continuous_note"] = note
        return start_plan

    if not found_plan:
        starts = {(op.work_order_id, op.stage): op for op in start_plan.operations}
        if any(
            (starts[key].resource_id, starts[key].start_hour, starts[key].end_hour)
            != (pin.resource_id, pin.start_hour, pin.end_hour)
            for key, pin in pins.items()
        ):
            raise SchedulingError("The solver did not find a schedule that preserves every pin within the time limit")
        return keep_start_plan()

    # Number each group's furnace runs in start order.
    runs: dict[tuple, dict[str, tuple[int, str]]] = {}
    for order_id, lot in furnace_lots.items():
        start_tick = cp_solver.Value(task_vars[(order_id, "Sintering")]["start"])
        if "pin" in lot:
            runs.setdefault(lot["group"], {})[order_id] = (start_tick, lot["pin"].resource_id)
            continue
        leader_id = next((other for other, join in lot["joins"].items() if cp_solver.Value(join)), order_id)
        resource_id = next(
            (rid for rid, use in furnace_lots[leader_id]["books"].items() if cp_solver.Value(use)), None,
        )
        if resource_id is not None:  # None: the lot runs on a continuous lane.
            runs.setdefault(lot["group"], {})[order_id] = (start_tick, resource_id)
    batch_ids: dict[str, tuple[str, str]] = {}
    for (recipe_id, plant), placements in runs.items():
        numbers = {placement: number for number, placement in enumerate(sorted(set(placements.values())), start=1)}
        label = _safe_name(f"{recipe_id}@@{plant or ''}")
        for order_id, placement in placements.items():
            batch_ids[order_id] = (placement[1], f"{label}-{numbers[placement]:03d}")

    ops_by_order: dict[str, list[OperationResult]] = {order.id: [] for order in orders}
    for order in orders:
        for stage in routes[order.id]:
            task = task_vars[(order.id, stage)]
            if stage == "Sintering" and order.id in batch_ids:
                resource_id, batch_id = batch_ids[order.id]
            else:
                resource_id = next(rid for rid, use in task["assign"].items() if cp_solver.Value(use))
                batch_id = None
            ops_by_order[order.id].append(OperationResult(
                work_order_id=order.id,
                resource_id=resource_id,
                stage=stage,
                start_hour=grid.ticks_to_hours(cp_solver.Value(task["start"])),
                end_hour=grid.ticks_to_hours(cp_solver.Value(task["end"])),
                batch_id=batch_id,
            ))

    all_ops = [op for order in orders for op in ops_by_order[order.id]]
    metrics, late_ids, completions = calculate_metrics(orders, resources, all_ops)
    explanations = explain_waits(orders, resources, all_ops, late_ids, grid)
    metrics["solver_status"] = metrics["cp_sat_status"] = cp_solver.StatusName(status)
    metrics["solver_time_limit_seconds"] = effective_time_limit
    metrics["solver_wall_time_seconds"] = round(cp_solver.WallTime(), 3)
    metrics["search_mode"] = "deterministic" if deterministic else "parallel_time_limit"
    metrics["transport_constrained"] = bool(joint_trips)
    if joint_trips:
        metrics["transport_trips_modeled"] = joint_trips
    if transport_note:
        metrics["transport_note"] = transport_note
    metrics["reproducible"] = reproducible
    metrics["objective_profile"] = objective_profile
    # Score the plan actually returned. CP-SAT 9.15 can report an objective
    # from an earlier solution than the one its variable values describe.
    achieved = schedule_objective_value(orders, all_ops, objective_profile=objective_profile, grid=grid)
    lower_bound = cp_solver.BestObjectiveBound()
    metrics["objective_value"] = achieved
    metrics["objective_lower_bound"] = lower_bound
    metrics["optimality_gap_pct"] = 100 * max(0, achieved - lower_bound) / max(1, abs(achieved))
    if lane_lots:
        # Lanes are the newest part of the model: check the plan independently and
        # use the proven dispatch lane logic if it ever disagrees.
        from validator import ScheduleValidationError, validate_schedule_rows

        try:
            validate_schedule_rows(all_ops, orders, list(parts_by_id.values()), available, grid=grid)
        except ScheduleValidationError as exc:
            return keep_start_plan(f"The CP-SAT lane plan failed independent validation ({exc}); dispatch was used")
        metrics["continuous_lanes_modeled"] = len(lane_lots)
    # The lane rules here are stricter than the validator's, and a search can stop before it
    # has loaded its starting plan, so the dispatch plan can score better. Keep the better one.
    if not pins and start_plan.metrics["objective_value"] < achieved:
        return keep_start_plan("The dispatch lane plan scored better than the CP-SAT lane model" if lane_lots else None)
    return ScheduleResult("INDOFLOW_OPTIMIZED", all_ops, metrics, late_ids, completions, explanations)
