"""Propose and apply work-in-progress updates from recorded execution receipts.

A released schedule receives IN_PROGRESS, COMPLETED and CANCELED receipts from the
plant's MES (``/api/integration/schedule-execution``). Those receipts do not change
work orders by themselves. A named administrator previews what they imply and
confirms it:

- An order whose furthest receipted operation is IN_PROGRESS becomes IN_PROGRESS at
  that stage, locked to the operation's resource until its planned end, converted to
  the current model clock. Without a calendar, the current time is model hour zero.
- An order whose furthest receipted operation is COMPLETED moves to the next stage on
  its registered route as QUEUED, with the receipt time as its queue entry, or becomes
  COMPLETED after its last stage.

Nothing is guessed. Closed orders, quality holds, orders already past the receipted
stage, stages missing from the route, and locks whose planned end has already passed
are listed as skipped with their reason and left unchanged.

Moves between plants up to the receipted stage are done: the order is recorded at that
stage's plant and those transfers are dropped. The machine in the release says which plant
that was. A move to the next stage is still ahead, so it stays on the order and planning
counts its travel time from model hour zero.
"""

from collections import defaultdict
from datetime import datetime, timezone
import math

from fastapi import HTTPException
from sqlalchemy import select

from domain import DEFAULT_PLANNING_GRID, PlanningGrid, default_route, stage_plants
from factory_import import parse_timestamp
from models import FactoryMasterChange, Part, Resource, ScheduleDispatch, ScheduleExecutionEvent, WorkOrder
from observed_time import in_utc
from work_order_lot_splits import canonical_digest

AUDIT_KIND = "execution_wip"
CLOSED_STATUSES = {"COMPLETED", "CANCELLED"}
TRACKED_FIELDS = ("status", "current_stage", "locked_resource_id", "locked_until_hour", "queue_entered_at",
                  "plant", "stage_transfers")


def _state(order: WorkOrder) -> dict:
    entered = order.queue_entered_at
    return {
        "status": order.status,
        "current_stage": order.current_stage,
        "locked_resource_id": order.locked_resource_id,
        "locked_until_hour": order.locked_until_hour,
        "queue_entered_at": in_utc(entered).isoformat() if entered else None,
        "plant": order.plant,
        "stage_transfers": order.stage_transfers or None,
    }


def _moves_ahead(plant: str, stages: list[str], order: WorkOrder) -> dict | None:
    """The order's transfers for these stages, without a move to the plant where the lot already is."""
    moves = {}
    for stage in stages:
        move = (order.stage_transfers or {}).get(stage)
        if move and move["plant"] != plant:
            moves[stage], plant = move, move["plant"]
    return moves or None


async def _model_offset_hours(session, release: ScheduleDispatch, grid: PlanningGrid) -> float:
    """Hours from the release's planning origin to the current model hour zero."""
    resources = (await session.scalars(select(Resource))).all()
    coverage = next((resource.calendar_coverage for resource in resources if resource.calendar_coverage), None)
    if not coverage or not coverage.get("model_hour_zero"):
        # Model hour zero is now. Count whole planning steps, so a preview stays the same until
        # it is confirmed (within a step) and a lock is never shorter than the time left.
        elapsed = (datetime.now(timezone.utc) - in_utc(release.planning_origin)).total_seconds() / 3600
        return grid.ticks_to_hours(math.floor(elapsed * grid.ticks_per_hour))
    current = parse_timestamp(coverage["model_hour_zero"], "model_hour_zero")
    return (current - in_utc(release.planning_origin)).total_seconds() / 3600


async def preview_execution_wip(session, dispatch_id: int, grid: PlanningGrid = DEFAULT_PLANNING_GRID) -> dict:
    release = await session.get(ScheduleDispatch, dispatch_id)
    if release is None:
        raise HTTPException(404, "Released schedule not found")
    latest: dict[str, ScheduleExecutionEvent] = {}
    for event in (await session.scalars(select(ScheduleExecutionEvent).where(
        ScheduleExecutionEvent.dispatch_id == release.id,
    ).order_by(ScheduleExecutionEvent.id))).all():
        latest[event.operation_id] = event
    by_order: dict[str, list[dict]] = defaultdict(list)
    for operation in release.manifest["operations"]:
        if operation["id"] in latest:
            by_order[operation["work_order_id"]].append(operation)
    orders = {order.id: order for order in (await session.scalars(
        select(WorkOrder).where(WorkOrder.id.in_(list(by_order))),
    )).all()} if by_order else {}
    parts = {part.id: part for part in (await session.scalars(
        select(Part).where(Part.id.in_({order.part_id for order in orders.values()})),
    )).all()} if orders else {}
    machines = {operation["resource_id"] for operations in by_order.values() for operation in operations}
    plants = dict((await session.execute(
        select(Resource.id, Resource.plant).where(Resource.id.in_(machines)),
    )).all()) if machines else {}
    offset = await _model_offset_hours(session, release, grid)

    changes, unchanged, skipped = [], [], []
    for order_id, operations in sorted(by_order.items(), key=lambda item: item[1][0]["work_order_number"]):
        number = operations[0]["work_order_number"]

        def skip(reason, number=number):
            skipped.append({"wo_number": number, "reason": reason})

        order = orders.get(order_id)
        if order is None or order.lot_split_superseded_at is not None:
            skip("The order no longer exists or was replaced by a lot split")
            continue
        if order.status.upper() in CLOSED_STATUSES:
            skip(f"The order is {order.status.lower()}")
            continue
        if order.status.upper() == "QUALITY_HOLD":
            skip("The order is on quality hold; release it through quality first")
            continue
        part = parts[order.part_id]
        route = list(part.process_route or default_route(part.requires_machining))
        active = [(operation, latest[operation["id"]]) for operation in operations
                  if latest[operation["id"]].status != "CANCELED"]
        if not active:
            skip("Every receipted operation was canceled in execution")
            continue
        if any(operation["stage"] not in route for operation, _ in active) or order.current_stage not in route:
            skip("A receipted stage is not on the order's registered route")
            continue
        operation, event = max(active, key=lambda pair: (route.index(pair[0]["stage"]), pair[1].id))
        stage_index = route.index(operation["stage"])
        before = _state(order)
        plant = (plants.get(operation["resource_id"])
                 or stage_plants(order.plant, route, order.stage_transfers)[operation["stage"]])
        located = {"plant": plant, "stage_transfers": _moves_ahead(plant, route[stage_index + 1:], order)}
        if event.status == "IN_PROGRESS":
            until = round(operation["end_hour"] - offset, 6)
            if until <= 0:
                skip(f"The planned end of {operation['stage']} has passed on the current model clock; "
                     "record the remaining time from the MES")
                if order.current_stage != operation["stage"] or before == {**before, **located}:
                    continue
                # The lock is unknown, but the lot has arrived: its travel time must not be planned again.
                after = {**before, **located}
            else:
                after = {**before, **located, "status": "IN_PROGRESS", "current_stage": operation["stage"],
                         "locked_resource_id": operation["resource_id"], "locked_until_hour": until}
        elif stage_index + 1 < len(route):
            after = {**before, **located, "status": "QUEUED", "current_stage": route[stage_index + 1],
                     "locked_resource_id": None, "locked_until_hour": 0.0,
                     "queue_entered_at": in_utc(event.occurred_at).isoformat()}
        else:
            after = {**before, **located, "status": "COMPLETED", "locked_resource_id": None, "locked_until_hour": 0.0}
        if after == before:
            unchanged.append(number)
            continue
        if route.index(order.current_stage) > stage_index:
            # Only an update already applied may leave the order beyond the receipted stage.
            skip(f"The order is already past {operation['stage']}")
            continue
        changes.append({
            "work_order_id": order.id, "wo_number": number, "operation_id": operation["id"],
            "event_id": event.event_id, "receipt_status": event.status,
            "occurred_at": in_utc(event.occurred_at).isoformat(), "before": before, "after": after,
        })
    plan = {
        "dispatch_id": release.id, "model_offset_hours": round(offset, 6),
        "changes": changes, "unchanged": unchanged, "skipped": skipped,
    }
    plan["preview_token"] = canonical_digest(plan)
    return plan


async def apply_execution_wip(
    session, dispatch_id: int, token: str, actor: str, grid: PlanningGrid = DEFAULT_PLANNING_GRID,
) -> dict:
    subject = f"dispatch-{dispatch_id}"
    for entry in (await session.scalars(select(FactoryMasterChange).where(
        FactoryMasterChange.kind == AUDIT_KIND, FactoryMasterChange.subject_id == subject,
    ))).all():
        if entry.change.get("preview_token") == token:
            return {**entry.change, "applied": True, "actor_id": entry.actor_id}
    plan = await preview_execution_wip(session, dispatch_id, grid)
    if plan["preview_token"] != token:
        raise HTTPException(409, "Receipts, work orders or the planning clock changed. Preview the update again.")
    if not plan["changes"]:
        raise HTTPException(409, "The receipts imply no work order changes")
    orders = {order.id: order for order in (await session.scalars(select(WorkOrder).where(
        WorkOrder.id.in_([change["work_order_id"] for change in plan["changes"]]),
    ))).all()}
    for change in plan["changes"]:
        order = orders[change["work_order_id"]]
        for name in TRACKED_FIELDS:
            value = change["after"][name]
            setattr(order, name, datetime.fromisoformat(value) if name == "queue_entered_at" and value else value)
    session.add(FactoryMasterChange(
        kind=AUDIT_KIND, subject_id=subject, actor_id=actor, applied_at=datetime.now(timezone.utc), change=plan,
    ))
    await session.commit()
    return {**plan, "applied": True, "actor_id": actor}
