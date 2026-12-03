"""Preview and preserve the lineage of replacement lots for queued orders."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy import func, or_, select

from domain import default_route, stage_plants
from erp_lots import split_lots
from models import (
    Part, QualityInspection, QualityRelease, Resource, ScheduleDispatch, ScheduledOperation, StageQueueVisit,
    WorkOrder, WorkOrderLotSplit,
)

COPIED_FIELDS = (
    "part_id", "plant", "stage_transfers", "due_date_hours", "priority", "current_stage", "wip_age_hours",
    "queue_entered_at",
)


def canonical_digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


async def preview_split(session, number: str) -> tuple[dict, list[WorkOrder]]:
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
    fields = {name: getattr(first, name) for name in COPIED_FIELDS}
    part = await session.get(Part, first.part_id)
    route = part.process_route or default_route(part.requires_machining)
    if any(
        order.status != "QUEUED" or order.current_stage != route[0] or order.locked_resource_id
        or order.locked_until_hour or order.quality_hold_since or order.quantity <= 0
        for order in orders
    ):
        raise HTTPException(409, "All current lots must be queued at the first stage without locks or quality holds")
    if any(any(getattr(order, name) != value for name, value in fields.items()) for order in orders):
        raise HTTPException(409, "Current lots have different planning inputs")
    order_ids = [order.id for order in orders]
    evidence_queries = (
        select(StageQueueVisit.id).where(StageQueueVisit.work_order_id.in_(order_ids)),
        select(QualityRelease.order_id).where(QualityRelease.order_id.in_(order_ids)),
        select(QualityInspection.id).where(QualityInspection.order_id.in_(order_ids)),
        select(ScheduledOperation.id).join(
            ScheduleDispatch, ScheduleDispatch.schedule_version_id == ScheduledOperation.schedule_version_id,
        ).where(ScheduledOperation.work_order_id.in_(order_ids)),
    )
    for query in evidence_queries:
        if await session.scalar(query.limit(1)) is not None:
            raise HTTPException(409, "Orders with execution or quality records cannot be split")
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


async def apply_split(session, number: str, token: str, actor: str) -> dict:
    saved = await session.get(WorkOrderLotSplit, token)
    if saved and saved.source_order_number.lower() == number.lower():
        return applied_view(saved)
    plan, orders = await preview_split(session, number)
    if plan["preview_token"] != token:
        raise HTTPException(409, "The order or factory capacity changed. Preview the split again.")
    now = datetime.now(timezone.utc)
    fields = {name: getattr(orders[0], name) for name in COPIED_FIELDS}
    replacements = [WorkOrder(source_order_number=plan["source_order_number"], **lot, **fields)
                    for lot in plan["replacement_lots"]]
    for order in orders:
        order.status = "CANCELLED"
        order.lot_split_superseded_at = now
    session.add_all(replacements)
    await session.flush()
    for lot, replacement in zip(plan["replacement_lots"], replacements, strict=True):
        lot["id"] = replacement.id
    entry = WorkOrderLotSplit(id=token, source_order_number=plan["source_order_number"], actor_id=actor,
                              applied_at=now, plan=plan)
    session.add(entry)
    await session.commit()
    return applied_view(entry)
