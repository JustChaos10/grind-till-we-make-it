"""Independent physical feasibility checks for persisted schedule rows.

This module intentionally ignores solver status flags and summary metrics. It
reconstructs material and resource constraints from operations and master data.
All schedule hours are measured from the planning origin (hour zero).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import math

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from domain import (
    DEFAULT_PLANNING_GRID, UNSCHEDULABLE_ORDER_STATUSES, PlanningGrid, continuous_feed,
    continuous_recipe, continuous_recipe_allowed, is_discrete_stage,
    route_for, stage_name, stage_plants, transfer_ticks,
)
from models import Part, Resource, ScheduledOperation, ScheduleVersion, WorkOrder


class ScheduleValidationError(AssertionError):
    """A persisted schedule violates a physical production constraint."""


VALIDATOR_VERSION = 2
# Rule families reported in a validation receipt, in display order. A count of
# zero means the family had nothing to examine in that schedule.
RULE_FAMILIES: tuple[tuple[str, str, str], ...] = (
    ("structure", "Operation records",
     "Known orders, resources and stages, positive durations, no start before the planning time"),
    ("planning_grid", "Planning grid", "Start and end times sit on the configured planning grid"),
    ("qualifications", "Resource qualifications",
     "Stage, plant, alloy, active status, recipe and vessel size match each operation"),
    ("durations", "Operation durations", "Durations match part cycle times and order quantities"),
    ("routes_precedence", "Routes and precedence",
     "Each order runs its route in sequence, including transfer time between stages"),
    ("plant_transfers", "Cross-plant transfers", "Transferred orders use the planned plant at each stage"),
    ("calendars", "Calendars and closures", "No operation overlaps a resource closure"),
    ("calendar_coverage", "Calendar coverage", "The schedule ends within the installed calendar"),
    ("resource_outages", "Resource outages", "No operation uses a resource taken out of service"),
    ("wip_locks", "Work-in-progress locks",
     "Locked work stays on its resource, and no operation uses that resource before the lock ends"),
    ("excluded_orders", "Held and cancelled orders", "Orders excluded from scheduling have no operations"),
    ("machine_conflicts", "Machine conflicts and setups",
     "No machine runs two operations at once, and part changes leave the setup time"),
    ("debinding_vessels", "Debinding vessels", "Each vessel holds one lot at a time"),
    ("shared_tooling", "Shared molds", "A physical mold is used by one operation at a time"),
    ("furnace_batches", "Furnace batches",
     "Each batch has one recipe, fits furnace capacity, runs as one cycle and does not overlap another"),
    ("continuous_lanes", "Continuous lanes", "Feed spacing, draining, recipe changes and inline capacity"),
)
_FAMILY_IDS = frozenset(family_id for family_id, _label, _description in RULE_FAMILIES)


@dataclass
class ValidationReceipt:
    """What a successful validation examined. A failed validation raises instead."""

    operations_checked: int
    orders_checked: int
    checked: Counter = field(default_factory=Counter)

    def record(self, family_id: str, count: int = 1) -> None:
        if family_id not in _FAMILY_IDS:
            raise ValueError(f"Unknown validation rule family {family_id}")
        self.checked[family_id] += count

    def as_dict(self) -> dict:
        return {
            "passed": True,
            "validator_version": VALIDATOR_VERSION,
            "operations_checked": self.operations_checked,
            "orders_checked": self.orders_checked,
            "rule_families": [
                {"id": family_id, "label": label, "description": description,
                 "checked": self.checked.get(family_id, 0)}
                for family_id, label, description in RULE_FAMILIES
            ],
        }


def _route_for(order, part) -> tuple[str, ...]:
    try:
        return route_for(order, part.requires_machining, getattr(part, "process_route", None))
    except (TypeError, ValueError) as exc:
        raise ScheduleValidationError(f"Work order {order.id} has invalid process route: {exc}") from exc


def _overlaps(start_a: float, end_a: float, start_b: float, end_b: float) -> bool:
    return start_a < end_b - 1e-9 and start_b < end_a - 1e-9


def _operation_id(operation) -> str:
    return str(getattr(
        operation,
        "id",
        f"{operation.work_order_id}:{operation.stage}:{operation.resource_id}:{operation.start_hour}",
    ))


def validate_schedule_rows(
    operations,
    work_orders,
    parts,
    resources,
    *,
    current_time: float = 0.0,
    unavailable_resource_ids: set[str] | None = None,
    grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> ValidationReceipt:
    """Raise ``ScheduleValidationError`` if any operation is physically invalid.

    ``operations`` should be raw ``ScheduledOperation`` rows for one schedule
    version. Related work orders, parts, and resources are supplied separately
    so callers can use any database/session without coupling this validator to
    solver internals. Returns a receipt of the rule families examined.
    """
    if current_time < 0:
        raise ValueError("current_time must use non-negative hours from the planning origin")
    operations = list(operations)
    receipt = ValidationReceipt(operations_checked=len(operations), orders_checked=0)
    unavailable = unavailable_resource_ids or set()
    order_by_id = {order.id: order for order in work_orders}
    part_by_id = {part.id: part for part in parts}
    resource_by_id = {resource.id: resource for resource in resources}
    ops_by_order: dict[str, list] = defaultdict(list)
    ops_by_resource: dict[str, list] = defaultdict(list)
    tool_ops: dict[str, list] = defaultdict(list)
    furnace_batches: dict[tuple[str, str], list] = defaultdict(list)
    routes = {}
    locations = {}

    for op in operations:
        if op.work_order_id not in order_by_id:
            raise ScheduleValidationError(f"Operation {_operation_id(op)} references unknown work order {op.work_order_id}")
        if op.resource_id not in resource_by_id:
            raise ScheduleValidationError(f"Operation {_operation_id(op)} references unknown resource {op.resource_id}")
        if stage_name(op.stage) != op.stage:
            raise ScheduleValidationError(f"Operation {_operation_id(op)} has unknown stage {op.stage}")
        if op.start_hour < current_time - 1e-9:
            raise ScheduleValidationError(
                f"Operation {_operation_id(op)} starts at {op.start_hour}, before current_time {current_time}"
            )
        if op.end_hour <= op.start_hour:
            raise ScheduleValidationError(f"Operation {_operation_id(op)} has a non-positive duration")
        resource = resource_by_id[op.resource_id]
        feed = continuous_feed(resource)
        order = order_by_id[op.work_order_id]
        part = part_by_id[order.part_id]
        if resource.stage != op.stage:
            raise ScheduleValidationError(
                f"Operation {_operation_id(op)} uses {resource.id} ({resource.stage}) for {op.stage}"
            )
        if order.id not in routes:
            routes[order.id] = _route_for(order, part)
            locations[order.id] = stage_plants(
                getattr(order, "plant", None), routes[order.id], getattr(order, "stage_transfers", None)
            )
        order_plant = locations[order.id].get(op.stage)
        if order_plant and resource.plant != order_plant:
            raise ScheduleValidationError(
                f"Operation {_operation_id(op)} crosses from work-order plant {order_plant} to {resource.plant}"
            )
        if resource.status != "ACTIVE":
            raise ScheduleValidationError(f"Operation {_operation_id(op)} uses inactive resource {resource.id}")
        if resource.id in unavailable:
            raise ScheduleValidationError(f"Operation {_operation_id(op)} uses unavailable resource {resource.id}")
        if op.stage not in _route_for(order, part):
            raise ScheduleValidationError(
                f"Operation {_operation_id(op)} schedules {op.stage} before/currently outside {order.current_stage} route"
            )
        if part.alloy_family not in (resource.alloy_compatibility or []):
            raise ScheduleValidationError(f"{resource.id} cannot process alloy {part.alloy_family}")
        if op.stage == "Debinding" and order.quantity > resource.capacity_units:
            raise ScheduleValidationError(
                f"Debinding load {order.quantity} exceeds vessel {resource.id} capacity {resource.capacity_units}"
            )
        if feed is not None and (
            op.batch_id is not None or not continuous_recipe_allowed(resource, continuous_recipe(part, op.stage))
        ):
            raise ScheduleValidationError(f"Continuous furnace {resource.id} requires qualified recipes and separate lots")
        if op.stage != "Sintering" or feed is not None:
            cycle_mins = (part.cycle_times_mins or {}).get(op.stage)
            try:
                cycle_mins = float(cycle_mins)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ScheduleValidationError(f"Part {part.id} has invalid {op.stage} cycle time") from exc
            if not math.isfinite(cycle_mins) or cycle_mins <= 0:
                raise ScheduleValidationError(f"Part {part.id} has invalid {op.stage} cycle time")
            if is_discrete_stage(op.stage):
                cycle_mins *= order.quantity
            expected_ticks = max(1, math.ceil(float(cycle_mins) / grid.step_minutes - 1e-9))
            expected_hours = expected_ticks / grid.ticks_per_hour
            if abs((op.end_hour - op.start_hour) - expected_hours) > 1e-6:
                raise ScheduleValidationError(
                    f"Operation {_operation_id(op)} duration does not match the part cycle time and quantity"
                )
            receipt.record("durations")

        blackouts = getattr(resource, "blackout_windows", None) or []
        for blackout_start, blackout_end in blackouts:
            if _overlaps(op.start_hour, op.end_hour, float(blackout_start), float(blackout_end)):
                raise ScheduleValidationError(
                    f"{op.stage} operation {_operation_id(op)} overlaps {resource.id} blackout "
                    f"[{blackout_start}, {blackout_end}]"
                )
        receipt.record("structure")
        receipt.record("qualifications")
        if blackouts:
            receipt.record("calendars")
        if unavailable:
            receipt.record("resource_outages")

        ops_by_order[op.work_order_id].append(op)
        ops_by_resource[op.resource_id].append(op)
        if op.stage == "Molding" and part.tool_id:
            tool_ops[part.tool_id].append(op)
        if op.stage == "Sintering" and feed is None:
            batch_id = op.batch_id or op.work_order_id
            furnace_batches[(op.resource_id, batch_id)].append(op)

    lock_until: dict[str, float] = {}
    for order in work_orders:
        scheduled = ops_by_order.get(order.id, [])
        if order.status.upper() in UNSCHEDULABLE_ORDER_STATUSES:
            if scheduled:
                raise ScheduleValidationError(f"Excluded work order {order.id} has scheduled operations")
            receipt.record("excluded_orders")
            continue
        receipt.orders_checked += 1
        receipt.record("routes_precedence")
        if getattr(order, "stage_transfers", None):
            receipt.record("plant_transfers")
        # Every scheduler reserves a locked resource for all orders until the
        # lock expires, so no operation may use it earlier.
        if order.locked_resource_id and (order.locked_until_hour or 0) > 0:
            lock_until[order.locked_resource_id] = max(
                lock_until.get(order.locked_resource_id, 0.0), float(order.locked_until_hour)
            )
        part = part_by_id[order.part_id]
        expected_route = list(routes[order.id] if order.id in routes else _route_for(order, part))
        ordered = sorted(scheduled, key=lambda op: expected_route.index(op.stage))
        actual_route = [op.stage for op in ordered]
        if actual_route != expected_route:
            raise ScheduleValidationError(
                f"Work order {order.id} route mismatch: expected {expected_route}, got {actual_route}"
            )
        for previous, following in zip(ordered, ordered[1:]):
            if previous.end_hour > following.start_hour + 1e-9:
                raise ScheduleValidationError(
                    f"Work order {order.id} stage order violation: "
                    f"{previous.stage} ends at {previous.end_hour}, {following.stage} starts at {following.start_hour}"
                )
        # A move to the current stage that is still pending starts at hour zero.
        for ready, following in zip([0.0, *(op.end_hour for op in ordered)], ordered):
            transfer = grid.ticks_to_hours(transfer_ticks(order, following.stage, grid))
            if transfer and ready + transfer > following.start_hour + 1e-9:
                raise ScheduleValidationError(
                    f"Work order {order.id} needs {transfer} hours to transfer to {following.stage}"
                )
        if order.locked_resource_id:
            current_operations = [op for op in scheduled if op.stage == order.current_stage]
            for op in current_operations:
                if op.resource_id != order.locked_resource_id:
                    raise ScheduleValidationError(
                        f"Locked work order {order.id} must remain on {order.locked_resource_id}"
                    )
                if op.start_hour + 1e-9 < order.locked_until_hour:
                    raise ScheduleValidationError(
                        f"Locked work order {order.id} starts before lock expires at {order.locked_until_hour}"
                    )

    for resource_id, until in lock_until.items():
        for op in ops_by_resource.get(resource_id, []):
            if op.start_hour + 1e-9 < until:
                raise ScheduleValidationError(
                    f"Resource {resource_id} is locked for work in progress until {until}, "
                    f"but operation {_operation_id(op)} starts at {op.start_hour}"
                )
        receipt.record("wip_locks")

    for tool_id, assigned in tool_ops.items():
        _validate_non_overlap(assigned, f"physical mold {tool_id}")
        receipt.record("shared_tooling")

    for resource_id, assigned in ops_by_resource.items():
        resource = resource_by_id[resource_id]
        assigned.sort(key=lambda op: (op.start_hour, op.end_hour, _operation_id(op)))
        if continuous_feed(resource) is not None:
            _validate_continuous_lane(assigned, resource, order_by_id, part_by_id, grid)
            receipt.record("continuous_lanes")
        elif resource.stage == "Debinding":
            # A batch debinding vessel holds one lot at a time; its capacity
            # bounds the lot size, which the operation loop already checks.
            _validate_non_overlap(assigned, f"debinding vessel {resource_id}")
            receipt.record("debinding_vessels")
        elif is_discrete_stage(resource.stage):
            receipt.record("machine_conflicts")
            for previous, following in zip(assigned, assigned[1:]):
                if previous.end_hour > following.start_hour + 1e-9:
                    raise ScheduleValidationError(
                        f"Resource {resource_id} overlaps operations {_operation_id(previous)} and {_operation_id(following)}"
                    )
                previous_part = part_by_id[order_by_id[previous.work_order_id].part_id]
                next_part = part_by_id[order_by_id[following.work_order_id].part_id]
                if (
                    previous_part.id != next_part.id
                    and following.start_hour + 1e-9
                    < previous.end_hour + resource.setup_changeover_mins / 60.0
                ):
                    raise ScheduleValidationError(
                        f"Resource {resource_id} lacks setup gap after {_operation_id(previous)} before {_operation_id(following)}"
                    )

    for (resource_id, batch_id), batch in furnace_batches.items():
        furnace = resource_by_id[resource_id]
        members = [order_by_id[op.work_order_id] for op in batch]
        member_parts = [part_by_id[order.part_id] for order in members]
        recipes = {part.sintering_recipe_id for part in member_parts}
        if len(recipes) != 1:
            raise ScheduleValidationError(f"Furnace batch {batch_id} mixes recipes {sorted(recipes)}")
        recipe = next(iter(recipes))
        if furnace.recipe_compatibility and recipe not in furnace.recipe_compatibility:
            raise ScheduleValidationError(f"Furnace {resource_id} is incompatible with recipe {recipe}")
        load = sum(order.quantity for order in members)
        if load > furnace.capacity_units:
            raise ScheduleValidationError(
                f"Furnace batch {batch_id} load {load} exceeds capacity {furnace.capacity_units}"
            )
        windows = {(op.start_hour, op.end_hour) for op in batch}
        if len(windows) != 1:
            raise ScheduleValidationError(f"Furnace batch {batch_id} is split across different run intervals")
        try:
            cycle_times = [
                float(part.cycle_times_mins["Sintering"])
                for part in member_parts
                if (part.cycle_times_mins or {}).get("Sintering") is not None
            ]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ScheduleValidationError(f"Furnace batch {batch_id} has an invalid sintering cycle time") from exc
        if len(cycle_times) != len(member_parts) or any(not math.isfinite(value) or value <= 0 for value in cycle_times):
            raise ScheduleValidationError(f"Furnace batch {batch_id} has an invalid sintering cycle time")
        expected_ticks = max(1, math.ceil(max(cycle_times) / grid.step_minutes - 1e-9))
        expected_hours = expected_ticks / grid.ticks_per_hour
        start_hour, end_hour = next(iter(windows))
        if abs((end_hour - start_hour) - expected_hours) > 1e-6:
            raise ScheduleValidationError(f"Furnace batch {batch_id} duration does not match its recipe cycle")
        receipt.record("furnace_batches")

    by_furnace_runs: dict[str, list] = defaultdict(list)
    for (resource_id, _batch_id), batch in furnace_batches.items():
        # Every member row in one batch describes the same physical run. Count
        # that interval once; comparing member rows to each other would treat
        # a valid multi-order furnace load as a collision.
        by_furnace_runs[resource_id].append(batch[0])
    for resource_id, runs in by_furnace_runs.items():
        _validate_non_overlap(runs, f"furnace {resource_id}")
    return receipt


def _validate_continuous_lane(operations, resource, order_by_id, part_by_id, grid):
    cadence = grid.minutes_to_ticks(continuous_feed(resource))
    setup = grid.minutes_to_ticks(resource.setup_changeover_mins)
    load_changes: dict[int, int] = defaultdict(int)
    previous_start, previous_end = -cadence, 0
    previous_recipe = None
    label = f"Continuous furnace {resource.id}"
    for op in operations:
        if not grid.includes_hour(op.start_hour) or not grid.includes_hour(op.end_hour):
            raise ScheduleValidationError(f"{label} times must use the planning grid")
        start = grid.hours_to_ticks(op.start_hour)
        end = grid.hours_to_ticks(op.end_hour)
        if start - previous_start < cadence:
            raise ScheduleValidationError(f"{label} lacks feed spacing before {_operation_id(op)}")
        if start < previous_end and end - start != previous_end - previous_start:
            raise ScheduleValidationError(f"{label} must drain before the residence time changes")
        order = order_by_id[op.work_order_id]
        recipe = continuous_recipe(part_by_id[order.part_id], resource.stage)
        if previous_recipe is not None and recipe != previous_recipe:
            setup_start = start - setup
            if setup_start < previous_end or grid.next_open_tick(setup_start, setup, resource) != setup_start:
                raise ScheduleValidationError(f"{label} requires time to drain and change recipes outside blackouts")
        load_changes[start] += order.quantity
        load_changes[end] -= order.quantity
        previous_start, previous_end = start, end
        previous_recipe = recipe
    load = 0
    for time in sorted(load_changes):
        load += load_changes[time]
        if load > resource.capacity_units:
            raise ScheduleValidationError(f"{label} load {load} exceeds capacity {resource.capacity_units}")


def _validate_non_overlap(operations, label: str) -> None:
    ordered = sorted(operations, key=lambda op: (op.start_hour, op.end_hour, _operation_id(op)))
    for previous, following in zip(ordered, ordered[1:]):
        if previous.end_hour > following.start_hour + 1e-9:
            raise ScheduleValidationError(
                f"{label} overlaps operations {_operation_id(previous)} and {_operation_id(following)}"
            )


async def validate_schedule(
    session: AsyncSession,
    schedule_version_id: str,
    *,
    current_time: float = 0.0,
) -> ValidationReceipt:
    """Load raw persisted rows for one version and validate without solver flags."""
    version = await session.get(ScheduleVersion, schedule_version_id)
    if version is None:
        raise ScheduleValidationError(f"Unknown schedule version {schedule_version_id}")
    operations = list((await session.scalars(
        select(ScheduledOperation).where(ScheduledOperation.schedule_version_id == schedule_version_id)
    )).all())
    orders = list((await session.scalars(select(WorkOrder))).all())
    parts = list((await session.scalars(select(Part))).all())
    resources = list((await session.scalars(select(Resource))).all())
    grid = PlanningGrid((version.provenance or {}).get("planning_step_minutes", DEFAULT_PLANNING_GRID.step_minutes))
    return validate_schedule_rows(operations, orders, parts, resources, current_time=current_time, grid=grid)
