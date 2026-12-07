"""Constraint-aware multi-stage scheduling with Google OR-Tools CP-SAT."""

from __future__ import annotations

import os
import re
import time
from dataclasses import replace
from typing import Literal

from ortools.sat.python import cp_model

from domain import (
    DEFAULT_PLANNING_GRID, MAX_PLANNING_HOURS, UNSCHEDULABLE_ORDER_STATUSES, ContinuousFurnaceLane,
    OperationResult, OrderSpec, PlanningGrid, continuous_feed, duration_ticks, eligible_resources,
    continuous_recipe, is_discrete_stage, route_for, stage_plants, transfer_ticks,
)
from schedule_utils import ScheduleResult, calculate_metrics
from transport_capacity import TransferLeg, TransportLedger, add_joint_transfers

MAX_SOLVER_SECONDS = 1.8  # Leave time for model construction and API serialization.
CP_SAT_MODEL_UNIT_BUDGET = 30_000
CP_SAT_SEARCH_WORKERS = 4
CP_SAT_RANDOM_SEED = 29
# Deterministic search counts solver work, not seconds. Its wall-clock cap is
# a safety stop; a run that reaches it is recorded as not reproducible.
DETERMINISTIC_WALL_FACTOR = 4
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
ObjectiveProfile = Literal["balanced", "due_dates", "earlier_completion", "on_time_delivery"]
OBJECTIVE_WEIGHTS: dict[ObjectiveProfile, dict[str, int]] = {
    "balanced": {"weighted_tardiness": 1000, "total_completion": 6, "makespan": 80},
    "due_dates": {"weighted_tardiness": 4000, "total_completion": 6, "makespan": 40},
    "earlier_completion": {"weighted_tardiness": 250, "total_completion": 30, "makespan": 160},
    # A deliberately separate objective: minimize the number of late orders.
    # It does not trade an extra late order for fewer late hours elsewhere.
    "on_time_delivery": {"late_order_count": 1},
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


def _greedy_schedule_hints(orders, parts_by_id, resources, task_vars, routes, batch_records, batch_resource, grid: PlanningGrid):
    """Create a feasible list-schedule to seed CP-SAT's search."""
    order_map = {order.id: order for order in orders}
    order_nodes = {}
    node_orders: dict[tuple, set[str]] = {}
    predecessors: dict[tuple, dict[tuple, int]] = {}

    for key, batch in batch_records.items():
        node = ("batch", key[0], key[1])
        node_orders[node] = set(batch["orders"])
        predecessors[node] = {}
        for order_id in batch["orders"]:
            order_nodes[(order_id, "Sintering")] = node
    for order in orders:
        for stage in routes[order.id]:
            if stage == "Sintering" and (order.id, stage) in order_nodes:
                continue
            node = ("order", order.id, stage)
            order_nodes[(order.id, stage)] = node
            node_orders[node] = {order.id}
            predecessors[node] = {}
    for order in orders:
        route = routes[order.id]
        for previous, following in zip(route, route[1:]):
            edges = predecessors[order_nodes[(order.id, following)]]
            source = order_nodes[(order.id, previous)]
            edges[source] = max(edges.get(source, 0), transfer_ticks(order, following, grid))

    # Include every resource used by any operation, then initialize CNC setup state.
    resource_ids = set()
    for task in task_vars.values():
        resource_ids.update(task["assign"])
    for choices in batch_resource.values():
        resource_ids.update(choices)
    free_at = {resource_id: 0 for resource_id in resource_ids}
    resource_by_id = {resource.id: resource for resource in resources}

    completed: set[tuple] = set()
    times: dict[tuple, tuple[int, int, str]] = {}
    last_part: dict[str, str] = {}
    tool_free_at: dict[str, int] = {}
    for order in orders:
        if order.locked_resource_id and order.locked_until_hour > 0:
            free_at[order.locked_resource_id] = max(
                free_at.get(order.locked_resource_id, 0), grid.hours_to_ticks(order.locked_until_hour)
            )
    while len(completed) < len(node_orders):
        ready = [node for node in node_orders if node not in completed and predecessors[node].keys() <= completed]
        if not ready:
            raise SchedulingError("The work-order stage graph contains a cycle")

        def urgency(node):
            associated = [order_map[oid] for oid in node_orders[node]]
            return (
                min(order.due_date_hours for order in associated),
                -max(order.priority for order in associated),
                min(order.wip_age_hours for order in associated),
                str(node),
            )

        feasible_choices = []
        for candidate_node in ready:
            if candidate_node[0] == "batch":
                key = (candidate_node[1], candidate_node[2])
                candidates = list(batch_resource[key])
                duration = batch_records[key]["duration"]
            else:
                order_id, stage = candidate_node[1], candidate_node[2]
                candidates = list(task_vars[(order_id, stage)]["assign"])
                duration = task_vars[(order_id, stage)]["duration"]
                order = order_map[order_id]
                if stage == order.current_stage and order.locked_resource_id:
                    candidates = [item for item in candidates if item == order.locked_resource_id]
            predecessor_end = max(
                (times[pred][1] + lag for pred, lag in predecessors[candidate_node].items()), default=0
            )
            for resource_id in candidates:
                resource = resource_by_id[resource_id]
                setup = 0
                tool = None
                if candidate_node[0] == "order":
                    part = parts_by_id[order_map[candidate_node[1]].part_id]
                    if (
                        is_discrete_stage(candidate_node[2])
                        and resource_id in last_part
                        and last_part[resource_id] != part.id
                    ):
                        setup = grid.minutes_to_ticks(resource.setup_changeover_mins)
                    if candidate_node[2] == "Molding" and part.tool_id:
                        tool = part.tool_id
                earliest = max(predecessor_end, free_at[resource_id] + setup)
                if tool:
                    earliest = max(earliest, tool_free_at.get(tool, 0))
                if (
                    candidate_node[0] == "order"
                    and candidate_node[2] == order_map[candidate_node[1]].current_stage
                ):
                    earliest = max(earliest, grid.hours_to_ticks(order_map[candidate_node[1]].locked_until_hour))
                earliest = grid.next_open_tick(earliest, duration, resource)
                feasible_choices.append((
                    earliest, urgency(candidate_node), str(candidate_node), resource_id,
                    candidate_node, duration,
                ))
        if not feasible_choices:
            raise SchedulingError("No feasible resource remains for ready manufacturing operations")
        start, _, _, resource_id, node, duration = min(feasible_choices)
        end = start + duration
        times[node] = (start, end, resource_id)
        free_at[resource_id] = end
        if node[0] == "order" and is_discrete_stage(node[2]):
            part = parts_by_id[order_map[node[1]].part_id]
            last_part[resource_id] = part.id
        if node[0] == "order" and node[2] == "Molding":
            part = parts_by_id[order_map[node[1]].part_id]
            if part.tool_id:
                tool_free_at[part.tool_id] = end
        completed.add(node)
    return times, order_nodes


def _dispatch_orders(
    ordered_orders, available, parts_by_id, durations, grid: PlanningGrid, retained=(), hold_ticks: int = 0,
    ledger: TransportLedger | None = None,
):
    """Dispatch lots in ranked order.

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
    """
    free_at = {resource.id: 0 for resource in available}
    lanes = {
        resource.id: ContinuousFurnaceLane(resource, grid)
        for resource in available if continuous_feed(resource) is not None
    }
    resource_by_id = {resource.id: resource for resource in available}
    last_part: dict[str, str] = {}
    tool_free_at: dict[str, int] = {}
    # Batch-furnace runs created in this pass: a later lot with the same recipe
    # can join one when it is ready before the run starts, capacity remains and
    # its own cycle fits inside the run. Retained (pinned) runs stay as saved.
    furnace_runs: dict[str, list[dict]] = {}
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
            choices = []
            for resource in candidates:
                setup = 0
                if (
                    is_discrete_stage(stage)
                    and resource.id in last_part
                    and last_part[resource.id] != part.id
                ):
                    setup = grid.minutes_to_ticks(resource.setup_changeover_mins)
                start = max(ready, free_at[resource.id] + setup)
                if stage == order.current_stage:
                    start = max(start, grid.hours_to_ticks(order.locked_until_hour))
                if stage == "Molding" and part.tool_id:
                    start = max(start, tool_free_at.get(part.tool_id, 0))
                lane = lanes.get(resource.id)
                start = (
                    lane.next_start(start, duration, order.quantity, continuous_recipe(part, stage))
                    if lane else grid.next_open_tick(start, duration, resource)
                )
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
                    held = grid.next_open_tick(target, duration, resource_by_id[resource_id])
                    if held <= start + hold_ticks:
                        start = held
                end = start + duration
                batch_id = f"SCALE-{order.id}" if stage == "Sintering" and not lane else None
            if lane:
                lane.reserve(start, end, order.quantity, continuous_recipe(part, stage))
            elif joined is None:
                free_at[resource_id] = end
                if batch_id is not None:
                    furnace_runs.setdefault(resource_id, []).append({
                        "start": start, "end": end, "load": order.quantity,
                        "recipe": part.sintering_recipe_id, "batch_id": batch_id,
                    })
            if is_discrete_stage(stage):
                last_part[resource_id] = part.id
            if stage == "Molding" and part.tool_id:
                tool_free_at[part.tool_id] = end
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


def _objective_score(orders, completed: dict[str, int], due_ticks: dict[str, int], weights) -> int:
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
    )


def schedule_objective_value(
    orders, operations, *, objective_profile: ObjectiveProfile,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> int:
    """Score any generated plan, including the FIFO reference, on a solver objective."""
    completed: dict[str, int] = {}
    for op in operations:
        completed[op.work_order_id] = max(completed.get(op.work_order_id, 0), grid.hours_to_ticks(op.end_hour))
    due_ticks = {order.id: grid.hours_to_ticks(order.due_date_hours) for order in orders}
    return _objective_score(orders, completed, due_ticks, OBJECTIVE_WEIGHTS[objective_profile])


# Furnace hold windows tried as extra dispatch candidates (hours). Each adds one
# dispatch pass per ranking, so they are skipped above FURNACE_HOLD_ORDER_LIMIT
# orders to keep large solves fast (about 0.8 s at 600 orders, then superlinear).
FURNACE_HOLD_HOURS = (2, 4, 8)
FURNACE_HOLD_ORDER_LIMIT = 600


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
    due_ticks = {order.id: grid.hours_to_ticks(order.due_date_hours) for order in orders}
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

    def score_candidate(completed):
        return _objective_score(orders, completed, due_ticks, weights)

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
        best = (score_candidate(completed), source, "source_schedule")

    batch_furnaces = any(
        resource.stage == "Sintering" and continuous_feed(resource) is None for resource in available
    )
    variants = [(policy, ranked, 0) for policy, ranked in candidates.items()]
    if batch_furnaces and len(orders) <= FURNACE_HOLD_ORDER_LIMIT:
        variants.extend(
            (f"{policy}+hold{hold_hours}h", ranked, hold_hours * grid.ticks_per_hour)
            for hold_hours in FURNACE_HOLD_HOURS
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
        score = score_candidate(completed)
        evaluated += 1
        if best is None or score < best[0]:
            best = (score, operations, policy)
            best_trips = ledger.trips if ledger is not None else 0
    assert best is not None
    score, operations, policy = best
    if pins:
        operations = sorted(
            (replace(op, delay_reason=None) for op in operations),
            key=lambda op: (op.work_order_id, op.start_hour),
        )

    metrics, late_ids, completions = calculate_metrics(orders, available, operations)
    late_set = set(late_ids)
    resource_names = {resource.id: resource.name for resource in available}
    operations_by_order: dict[str, list[OperationResult]] = {}
    for operation in operations:
        operations_by_order.setdefault(operation.work_order_id, []).append(operation)
    explanations = {}
    for order in orders:
        order_ops = operations_by_order.get(order.id, ())
        previous_end = 0.0
        for op in order_ops:
            if op.start_hour - previous_end > 0.24:
                op.delay_reason = f"Queue on {op.stage} resource {resource_names[op.resource_id]}"
            op.is_late = order.id in late_set
            previous_end = op.end_hour
        if order.id in late_set:
            explanations[order.id] = next(
                (op.delay_reason for op in order_ops if op.delay_reason),
                "Capacity-constrained weighted-tardiness schedule",
            )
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
    lower_bound = score_candidate(optimistic_completion)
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
                # First-fit packing may scan every earlier order in this group.
                previous = furnace_group_counts.get(group, 0)
                furnace_group_counts[group] = previous + 1
                units += previous
            candidates = eligible_resources(
                stage_resources.get((stage, plant), ()), part, stage, plant=plant, quantity=order.quantity,
            )
            for resource in candidates:
                if stage == order.current_stage and order.locked_resource_id and order.locked_resource_id != resource.id:
                    continue
                if stage == "Sintering" and resource.capacity_units < order.quantity:
                    continue
                # A furnace candidate is counted per order, before compatible batches are packed.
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
    """Solve one schedule. Sintering lots and their furnace assignments are
    decisions in CP-SAT; lots share a recipe and cannot exceed chosen furnace
    capacity. All other stage operations are optional machine intervals.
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
    for resource_id, locked_until in resource_lock_hours.items():
        if resource_id in intervals_by_resource:
            lock_end = grid.hours_to_ticks(locked_until)
            intervals_by_resource[resource_id].append(
                model.NewIntervalVar(0, lock_end, lock_end, f"lock_{_safe_name(resource_id)}")
            )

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
            # Furnace orders share one batch end. Its common run time is
            # applied after recipe-compatible members are packed below.
            sinter_candidates = eligible_resources(
                available, part, stage, plant=plants_by_order[order.id][stage], quantity=order.quantity,
            ) if stage == "Sintering" and continuous else []
            lane_sintering = any(resource.id in lanes_by_id for resource in sinter_candidates)
            locked_here = stage == order.current_stage and bool(order.locked_resource_id)
            # A lot that may use a batch furnace or a lane decides in the model which to use.
            in_batch = None
            if lane_sintering and not locked_here and any(
                resource.id not in lanes_by_id for resource in sinter_candidates
            ):
                in_batch = model.NewBoolVar(f"in_batch_{order.id}")
            elif lane_sintering and locked_here:
                lane_sintering = order.locked_resource_id in lanes_by_id
            if stage != "Sintering" or (lane_sintering and in_batch is None):
                model.Add(end == start + duration)
            elif in_batch is not None:
                model.Add(end == start + duration).OnlyEnforceIf(in_batch.Not())
            task_vars[(order.id, stage)] = {
                "start": start,
                "end": end,
                "duration": duration,
                "assign": {},
                "intervals": {},
                "lane_sintering": lane_sintering,
                "in_batch": in_batch,
            }

    if pins.keys() - task_vars.keys():
        raise SchedulingError("A pinned operation is missing from the current plan")

    # Non-furnace stages use a compatible active discrete resource. Optional
    # intervals enforce exclusive use of each press, oven, CNC, or station.
    # Continuous lanes collect their candidate lots for lane constraints instead.
    lane_lots: dict[str, list] = {}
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
                task["intervals"][resource.id] = interval
                if resource.id in lanes_by_id:
                    lane_lots.setdefault(resource.id, []).append((
                        use, task["start"], task["end"], task["duration"], order.quantity,
                        continuous_recipe(part, stage),
                    ))
                else:
                    intervals_by_resource[resource.id].append(interval)
                _add_blackout_constraints(model, task["start"], task["end"], resource, use, order.id, grid)
                if stage == "Molding" and part.tool_id:
                    intervals_by_tool.setdefault(part.tool_id, []).append(interval)
                choices.append(use)
            if task.get("in_batch") is not None:
                model.Add(sum(choices) + task["in_batch"] == 1)
            else:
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

    # Consolidate recipe-compatible orders into capacity-safe batch groups.
    # The model still chooses the furnace and start time for every group; the
    # deterministic first-fit packing keeps orders with early due dates in the
    # earliest compatible lots while avoiding interchangeable empty slots.
    sinter_ids_by_recipe: dict[str, list[str]] = {}
    pinned_cycles_by_recipe: dict[str, dict[tuple[str, str, float, float], list[str]]] = {}
    recipe_by_cycle: dict[tuple[str, str, float, float], str] = {}
    for order in orders:
        sinter_task = task_vars.get((order.id, "Sintering"))
        if sinter_task and (not sinter_task["lane_sintering"] or sinter_task["in_batch"] is not None):
            part = parts_by_id[order.part_id]
            group = f"{part.sintering_recipe_id}@@{plants_by_order[order.id]['Sintering'] or ''}"
            sinter_ids_by_recipe.setdefault(group, []).append(order.id)
            pin = pins.get((order.id, "Sintering"))
            if pin is not None and pin.batch_id is not None:
                cycle = (pin.batch_id, pin.resource_id, pin.start_hour, pin.end_hour)
                if recipe_by_cycle.setdefault(cycle, group) != group:
                    raise SchedulingError("A pinned furnace batch must share one recipe and plant")
                pinned_cycles_by_recipe.setdefault(group, {}).setdefault(cycle, []).append(order.id)

    batch_resource: dict[tuple[str, int], dict[str, object]] = {}
    order_batch_slots: dict[str, tuple[str, int]] = {}
    batch_records: dict[tuple[str, int], dict] = {}

    for recipe_and_plant, order_ids in sinter_ids_by_recipe.items():
        recipe_id, plant = recipe_and_plant.split("@@", 1)
        plant = plant or None
        order_ids.sort(key=lambda oid: (order_map[oid].due_date_hours, -order_map[oid].priority, order_map[oid].wo_number))
        packed: list[dict] = []
        for order_id in order_ids:
            if (order_id, "Sintering") in pins:
                continue
            order = order_map[order_id]
            part = parts_by_id[order.part_id]
            candidates = {
                resource.id: resource for resource in eligible_resources(available, part, "Sintering", plant=plant)
                if resource.id not in lanes_by_id and resource.capacity_units >= order.quantity and (
                    order.current_stage != "Sintering"
                    or not order.locked_resource_id or resource.id == order.locked_resource_id
                )
            }
            if not candidates:
                raise SchedulingError(f"No compatible furnace has capacity for {order.quantity} parts of recipe {recipe_id}")
            for batch in packed:
                load = batch["load"] + order.quantity
                shared = [
                    resource for resource in batch["candidates"]
                    if resource.id in candidates and resource.capacity_units >= load
                ]
                if shared:
                    batch.update(load=load, candidates=shared)
                    batch["orders"].append(order_id)
                    break
            else:
                packed.append({"orders": [order_id], "load": order.quantity, "candidates": list(candidates.values())})
        for members in pinned_cycles_by_recipe.get(recipe_and_plant, {}).values():
            packed.append({
                "orders": members,
                "load": sum(order_map[order_id].quantity for order_id in members),
                "pin": pins[(members[0], "Sintering")],
            })

        for slot, batch in enumerate(packed):
            key = (recipe_and_plant, slot)
            safe_recipe = _safe_name(recipe_and_plant)
            pin = batch.get("pin")
            if pin is None:
                batch_candidates = batch["candidates"]
            else:
                batch_candidates = [
                    resource for resource in available
                    if resource.id == pin.resource_id and resource.capacity_units >= batch["load"]
                ]
                for order_id in batch["orders"]:
                    order = order_map[order_id]
                    if order.current_stage == "Sintering" and (
                        (order.locked_resource_id and order.locked_resource_id != pin.resource_id)
                        or grid.hours_to_ticks(order.locked_until_hour) > grid.hours_to_ticks(pin.start_hour)
                    ):
                        raise SchedulingError("A pinned furnace batch conflicts with a work order lock")
                    part = parts_by_id[order.part_id]
                    batch_candidates = eligible_resources(batch_candidates, part, "Sintering", plant=plant)
                if not batch_candidates:
                    raise SchedulingError("A pinned furnace cannot process every member or the total batch load")
            if not batch_candidates:
                raise SchedulingError(
                    f"No compatible furnace has capacity for {batch['load']} parts of recipe {recipe_id}"
                )
            duration = max(task_vars[(oid, "Sintering")]["duration"] for oid in batch["orders"])
            start = model.NewIntVar(0, horizon_ticks, f"batch_s_{safe_recipe}_{slot}")
            end = model.NewIntVar(0, horizon_ticks, f"batch_e_{safe_recipe}_{slot}")
            model.Add(end == start + duration)
            if pin is not None:
                start_tick, end_tick = grid.hours_to_ticks(pin.start_hour), grid.hours_to_ticks(pin.end_hour)
                if end_tick - start_tick != duration:
                    raise SchedulingError("A pinned furnace batch has a different cycle duration")
                model.Add(start == start_tick)
                model.Add(end == end_tick)
            member_choices = []
            for order_id in batch["orders"]:
                order_batch_slots[order_id] = key
                task = task_vars[(order_id, "Sintering")]
                in_batch = task.get("in_batch")
                member_choices.append(in_batch)
                if in_batch is None:
                    model.Add(task["start"] == start)
                    model.Add(task["end"] == end)
                else:
                    model.Add(task["start"] == start).OnlyEnforceIf(in_batch)
                    model.Add(task["end"] == end).OnlyEnforceIf(in_batch)
            choices = []
            resource_choices = {}
            for resource in batch_candidates:
                use = model.NewBoolVar(f"batch_furnace_{safe_recipe}_{slot}_{_safe_name(resource.id)}")
                resource_choices[resource.id] = use
                choices.append(use)
                interval = model.NewOptionalIntervalVar(
                    start, duration, end, use,
                    f"batch_iv_{safe_recipe}_{slot}_{_safe_name(resource.id)}",
                )
                intervals_by_resource[resource.id].append(interval)
                _add_blackout_constraints(
                    model, start, end, resource, use,
                    f"batch_{safe_recipe}_{slot}_{_safe_name(resource.id)}", grid,
                )
            if any(choice is None for choice in member_choices):
                model.AddExactlyOne(choices)
            else:
                # A batch whose flexible lots all moved to lanes does not run.
                present = model.NewBoolVar(f"batch_present_{safe_recipe}_{slot}")
                model.AddMaxEquality(present, member_choices)
                model.Add(sum(choices) == present)
            batch_resource[key] = resource_choices
            batch_records[key] = {
                "orders": batch["orders"],
                "load": batch["load"],
                "start": start,
                "end": end,
                "duration": duration,
            }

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
    late_order_vars = []
    end_vars = []
    objective_terms = []
    for order in orders:
        route = routes[order.id]
        if not route:
            continue
        completion = task_vars[(order.id, route[-1])]["end"]
        due_ticks = grid.hours_to_ticks(order.due_date_hours)
        late = model.NewIntVar(0, horizon_ticks + max(0, -due_ticks), f"late_{order.id}")
        model.AddMaxEquality(late, [completion - due_ticks, model.NewConstant(0)])
        late_vars[order.id] = late
        if "late_order_count" in weights:
            late_order = model.NewBoolVar(f"late_order_{order.id}")
            model.Add(completion > due_ticks).OnlyEnforceIf(late_order)
            model.Add(completion <= due_ticks).OnlyEnforceIf(late_order.Not())
            late_order_vars.append(late_order)
        end_vars.append(completion)
        if "late_order_count" not in weights:
            objective_terms.append(late * order.priority * weights["weighted_tardiness"])
            objective_terms.append(completion * weights["total_completion"])
    makespan = model.NewIntVar(0, horizon_ticks, "makespan")
    if end_vars:
        model.AddMaxEquality(makespan, end_vars)
    if "late_order_count" in weights:
        objective_terms.extend(late_order_vars)
    else:
        objective_terms.append(makespan * weights["makespan"])
    model.Minimize(sum(objective_terms))

    hint_times, hint_order_nodes = _greedy_schedule_hints(
        orders, parts_by_id, available, task_vars, routes, batch_records, batch_resource, grid,
    )
    for order in orders:
        for stage in routes[order.id]:
            task = task_vars[(order.id, stage)]
            start, end, chosen_resource = hint_times[hint_order_nodes[(order.id, stage)]]
            model.AddHint(task["start"], start)
            model.AddHint(task["end"], end)
            if task.get("in_batch") is not None:
                model.AddHint(task["in_batch"], 1)
            if stage != "Sintering" or task["lane_sintering"]:
                for resource_id, use in task["assign"].items():
                    model.AddHint(use, int(resource_id == chosen_resource))
    for key, batch in batch_records.items():
        start, end, chosen_resource = hint_times[("batch", key[0], key[1])]
        model.AddHint(batch["start"], start)
        model.AddHint(batch["end"], end)
        for resource_id, use in batch_resource[key].items():
            model.AddHint(use, int(resource_id == chosen_resource))
    for resource_id, circuit in setup_circuits.items():
        stage = circuit["stage"]
        sequence = sorted(
            (order_id for order_id in circuit["orders"]
             if hint_times[hint_order_nodes[(order_id, stage)]][2] == resource_id),
            key=lambda order_id: hint_times[hint_order_nodes[(order_id, stage)]][0],
        )
        selected_arcs = set()
        if sequence:
            selected_arcs.add((0, sequence[0]))
            selected_arcs.update(zip(sequence, sequence[1:]))
            selected_arcs.add((sequence[-1], 0))
        model.AddHint(circuit["empty"], int(not sequence))
        for arc_key, arc in circuit["arc_vars"].items():
            model.AddHint(arc, int(arc_key in selected_arcs))
    hinted_makespan = 0
    for order in orders:
        route = routes[order.id]
        if not route:
            continue
        completion = hint_times[hint_order_nodes[(order.id, route[-1])]][1]
        hinted_makespan = max(hinted_makespan, completion)
        due_ticks = grid.hours_to_ticks(order.due_date_hours)
        model.AddHint(late_vars[order.id], max(0, completion - due_ticks))
    model.AddHint(makespan, hinted_makespan)

    cp_solver = cp_model.CpSolver()
    effective_time_limit = max(0.1, min(time_limit_seconds, MAX_SOLVER_SECONDS))
    cp_solver.parameters.num_search_workers = CP_SAT_SEARCH_WORKERS
    cp_solver.parameters.random_seed = CP_SAT_RANDOM_SEED
    if deterministic:
        # Interleaved workers with a work limit return the same solution on
        # every run with the same model and runtime.
        cp_solver.parameters.interleave_search = True
        cp_solver.parameters.max_deterministic_time = effective_time_limit
        cp_solver.parameters.max_time_in_seconds = effective_time_limit * DETERMINISTIC_WALL_FACTOR
    else:
        cp_solver.parameters.max_time_in_seconds = effective_time_limit
    status = cp_solver.Solve(model)
    if status == cp_model.INFEASIBLE or status == cp_model.MODEL_INVALID:
        raise SchedulingError(f"CP-SAT could not find a schedule (status={cp_solver.StatusName(status)})")
    use_greedy = status not in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    if use_greedy and any(
        hint_times[hint_order_nodes[key]]
        != (grid.hours_to_ticks(pin.start_hour), grid.hours_to_ticks(pin.end_hour), pin.resource_id)
        for key, pin in pins.items()
    ):
        raise SchedulingError("The solver did not find a schedule that preserves every pin within the time limit")

    chosen_batch: dict[str, tuple[str, int, str]] = {}
    for order_id, (recipe_id, slot) in order_batch_slots.items():
        if use_greedy:
            chosen_resource = hint_times[("batch", recipe_id, slot)][2]
        else:
            in_batch = task_vars[(order_id, "Sintering")].get("in_batch")
            if in_batch is not None and not cp_solver.Value(in_batch):
                continue
            chosen_resource = next(
                resource_id for resource_id, use in batch_resource[(recipe_id, slot)].items()
                if cp_solver.Value(use)
            )
        chosen_batch[order_id] = (recipe_id, slot, chosen_resource)

    ops_by_order: dict[str, list[OperationResult]] = {order.id: [] for order in orders}
    for order in orders:
        for stage in routes[order.id]:
            task = task_vars[(order.id, stage)]
            if use_greedy:
                start_tick, end_tick, hinted_resource = hint_times[hint_order_nodes[(order.id, stage)]]
            else:
                start_tick = cp_solver.Value(task["start"])
                end_tick = cp_solver.Value(task["end"])
            if stage == "Sintering" and order.id in chosen_batch:
                recipe_id, slot, resource_id = chosen_batch[order.id]
                batch_id = f"{_safe_name(recipe_id)}-{slot + 1:03d}"
            else:
                resource_id = hinted_resource if use_greedy else next(
                    rid for rid, use in task["assign"].items() if cp_solver.Value(use)
                )
                batch_id = None
            ops_by_order[order.id].append(OperationResult(
                work_order_id=order.id,
                resource_id=resource_id,
                stage=stage,
                start_hour=grid.ticks_to_hours(start_tick),
                end_hour=grid.ticks_to_hours(end_tick),
                batch_id=batch_id,
            ))

    all_ops = [op for order in orders for op in ops_by_order[order.id]]
    metrics, late_ids, completions = calculate_metrics(orders, resources, all_ops)
    late_set = set(late_ids)
    resource_name = {resource.id: resource.name for resource in resources}
    explanations = {}
    for order in orders:
        ops = ops_by_order[order.id]
        previous_end = 0.0
        for op in ops:
            wait = op.start_hour - previous_end
            if wait > 0.24:
                if op.stage == "Sintering":
                    op.delay_reason = f"Sintering recipe batch wait on Furnace {resource_name[op.resource_id]}"
                elif op.stage == "CNC Machining":
                    op.delay_reason = f"Downstream {resource_name[op.resource_id]} setup queue"
                else:
                    op.delay_reason = f"Queue on {op.stage} resource {resource_name[op.resource_id]}"
            op.is_late = order.id in late_set
            previous_end = op.end_hour
        if order.id in late_set:
            reason = next((op.delay_reason for op in ops if op.delay_reason), None)
            if reason is None:
                # If no explicit idle gap exists, explain the route's active
                # capacity constraint deterministically from the assigned ops.
                cnc = next((op for op in ops if op.stage == "CNC Machining"), None)
                sinter = next((op for op in ops if op.stage == "Sintering"), None)
                if cnc:
                    reason = f"Downstream {resource_name[cnc.resource_id]} capacity and setup sequence"
                elif sinter:
                    reason = f"Sintering recipe capacity on Furnace {resource_name[sinter.resource_id]}"
                else:
                    reason = "Upstream production capacity and stage precedence"
            explanations[order.id] = reason

    # Explicitly mark a resource outage when it is the only compatible option
    # for an impacted stage; solve() raises instead of returning false claims.
    metrics["solver_status"] = "HEURISTIC_FALLBACK" if use_greedy else cp_solver.StatusName(status)
    metrics["cp_sat_status"] = cp_solver.StatusName(status)
    metrics["solver_time_limit_seconds"] = effective_time_limit
    metrics["solver_wall_time_seconds"] = round(cp_solver.WallTime(), 3)
    metrics["search_mode"] = "deterministic" if deterministic else "parallel_time_limit"
    # The greedy fallback ignores transport, so only a CP-SAT solution honours it.
    metrics["transport_constrained"] = bool(joint_trips) and not use_greedy
    if metrics["transport_constrained"]:
        metrics["transport_trips_modeled"] = joint_trips
    if transport_note:
        metrics["transport_note"] = transport_note
    # Reproducible only when the search ended on proof or on its work limit,
    # never on the wall clock.
    metrics["reproducible"] = deterministic and (
        status == cp_model.OPTIMAL
        or cp_solver.ResponseProto().deterministic_time >= effective_time_limit
    )
    metrics["objective_profile"] = objective_profile
    # Score the plan actually returned. CP-SAT 9.15 can report an objective
    # from an earlier solution than the one its variable values describe.
    metrics["objective_value"] = None if use_greedy else schedule_objective_value(
        orders, all_ops, objective_profile=objective_profile, grid=grid,
    )
    if not use_greedy:
        lower_bound = cp_solver.BestObjectiveBound()
        achieved = metrics["objective_value"]
        metrics["objective_lower_bound"] = lower_bound
        metrics["optimality_gap_pct"] = 100 * max(0, achieved - lower_bound) / max(1, abs(achieved))
    if lane_lots:
        # Lanes are the newest part of the model: check the plan independently and
        # use the proven dispatch lane logic if it ever disagrees.
        from validator import ScheduleValidationError, validate_schedule_rows

        fallback = _solve_scale_fallback(
            orders, available, parts_by_id, time_limit_seconds=time_limit_seconds,
            objective_profile=objective_profile, grid=grid, calendar_coverage_hours=calendar_coverage_hours,
            continuous=True, transport=transport, transport_origin=transport_origin,
        )
        fallback.metrics.update(search_mode="dispatch", reproducible=True)
        try:
            validate_schedule_rows(all_ops, orders, list(parts_by_id.values()), available, grid=grid)
        except ScheduleValidationError as exc:
            fallback.metrics["continuous_note"] = (
                f"The CP-SAT lane plan failed independent validation ({exc}); dispatch was used"
            )
            return fallback
        # The lane model is stricter than the validator, so the dispatch lane plan can
        # occasionally score better. Keep whichever plan scores better on the objective.
        achieved = metrics["objective_value"]
        if achieved is None or fallback.metrics["objective_value"] < achieved:
            fallback.metrics["continuous_note"] = "The dispatch lane plan scored better than the CP-SAT lane model"
            return fallback
        metrics["continuous_lanes_modeled"] = len(lane_lots)
    return ScheduleResult("INDOFLOW_OPTIMIZED", all_ops, metrics, late_ids, completions, explanations)
