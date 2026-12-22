"""First-come, first-served reference: every stage serves lots in the order they arrive.

Ties go to the lower work-order number. Lots share a furnace run only when they are already
waiting for the same recipe. The rule ignores due dates, priorities and what arrives next; it is
a simple rule to compare against, not a description of any plant's practice.
"""

from __future__ import annotations

from heapq import heappop, heappush

from domain import (
    DEFAULT_PLANNING_GRID, UNSCHEDULABLE_ORDER_STATUSES, ContinuousFurnaceLane,
    OperationResult, OrderSpec, PlanningGrid, continuous_feed, duration_ticks, eligible_resources,
    continuous_recipe, is_discrete_stage, route_for, stage_plants, transfer_ticks,
)
from schedule_utils import ScheduleResult, calculate_metrics, explain_waits


def schedule(
    orders: list[OrderSpec], resources, parts_by_id: dict, *,
    down_resource_ids: set[str] | None = None, grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> ScheduleResult:
    down = down_resource_ids or set()
    orders = [order for order in orders if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES]
    usable_resources = [
        resource for resource in resources
        if resource.status == "ACTIVE" and resource.id not in down
    ]
    free_at: dict[str, int] = {resource.id: 0 for resource in usable_resources}
    lanes = {
        resource.id: ContinuousFurnaceLane(resource, grid)
        for resource in usable_resources if continuous_feed(resource) is not None
    }
    last_part: dict[str, str] = {}
    tool_free_at: dict[str, int] = {}
    for order in orders:
        if order.locked_resource_id:
            free_at[order.locked_resource_id] = max(
                free_at.get(order.locked_resource_id, 0), grid.hours_to_ticks(order.locked_until_hour)
            )
    operations: list[OperationResult] = []
    furnace_runs: dict[str, list[dict]] = {}
    batch_counter = 0

    # Orders join a stage's queue when they arrive and are served in arrival order.
    routes = {}
    queue: list[tuple[int, bool, str, str, int]] = []

    def arrive(order: OrderSpec, step: int, finished: int) -> None:
        if step < len(routes[order.id]):
            stage = routes[order.id][step][0]
            arrival = finished + transfer_ticks(order, stage, grid)
            heappush(queue, (arrival, not (step == 0 and order.locked_resource_id), order.wo_number, order.id, step))

    order_by_id = {order.id: order for order in orders}
    for order in orders:
        part = parts_by_id[order.part_id]
        route = route_for(order, part.requires_machining, getattr(part, "process_route", None))
        routes[order.id] = list(stage_plants(order.plant, route, order.stage_transfers).items())
        arrive(order, 0, 0)
    while queue:
        ready, _, _, order_id, step = heappop(queue)
        order = order_by_id[order_id]
        part = parts_by_id[order.part_id]
        stage, plant = routes[order_id][step]
        candidates = eligible_resources(
            usable_resources, part, stage, plant=plant, quantity=order.quantity
        )
        if stage == order.current_stage and order.locked_resource_id:
            candidates = [resource for resource in candidates if resource.id == order.locked_resource_id]
        if not candidates:
            compatible_but_undersized = (
                stage == "Debinding"
                and eligible_resources(usable_resources, part, stage, plant=plant)
            )
            reason = (
                f"locked resource {order.locked_resource_id} is unavailable"
                if stage == order.current_stage and order.locked_resource_id
                else f"No compatible debinding vessel can hold {order.quantity} units"
                if compatible_but_undersized
                else "No active compatible resource"
            )
            raise ValueError(f"{reason} for {order.wo_number} at {stage}")
        duration = duration_ticks(order, part, stage, grid)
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
            choices.append((start, 1, resource.id, None))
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
                        choices.append((run["start"], 0, resource.id, run))
        start, _, resource_id, joined = min(choices, key=lambda choice: choice[:3])
        end = joined["end"] if joined else start + duration
        lane = lanes.get(resource_id)
        if lane:
            lane.reserve(start, end, order.quantity, continuous_recipe(part, stage))
        elif joined:
            joined["load"] += order.quantity
        else:
            free_at[resource_id] = end
        if is_discrete_stage(stage):
            last_part[resource_id] = part.id
        if stage == "Molding" and part.tool_id:
            tool_free_at[part.tool_id] = end
        if joined:
            batch_id = joined["batch_id"]
        elif stage == "Sintering" and not lane:
            batch_counter += 1
            batch_id = f"FIFO-{batch_counter:04d}"
            furnace_runs.setdefault(resource_id, []).append({
                "start": start, "end": end, "load": order.quantity,
                "recipe": part.sintering_recipe_id, "batch_id": batch_id,
            })
        else:
            batch_id = None
        operations.append(OperationResult(
            work_order_id=order.id,
            resource_id=resource_id,
            stage=stage,
            start_hour=grid.ticks_to_hours(start),
            end_hour=grid.ticks_to_hours(end),
            batch_id=batch_id,
        ))
        arrive(order, step + 1, end)

    metrics, late_ids, completions = calculate_metrics(orders, resources, operations)
    explanations = explain_waits(orders, resources, operations, late_ids, grid)
    return ScheduleResult("NAIVE_ERP", operations, metrics, late_ids, completions, explanations)
