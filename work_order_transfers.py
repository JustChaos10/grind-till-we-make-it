"""Review and update future work order transfers under the factory write lock."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy import func, select

from domain import default_route, eligible_resources, stage_plants
from models import Part, Resource, ScheduleDispatch, ScheduledOperation, WorkOrder, WorkOrderTransferChange
from plant_transfers import normalize_transfers


async def order_transfer_plan(session, number, proposed=None, token=None, actor=None):
    order = await session.scalar(select(WorkOrder).where(func.lower(WorkOrder.wo_number) == number.lower()))
    if order is None or order.lot_split_superseded_at is not None:
        raise HTTPException(404, "Current work order was not found")
    if order.source_order_number:
        raise HTTPException(409, "Update the route for split orders in ERP")
    part = await session.get(Part, order.part_id)
    route = part.process_route or default_route(part.requires_machining)
    if order.current_stage not in route or not order.plant:
        raise HTTPException(409, "The order needs a valid current stage and plant")
    if order.status != "QUEUED" or order.locked_resource_id or order.locked_until_hour or order.quality_hold_since:
        raise HTTPException(409, "Only queued orders without locks or quality holds can change route")
    resources = list(await session.scalars(select(Resource)))
    plants = sorted({resource.plant for resource in resources})
    remaining = route[route.index(order.current_stage):]
    before = order.stage_transfers or {}
    plan = {"wo_number": order.wo_number, "plant": order.plant, "remaining_route": remaining,
            "plants": plants, "current_transfers": before}
    if proposed is None:
        return plan

    last = await session.scalar(select(WorkOrderTransferChange).where(
        WorkOrderTransferChange.order_id == order.id,
    ).order_by(WorkOrderTransferChange.applied_at.desc(), WorkOrderTransferChange.id.desc()).limit(1))
    try:
        after = normalize_transfers(proposed, remaining, order.plant, plants) or {}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if token and last and last.id == token and before == after == last.plan["proposed_transfers"]:
        return {**last.plan, "actor_id": last.actor_id}
    dispatched = await session.scalar(select(ScheduledOperation.id).join(
        ScheduleDispatch, ScheduleDispatch.schedule_version_id == ScheduledOperation.schedule_version_id,
    ).where(ScheduledOperation.work_order_id == order.id).limit(1))
    if dispatched is not None:
        raise HTTPException(409, "The order already appears in a released schedule")
    locations = stage_plants(order.plant, remaining, after)
    for stage in remaining:
        if not eligible_resources(resources, part, stage, plant=locations[stage], quantity=order.quantity):
            raise HTTPException(409, f"No active qualified resource for {stage} at {locations[stage]}")
    plan["proposed_transfers"] = after
    if before == after:
        if token:
            raise HTTPException(409, "The order or route changed. Preview it again.")
        return plan
    identity = [order.id, order.part_id, order.quantity, last.id if last else None, plan]
    plan["preview_token"] = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    if token is None:
        return plan
    if token != plan["preview_token"]:
        raise HTTPException(409, "The order or route changed. Preview it again.")
    order.stage_transfers = after or None
    session.add(WorkOrderTransferChange(
        id=token, order_id=order.id, actor_id=actor, applied_at=datetime.now(timezone.utc), plan=plan,
    ))
    await session.commit()
    return {**plan, "actor_id": actor}
