"""Review and update future work order transfers under the factory write lock."""

from datetime import datetime, timezone
from hashlib import sha256
import json

from fastapi import HTTPException
from sqlalchemy import func, select

from domain import default_route, eligible_resources, stage_plants
from models import Part, Resource, ScheduleDispatch, ScheduledOperation, WorkOrder, WorkOrderTransferChange
from plant_transfers import configured_transfer_lanes, normalize_transfers


def recommend_transfers(remaining, origin, order, part, resources, lanes):
    # Keep the best path to each site after each stage. Future choices depend only on that site.
    choices = {origin: (0, 0, ())}
    for index, stage in enumerate(remaining):
        qualified = {r.plant for r in eligible_resources(resources, part, stage, quantity=order.quantity)}
        next_choices = {}
        for destination in sorted(qualified):
            for previous, (minutes, moves, path) in choices.items():
                if destination == previous:
                    candidate = (minutes, moves, path)
                else:
                    travel = lanes.get((previous.casefold(), destination.casefold())) if index else None
                    if travel is None:
                        continue
                    candidate = (minutes + travel, moves + 1, (*path, (stage, destination, travel)))
                if destination not in next_choices or candidate < next_choices[destination]:
                    next_choices[destination] = candidate
        if not next_choices:
            raise HTTPException(409, f"No route through qualified resources and approved lanes for {stage}")
        choices = next_choices
    _, _, path = min(choices.values())
    return {stage: {"plant": destination, "hours": minutes / 60} for stage, destination, minutes in path}


async def order_transfer_plan(session, number, proposed=None, token=None, actor=None, *, recommend=False):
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
    lanes = {}
    if recommend or proposed is None:
        try:
            lanes = configured_transfer_lanes()
        except ValueError as exc:
            if recommend:
                raise HTTPException(503, str(exc)) from exc
    if recommend:
        if not lanes:
            raise HTTPException(409, "The factory has no approved transfer lanes configured")
        proposed = recommend_transfers(remaining, order.plant, order, part, resources, lanes)
        plan["recommended"] = True
    if proposed is None:
        return {**plan, "recommendation_available": bool(lanes)}

    last = await session.scalar(select(WorkOrderTransferChange).where(
        WorkOrderTransferChange.order_id == order.id,
    ).order_by(WorkOrderTransferChange.applied_at.desc(), WorkOrderTransferChange.id.desc()).limit(1))
    try:
        after = normalize_transfers(proposed, remaining, order.plant, plants) or {}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if (token and last and last.id == token and before == after == last.plan["proposed_transfers"]
            and recommend == last.plan.get("recommended", False)):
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
