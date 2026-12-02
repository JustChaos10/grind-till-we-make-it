"""Compare a factory's published operations with a persisted optimized plan."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from database import get_session
from models import PublishedSchedule, ScheduledOperation, ScheduleVersion, WorkOrder

router = APIRouter(prefix="/api/published-schedules")


def require_timestamp_string(value: object) -> object:
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Use an ISO 8601 timestamp with an explicit UTC offset")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(require_timestamp_string)]
OrderNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
ScheduleId = Annotated[str, StringConstraints(min_length=1, max_length=80)]
Stage = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]


class PublishedOperationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    wo_number: OrderNumber
    stage: Stage
    starts_at: Timestamp
    ends_at: Timestamp

    @model_validator(mode="after")
    def validate_interval(self):
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class PublishedScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_id: ScheduleId
    source_system: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    source_revision: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    planning_origin: Timestamp
    operations: list[PublishedOperationInput] = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def reject_duplicate_operations(self):
        if len(set(self.operations)) != len(self.operations):
            raise ValueError("Published operations contain duplicate rows")
        return self


async def _schedule_basis(session: AsyncSession, schedule_id: str) -> tuple[str, str | None]:
    version = await session.get(ScheduleVersion, schedule_id)
    if version is None:
        raise HTTPException(404, "Saved schedule not found")
    provenance = version.provenance or {}
    fingerprint = provenance.get("input_snapshot_id")
    if version.mode != "INDOFLOW_OPTIMIZED" or not fingerprint:
        raise HTTPException(422, "Select an optimized saved schedule with a recorded input fingerprint")
    return fingerprint, provenance.get("model_hour_zero")


def _metadata(plan: PublishedSchedule) -> dict:
    imported_at = plan.imported_at
    if imported_at.tzinfo is None:
        imported_at = imported_at.replace(tzinfo=timezone.utc)
    return {
        "id": plan.id,
        "input_snapshot_id": plan.input_snapshot_id,
        "source_system": plan.source_system,
        "source_revision": plan.source_revision,
        "planning_origin": plan.planning_origin,
        "imported_at": imported_at.isoformat(),
    }


async def save_published_schedule(session: AsyncSession, payload: PublishedScheduleInput) -> dict:
    fingerprint, model_hour_zero = await _schedule_basis(session, payload.schedule_id)
    try:
        origin = payload.planning_origin.astimezone(timezone.utc).isoformat()
        operations = [dict(
            wo_number=operation.wo_number,
            stage=operation.stage,
            starts_at=operation.starts_at.astimezone(timezone.utc).isoformat(),
            ends_at=operation.ends_at.astimezone(timezone.utc).isoformat(),
        ) for operation in payload.operations]
    except OverflowError:
        raise HTTPException(422, "A timestamp is outside the supported UTC calendar range") from None
    if model_hour_zero and origin != model_hour_zero:
        raise HTTPException(409, "Published plan planning_origin must match the saved schedule's model_hour_zero")
    plan = PublishedSchedule(
        input_snapshot_id=fingerprint,
        source_system=payload.source_system,
        source_revision=payload.source_revision,
        planning_origin=origin,
        operations=operations,
    )
    session.add(plan)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        existing = await session.scalar(select(PublishedSchedule.id).where(
            PublishedSchedule.input_snapshot_id == fingerprint,
            PublishedSchedule.source_system == payload.source_system,
            PublishedSchedule.source_revision == payload.source_revision,
        ))
        if existing is None:
            raise
        raise HTTPException(409, "This source revision is already recorded for the planning snapshot") from None
    return _metadata(plan)


@router.get("")
async def list_published_schedules(
    schedule_id: Annotated[ScheduleId, Query()],
    offset: int = Query(0, ge=0),
    limit: int = Query(25, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
):
    fingerprint, _ = await _schedule_basis(session, schedule_id)
    condition = PublishedSchedule.input_snapshot_id == fingerprint
    total = await session.scalar(select(func.count()).select_from(PublishedSchedule).where(condition))
    rows = (await session.scalars(
        select(PublishedSchedule).options(defer(PublishedSchedule.operations)).where(condition)
        .order_by(PublishedSchedule.imported_at.desc(), PublishedSchedule.id)
        .offset(offset).limit(limit)
    )).all()
    return {"items": [_metadata(plan) for plan in rows], "total": total, "offset": offset, "limit": limit}


@router.get("/{plan_id}/compare")
async def compare_published_schedule(
    plan_id: ScheduleId,
    schedule_id: Annotated[ScheduleId, Query()],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=250),
    session: AsyncSession = Depends(get_session),
):
    fingerprint, _ = await _schedule_basis(session, schedule_id)
    plan = await session.get(PublishedSchedule, plan_id)
    if plan is None or plan.input_snapshot_id != fingerprint:
        raise HTTPException(404, "Published plan not found for this planning snapshot")

    origin = datetime.fromisoformat(plan.planning_origin)
    published: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for operation in plan.operations:
        end = datetime.fromisoformat(operation["ends_at"])
        published[operation["wo_number"]].append((operation["stage"], (end - origin).total_seconds() / 3600))

    proposed: dict[str, list[tuple[str, float]]] = defaultdict(list)
    rows = await session.execute(
        select(WorkOrder.wo_number, ScheduledOperation.stage, ScheduledOperation.end_hour)
        .join(WorkOrder, ScheduledOperation.work_order_id == WorkOrder.id)
        .where(ScheduledOperation.schedule_version_id == schedule_id)
    )
    for number, stage, end_hour in rows:
        proposed[number].append((stage, end_hour))

    items = []
    summary = dict.fromkeys(("earlier", "later", "unchanged", "published_only", "proposed_only", "stage_mismatch"), 0)
    for number in sorted(published.keys() | proposed.keys()):
        old = published.get(number, [])
        new = proposed.get(number, [])
        old_end = max((end for _, end in old), default=None)
        new_end = max((end for _, end in new), default=None)
        delta = None
        if old_end is None:
            status = "proposed_only"
        elif new_end is None:
            status = "published_only"
        elif Counter(stage for stage, _ in old) != Counter(stage for stage, _ in new):
            status = "stage_mismatch"
        else:
            delta = round(new_end - old_end, 2) or 0.0
            status = "earlier" if delta < 0 else "later" if delta > 0 else "unchanged"
        summary[status] += 1
        items.append({
            "wo_number": number,
            "status": status,
            "published_completion_hour": old_end,
            "proposed_completion_hour": new_end,
            "delta_hours": delta,
        })

    return {"plan": _metadata(plan), "schedule_id": schedule_id, "summary": summary,
            "items": items[offset:offset + limit], "total": len(items), "offset": offset, "limit": limit}
