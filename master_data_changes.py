"""Preview and apply named, auditable factory master-data changes."""

import hmac
import json
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from domain import TERMINAL_ORDER_STATUSES, default_route, eligible_resources, factory_code, stage_name, validate_route
from factory_validation import FactoryDataError, validate_factory_data
from models import FactoryMasterChange, Part, Resource, ScheduleDispatch, ScheduleExecutionEvent, WorkOrder
from seed import RECIPES


class ChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    preview_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=500)


class SkuChange(ChangeRequest):
    kind: Literal["sku_process"]
    sku_code: str = Field(min_length=1, max_length=40)
    process_route: list[str] = Field(min_length=1, max_length=20)
    cycle_times_mins: dict[str, Annotated[float, Field(gt=0, strict=True)]] = Field(min_length=1, max_length=20)
    sintering_recipe_id: str | None = Field(default=None, max_length=64)
    debinding_recipe_id: str | None = Field(default=None, max_length=64)


class ResourceMove(ChangeRequest):
    kind: Literal["resource_move"]
    resource_id: str = Field(min_length=1, max_length=80)
    successor_id: str = Field(min_length=1, max_length=80)
    successor_name: str = Field(min_length=1, max_length=120)
    plant: str = Field(min_length=1, max_length=32)
    stage: str = Field(min_length=1, max_length=32)


async def unfinished_release_operations(session):
    latest = await session.scalar(select(ScheduleDispatch).order_by(ScheduleDispatch.id.desc()).limit(1))
    if latest is None:
        return []
    finished = set(await session.scalars(select(ScheduleExecutionEvent.operation_id).where(
        ScheduleExecutionEvent.dispatch_id == latest.id,
        ScheduleExecutionEvent.status.in_(("COMPLETED", "CANCELED")),
    )))
    return [row for row in latest.manifest["operations"] if row["id"] not in finished]


def normalize_sku(request):
    route = tuple(stage_name(value) for value in request.process_route)
    if None in route:
        raise HTTPException(422, "Use registered stage names in the route")
    try:
        validate_route(route)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    cycles = {stage_name(stage): value for stage, value in request.cycle_times_mins.items()}
    if len(cycles) != len(request.cycle_times_mins) or set(cycles) != set(route):
        raise HTTPException(422, "Provide exactly one cycle time for every route stage")
    sintering = factory_code(request.sintering_recipe_id, 64, RECIPES.values())
    debinding = factory_code(request.debinding_recipe_id, 64, RECIPES.values())
    if ("Sintering" in route and not sintering) or ("Sintering" not in route and request.sintering_recipe_id):
        raise HTTPException(422, "Supply a valid sintering recipe only when Sintering is in the route")
    if request.debinding_recipe_id and ("Debinding" not in route or not debinding):
        raise HTTPException(422, "Supply a valid debinding recipe only when Debinding is in the route")
    return dict(process_route=list(route), cycle_times_mins=cycles, requires_machining="CNC Machining" in route,
                sintering_recipe_id=sintering or "NONE", debinding_recipe_id=debinding)


async def sku_plan(session, request):
    proposed = normalize_sku(request)
    part = await session.scalar(select(Part).where(func.lower(Part.sku_code) == request.sku_code.lower()))
    if part is None:
        raise HTTPException(404, "Registered SKU not found")
    current = {key: getattr(part, key) for key in proposed}
    current["process_route"] = current["process_route"] or list(default_route(part.requires_machining))
    if current == proposed:
        raise HTTPException(409, "The requested SKU process is already registered")
    if await session.scalar(select(WorkOrder.id).where(
        WorkOrder.part_id == part.id, WorkOrder.status.not_in(TERMINAL_ORDER_STATUSES),
    ).limit(1)):
        raise HTTPException(409, "Close active work orders for the SKU before changing its process")
    unfinished_orders = {row["work_order_id"] for row in await unfinished_release_operations(session)}
    if unfinished_orders and await session.scalar(select(WorkOrder.id).where(
        WorkOrder.part_id == part.id, WorkOrder.id.in_(unfinished_orders),
    ).limit(1)):
        raise HTTPException(409, "Finish or cancel released operations for the SKU first")
    resources = (await session.scalars(select(Resource))).all()
    candidate = Part(alloy_family=part.alloy_family, **proposed)
    unavailable = [stage for stage in proposed["process_route"] if not eligible_resources(resources, candidate, stage)]
    if unavailable:
        raise HTTPException(409, f"No active qualified resource for: {', '.join(unavailable)}")
    if proposed["sintering_recipe_id"] not in ("NONE", RECIPES.get(part.alloy_family)) and not any(
        proposed["sintering_recipe_id"] in resource.recipe_compatibility
        for resource in eligible_resources(resources, candidate, "Sintering")
    ):
        raise HTTPException(409, "The sintering recipe requires an explicit resource qualification")
    if proposed["debinding_recipe_id"] and not any(
        resource.continuous_feed_mins is not None
        for resource in eligible_resources(resources, candidate, "Debinding")
    ):
        raise HTTPException(409, "The debinding recipe requires a qualified continuous lane")
    return part, {"sku_code": part.sku_code, "before": current, "after": proposed}


async def move_plan(session, request):
    resources = (await session.scalars(select(Resource).order_by(Resource.id))).all()
    source = next((resource for resource in resources if resource.id == request.resource_id), None)
    target_plant = factory_code(request.plant, 32, {resource.plant for resource in resources})
    target_stage = stage_name(request.stage)
    if source is None:
        raise HTTPException(404, "Registered resource not found")
    if not target_plant or target_plant not in {resource.plant for resource in resources} or not target_stage:
        raise HTTPException(422, "Select a registered destination plant and supported stage")
    if (source.plant, source.stage) == (target_plant, target_stage):
        raise HTTPException(422, "Change the resource plant or stage")
    if any(row.id.casefold() == request.successor_id.casefold()
           or row.name.casefold() == request.successor_name.casefold() for row in resources):
        raise HTTPException(409, "Successor resource ID and name must be unused")
    if await session.scalar(select(FactoryMasterChange.id).where(
        FactoryMasterChange.kind == request.kind, FactoryMasterChange.subject_id == source.id,
    ).limit(1)):
        raise HTTPException(409, "This resource identity has already been retired")
    if await session.scalar(select(WorkOrder.id).where(
        WorkOrder.locked_resource_id == source.id, WorkOrder.status.not_in(TERMINAL_ORDER_STATUSES),
    ).limit(1)):
        raise HTTPException(409, "Clear active work-order locks before moving the resource")
    if any(row["resource_id"] == source.id for row in await unfinished_release_operations(session)):
        raise HTTPException(409, "Finish or cancel released operations on the resource first")
    if source.status == "ACTIVE":
        parts = (await session.scalars(select(Part))).all()
        orders = (await session.scalars(select(WorkOrder).where(
            WorkOrder.status.not_in(TERMINAL_ORDER_STATUSES),
        ))).all()
        retained = {column.key: getattr(source, column.key) for column in Resource.__table__.columns}
        retained["status"] = "INACTIVE"
        proposed = [SimpleNamespace(**retained) if row.id == source.id else row for row in resources]
        try:
            validate_factory_data(proposed, parts, orders)
        except FactoryDataError as exc:
            raise HTTPException(409, f"Resource retirement would leave an invalid factory plan: {exc}") from exc
    return source, {
        "before": {"id": source.id, "name": source.name, "plant": source.plant,
                   "stage": source.stage, "status": source.status, "capacity_units": source.capacity_units},
        "after": {"id": request.successor_id, "name": request.successor_name, "plant": target_plant,
                  "stage": target_stage, "status": "INACTIVE", "capacity_units": source.capacity_units,
                  "alloy_compatibility": [], "recipe_compatibility": [], "blackout_windows": [],
                  "retired_resource_status": "INACTIVE"},
    }


async def change_master_data(session, request, actor_id):
    planner = sku_plan if request.kind == "sku_process" else move_plan
    subject, change = await planner(session, request)
    revision = await session.scalar(select(func.max(FactoryMasterChange.id)).where(
        FactoryMasterChange.kind == request.kind, FactoryMasterChange.subject_id == subject.id,
    ))
    plan = {"kind": request.kind, "subject_id": subject.id, "reason": request.reason, **change}
    token = sha256(json.dumps([revision, plan], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if request.preview_token is None:
        return {**plan, "preview_token": token, "applied": False}
    if not hmac.compare_digest(request.preview_token, token):
        raise HTTPException(409, "Master data changed after preview. Preview the change again.")
    if request.kind == "sku_process":
        for field, value in change["after"].items():
            setattr(subject, field, value)
    else:
        successor = {key: value for key, value in change["after"].items() if key != "retired_resource_status"}
        subject.status = "INACTIVE"
        session.add(Resource(**successor))
    event = FactoryMasterChange(kind=request.kind, subject_id=subject.id, actor_id=actor_id,
                                applied_at=datetime.now(timezone.utc), change=plan)
    session.add(event)
    await session.flush()
    event_id = event.id
    await session.commit()
    return {**plan, "applied": True, "change_id": event_id, "actor_id": actor_id}
