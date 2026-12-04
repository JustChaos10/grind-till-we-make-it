"""Preview and preserve the lineage of replacement lots for queued and in-process orders."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from domain import default_route, eligible_resources, stage_plants
from erp_lots import MAX_LOTS_PER_ORDER, split_lots
from models import (
    Part, QualityInspection, QualityRelease, Resource, ScheduleDispatch, ScheduledOperation, StageQueueVisit,
    WorkOrder, WorkOrderLotSplit,
)

BATCH_STAGES = ("Debinding", "Sintering")
COPIED_FIELDS = (
    "part_id", "plant", "stage_transfers", "due_date_hours", "priority", "current_stage", "wip_age_hours",
    "queue_entered_at",
)


def canonical_digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def refuse_recorded_evidence(session, order_ids: list[str], *, in_process: bool = False) -> None:
    evidence = (
        (select(StageQueueVisit.id).where(StageQueueVisit.work_order_id.in_(order_ids)),
         "Orders with recorded queue history cannot be split"),
        (select(QualityRelease.order_id).where(QualityRelease.order_id.in_(order_ids)),
         "Orders with quality release records cannot be split"),
        (select(QualityInspection.id).where(QualityInspection.order_id.in_(order_ids)),
         "Orders with quality inspection records cannot be split"),
        (select(ScheduledOperation.id).join(
            ScheduleDispatch, ScheduleDispatch.schedule_version_id == ScheduledOperation.schedule_version_id,
        ).where(ScheduledOperation.work_order_id.in_(order_ids)),
         "The order appears in a released schedule, so its execution cannot be contradicted by a split"),
    )
    for query, message in evidence:
        if await session.scalar(query.limit(1)) is not None:
            raise HTTPException(409, message if in_process else "Orders with execution or quality records cannot be split")


def lot_prefix(source: str, previous: list[dict], *extra) -> str:
    revision = ":" + canonical_digest([previous, *extra])
    return f"{source[:20]}~{sha256((source.casefold() + revision).encode('utf-8')).hexdigest()[:12]}-"


async def preview_in_process_split(
    session, order: WorkOrder, part: Part, route: tuple | list, in_process_quantity: int | None,
) -> tuple[dict, list[WorkOrder]]:
    stage = order.current_stage
    if order.source_order_number:
        raise HTTPException(409, "Lots from an earlier split cannot be split again while in process")
    if order.lot_split_superseded_at is not None or order.quantity < 2:
        raise HTTPException(409, "An in-process order needs at least two units to split")
    if stage not in route:
        raise HTTPException(409, "The order's current stage is not on its registered route")
    if stage in BATCH_STAGES:
        raise HTTPException(409, "A loaded furnace or debinding batch cannot be split")
    if order.quality_hold_since:
        raise HTTPException(409, "An order on quality hold cannot be split")
    if not order.locked_resource_id:
        raise HTTPException(409, "An in-process order must be locked to its resource before it can be split")
    await refuse_recorded_evidence(session, [order.id], in_process=True)
    lock = {"resource_id": order.locked_resource_id, "locked_until_hour": order.locked_until_hour}
    base = {
        "kind": "in_process", "source_order_number": order.wo_number, "quantity": order.quantity,
        "current_stage": stage, "retained_lock": lock,
    }
    if in_process_quantity is None:
        return {**base, "requires_in_process_quantity": True, "in_process_quantity_max": order.quantity - 1}, [order]
    if not 1 <= in_process_quantity < order.quantity:
        raise HTTPException(422, f"In-process quantity must be at least 1 and less than {order.quantity}")
    remaining = route[route.index(stage):]
    locations = {name: place for name, place in stage_plants(order.plant, route, order.stage_transfers).items()
                 if name in remaining}
    resources = list(await session.scalars(select(Resource)))
    for batch_stage in BATCH_STAGES:
        if batch_stage in locations:
            candidates = eligible_resources(resources, part, batch_stage, plant=locations[batch_stage])
            if candidates and in_process_quantity > max(item.capacity_units for item in candidates):
                raise HTTPException(409, f"In-process quantity exceeds the largest {batch_stage} capacity")
    try:
        child_lots = split_lots(order.wo_number, order.quantity - in_process_quantity, part, locations, resources)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    child_sizes = [size for _, size in child_lots] or [order.quantity - in_process_quantity]
    previous = [{
        "id": order.id, "wo_number": order.wo_number, "quantity": order.quantity, "status": order.status,
        "locked_resource_id": order.locked_resource_id, "locked_until_hour": order.locked_until_hour,
    }]
    prefix = lot_prefix(order.wo_number, previous, in_process_quantity)
    numbered = [(f"{prefix}{index + 1:03d}", size) for index, size in enumerate([in_process_quantity, *child_sizes])]
    if len(numbered) > MAX_LOTS_PER_ORDER:
        raise HTTPException(409, f"Splitting would exceed {MAX_LOTS_PER_ORDER} lots")
    if await session.scalar(select(WorkOrder.id).where(
        func.lower(WorkOrder.wo_number).in_([lot.lower() for lot, _ in numbered]),
    ).limit(1)) is not None:
        raise HTTPException(409, "A replacement lot number is already assigned")
    plan = {
        **base, "previous_lots": previous, "in_process_quantity": in_process_quantity,
        "in_process_lot": numbered[0][0],
        "replacement_lots": [
            {"wo_number": lot, "quantity": size, "status": "IN_PROGRESS" if index == 0 else "QUEUED",
             "keeps_lock": index == 0}
            for index, (lot, size) in enumerate(numbered)
        ],
    }
    fields = {name: getattr(order, name) for name in COPIED_FIELDS}
    plan["preview_token"] = canonical_digest([plan, fields, list(route)])
    return plan, [order]


async def preview_split(session, number: str, in_process_quantity: int | None = None) -> tuple[dict, list[WorkOrder]]:
    key = number.lower()
    orders = list(await session.scalars(select(WorkOrder).where(
        WorkOrder.lot_split_superseded_at.is_(None),
        or_(func.lower(WorkOrder.wo_number) == key, func.lower(WorkOrder.source_order_number) == key),
    ).order_by(WorkOrder.wo_number)))
    if not orders:
        raise HTTPException(404, "Work order or current split group not found")
    first = orders[0]
    if first.source_order_number and first.source_order_number.lower() != key:
        raise HTTPException(409, f"Use source order {first.source_order_number} to split the whole group")
    source = first.source_order_number or first.wo_number
    part = await session.get(Part, first.part_id)
    route = part.process_route or default_route(part.requires_machining)
    if len(orders) == 1 and orders[0].status == "IN_PROGRESS" and not orders[0].source_order_number:
        return await preview_in_process_split(session, orders[0], part, route, in_process_quantity)
    if in_process_quantity is not None:
        raise HTTPException(422, "In-process quantity applies only to an in-progress order")
    fields = {name: getattr(first, name) for name in COPIED_FIELDS}
    if any(
        order.status != "QUEUED" or order.current_stage != route[0] or order.locked_resource_id
        or order.locked_until_hour or order.quality_hold_since or order.quantity <= 0
        for order in orders
    ):
        raise HTTPException(409, "All current lots must be queued at the first stage without locks or quality holds")
    if any(any(getattr(order, name) != value for name, value in fields.items()) for order in orders):
        raise HTTPException(409, "Current lots have different planning inputs")
    order_ids = [order.id for order in orders]
    await refuse_recorded_evidence(session, order_ids)
    previous = [{"id": order.id, "wo_number": order.wo_number, "quantity": order.quantity} for order in orders]
    quantity = sum(order.quantity for order in orders)
    resources = list(await session.scalars(select(Resource)))
    locations = stage_plants(first.plant, route, first.stage_transfers)
    try:
        proposed = split_lots(source, quantity, part, locations, resources, revision=":" + canonical_digest(previous))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not proposed or sorted(size for _, size in proposed) == sorted(order.quantity for order in orders):
        raise HTTPException(409, "Current lot sizes already fit the proposed split")
    if await session.scalar(select(WorkOrder.id).where(
        func.lower(WorkOrder.wo_number).in_([lot.lower() for lot, _ in proposed]),
    ).limit(1)) is not None:
        raise HTTPException(409, "A replacement lot number is already assigned")
    plan = {
        "source_order_number": source, "quantity": quantity, "previous_lots": previous,
        "replacement_lots": [{"wo_number": lot, "quantity": size} for lot, size in proposed],
    }
    plan["preview_token"] = canonical_digest([plan, fields, route])
    return plan, orders


def applied_view(entry: WorkOrderLotSplit) -> dict:
    applied_at = entry.applied_at.replace(tzinfo=timezone.utc) if entry.applied_at.tzinfo is None else entry.applied_at
    return {**entry.plan, "actor_id": entry.actor_id, "applied_at": applied_at.isoformat()}


async def apply_split(session, number: str, token: str, actor: str, in_process_quantity: int | None = None) -> dict:
    saved = await session.get(WorkOrderLotSplit, token)
    if saved and saved.source_order_number.lower() == number.lower():
        return applied_view(saved)
    plan, orders = await preview_split(session, number, in_process_quantity)
    if plan.get("requires_in_process_quantity"):
        raise HTTPException(422, "State the in-process quantity and preview the split before applying it")
    if plan["preview_token"] != token:
        raise HTTPException(409, "The order or factory capacity changed. Preview the split again.")
    now = datetime.now(timezone.utc)
    fields = {name: getattr(orders[0], name) for name in COPIED_FIELDS}
    if plan.get("kind") == "in_process":
        lock = plan["retained_lock"]
        replacements = [
            WorkOrder(
                source_order_number=plan["source_order_number"], wo_number=lot["wo_number"],
                quantity=lot["quantity"], status=lot["status"],
                locked_resource_id=lock["resource_id"] if lot["keeps_lock"] else None,
                locked_until_hour=lock["locked_until_hour"] if lot["keeps_lock"] else 0, **fields,
            )
            for lot in plan["replacement_lots"]
        ]
    else:
        replacements = [WorkOrder(source_order_number=plan["source_order_number"], **lot, **fields)
                        for lot in plan["replacement_lots"]]
    for order in orders:
        order.status = "CANCELLED"
        order.lot_split_superseded_at = now
        if plan.get("kind") == "in_process":
            order.locked_resource_id = None
            order.locked_until_hour = 0
    session.add_all(replacements)
    await session.flush()
    for lot, replacement in zip(plan["replacement_lots"], replacements, strict=True):
        lot["id"] = replacement.id
    entry = WorkOrderLotSplit(id=token, source_order_number=plan["source_order_number"], actor_id=actor,
                              applied_at=now, plan=plan)
    session.add(entry)
    await session.commit()
    return applied_view(entry)
