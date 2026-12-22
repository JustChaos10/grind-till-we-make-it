"""Shared schedule result and KPI calculations."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from domain import DEFAULT_PLANNING_GRID, OperationResult, OrderSpec, PlanningGrid, continuous_feed, transfer_ticks


@dataclass
class ScheduleResult:
    mode: str
    operations: list[OperationResult]
    metrics: dict
    late_order_ids: list[str]
    completion_hours: dict[str, float]
    explanations: dict[str, str]


def calculate_metrics(orders: list[OrderSpec], resources, operations: list[OperationResult]) -> tuple[dict, list[str], dict[str, float]]:
    order_map = {order.id: order for order in orders}
    resource_map = {resource.id: resource for resource in resources}
    completion_ticks: dict[str, float] = {}
    for op in operations:
        completion_ticks[op.work_order_id] = max(
            completion_ticks.get(op.work_order_id, 0.0), op.end_hour
        )
    late_ids = sorted(
        order_id for order_id, end in completion_ticks.items()
        if end - order_map[order_id].due_date_hours > 1e-9
    )
    horizon = max(completion_ticks.values(), default=0.0)
    avg_wip_age = sum(
        order_map[order_id].wip_age_hours + end
        for order_id, end in completion_ticks.items()
    ) / max(1, len(completion_ticks))

    # Count a sintering furnace run once even though each member order has an
    # operation row. Its loaded quantity is divided by the selected furnace's
    # rated tray/parts capacity.
    runs: dict[tuple[str, str], set[str]] = {}
    lanes: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for op in operations:
        if continuous_feed(resource_map.get(op.resource_id)) is not None:
            lanes[op.resource_id].append((op.start_hour, op.end_hour))
        elif op.stage == "Sintering":
            key = (op.resource_id, op.batch_id or op.work_order_id)
            runs.setdefault(key, set()).add(op.work_order_id)
    order_qty = {order.id: order.quantity for order in orders}
    furnace_slots = sum(resource_map[rid].capacity_units for rid, _ in runs if rid in resource_map)
    loaded_units = sum(
        order_qty[order_id]
        for order_ids in runs.values()
        for order_id in order_ids
        if order_id in order_qty
    )
    batch_efficiency = round(100 * loaded_units / furnace_slots, 1) if furnace_slots else 0.0

    busy_hours: dict[str, float] = {}
    seen_runs: set[tuple[str, str]] = set()
    for op in operations:
        if op.resource_id in lanes:
            continue
        if op.stage == "Sintering":
            key = (op.resource_id, op.batch_id or op.work_order_id)
            if key in seen_runs:
                continue
            seen_runs.add(key)
        busy_hours[op.resource_id] = busy_hours.get(op.resource_id, 0.0) + (op.end_hour - op.start_hour)
    for resource_id, intervals in lanes.items():
        busy = previous_end = 0.0
        for start, end in sorted(intervals):
            busy += max(0.0, end - max(start, previous_end))
            previous_end = max(previous_end, end)
        busy_hours[resource_id] = busy
    bottleneck_id = max(busy_hours, key=lambda rid: (busy_hours[rid], rid), default=None)
    throughput_168h = sum(1 for end in completion_ticks.values() if end <= 168)
    makespan = round(horizon, 2)
    metrics = {
        "late_orders": len(late_ids),
        "avg_wip_age_hours": round(avg_wip_age, 2),
        "throughput": throughput_168h,
        "throughput_horizon_hours": 168,
        "furnace_batch_efficiency_pct": batch_efficiency,
        "furnace_runs": len(runs),
        "makespan_hours": makespan,
        "bottleneck_resource_id": bottleneck_id,
        "resource_busy_hours": {rid: round(hours, 2) for rid, hours in busy_hours.items()},
        "weighted_tardiness_hours": round(sum(
            max(0.0, completion_ticks[order_id] - order_map[order_id].due_date_hours)
            * order_map[order_id].priority
            for order_id in completion_ticks
        ), 2),
    }
    completion_hours = {order_id: round(end, 2) for order_id, end in completion_ticks.items()}
    return metrics, late_ids, completion_hours


RESOURCE_KINDS = {
    "Molding": "molding press", "Debinding": "debinding vessel", "Sintering": "furnace",
    "CNC Machining": "CNC machine", "Finishing": "finishing station",
}


def explain_waits(
    orders: list[OrderSpec], resources, operations: list[OperationResult], late_ids,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> dict[str, str]:
    """Label each operation with the wait before it and each late order with its longest wait.

    A wait is the time after the previous operation (or the plan start) and any planned
    transfer. It says where the time went; it does not claim to be the root cause.
    """
    names = {resource.id: resource.name for resource in resources}
    late = set(late_ids)
    by_order: dict[str, list[OperationResult]] = defaultdict(list)
    for op in operations:
        by_order[op.work_order_id].append(op)
    explanations = {}
    for order in orders:
        previous_end = total_wait = longest = 0.0
        slowest = None
        for op in sorted(by_order[order.id], key=lambda item: (item.start_hour, item.end_hour)):
            wait = op.start_hour - previous_end - grid.ticks_to_hours(transfer_ticks(order, op.stage, grid))
            op.is_late = order.id in late
            op.delay_reason = None
            if wait > 0.24:
                machine = f"{RESOURCE_KINDS.get(op.stage, op.stage)} {names[op.resource_id]}"
                op.delay_reason = f"Waited {round(wait, 1):g} h for {machine}"
                total_wait += wait
                if wait > longest:
                    longest, slowest = wait, machine
            previous_end = op.end_hour
        if order.id not in late:
            continue
        work = previous_end - total_wait
        if slowest is None or work > order.due_date_hours:
            explanations[order.id] = f"Its remaining work alone takes {round(work, 1):g} h, past its due hour"
        else:
            explanations[order.id] = f"Longest wait: {round(longest, 1):g} h for {slowest}"
    return explanations
