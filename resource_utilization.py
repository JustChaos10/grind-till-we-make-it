"""Import measured utilization windows and compute occupancy against the historical calendar."""

from datetime import datetime, timedelta, timezone
from typing import Annotated, Self

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_session
from factory_import import lock_factory, snapshot_factory
from models import Resource, ResourceUtilizationWindow
from observed_time import ObservedTime, in_utc

router = APIRouter()
Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Interval = tuple[datetime, datetime]


class ObservationInterval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    starts_at: ObservedTime
    ends_at: ObservedTime


class UtilizationImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: Source
    window_id: Reference
    resource_id: Source
    calendar_reference: Reference
    coverage_start: ObservedTime
    coverage_end: ObservedTime
    telemetry_complete: StrictBool
    scheduled_windows: list[ObservationInterval] = Field(max_length=1000)
    running_windows: list[ObservationInterval] = Field(max_length=1000)

    @model_validator(mode="after")
    def complete_historical_coverage(self) -> Self:
        if not self.telemetry_complete:
            raise ValueError("Complete telemetry coverage is required to measure utilization")
        if not self.coverage_start < self.coverage_end <= datetime.now(timezone.utc):
            raise ValueError("Coverage must be a completed time range with start before end")
        for intervals in (self.scheduled_windows, self.running_windows):
            if any(not self.coverage_start <= item.starts_at < item.ends_at <= self.coverage_end for item in intervals):
                raise ValueError("Every interval must have positive duration and be inside the coverage range")
        return self


class UtilizationReport(BaseModel):
    source: str
    window_id: str
    calendar_reference: str
    coverage_start: datetime
    coverage_end: datetime
    scheduled_hours: float
    running_hours: float
    running_in_schedule_hours: float
    running_outside_schedule_hours: float
    utilization_pct: float | None


class UtilizationPage(BaseModel):
    items: list[UtilizationReport]
    total: int
    offset: int
    limit: int


def merge_windows(windows: list[ObservationInterval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted((window.starts_at, window.ends_at) for window in windows):
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def total_duration(windows: list[Interval]) -> timedelta:
    return sum((end - start for start, end in windows), timedelta())


def shared_duration(scheduled: list[Interval], running: list[Interval]) -> timedelta:
    shared = timedelta()
    scheduled_index = running_index = 0
    while scheduled_index < len(scheduled) and running_index < len(running):
        scheduled_start, scheduled_end = scheduled[scheduled_index]
        running_start, running_end = running[running_index]
        start, end = max(scheduled_start, running_start), min(scheduled_end, running_end)
        if start < end:
            shared += end - start
        if scheduled_end <= running_end:
            scheduled_index += 1
        else:
            running_index += 1
    return shared


def report_from_window(window: ResourceUtilizationWindow) -> UtilizationReport:
    scheduled = [(datetime.fromisoformat(start), datetime.fromisoformat(end)) for start, end in window.scheduled_windows]
    running = [(datetime.fromisoformat(start), datetime.fromisoformat(end)) for start, end in window.running_windows]
    scheduled_duration = total_duration(scheduled)
    running_duration = total_duration(running)
    shared = shared_duration(scheduled, running)
    return UtilizationReport(
        source=window.source, window_id=window.window_id, calendar_reference=window.calendar_reference,
        coverage_start=in_utc(window.coverage_start), coverage_end=in_utc(window.coverage_end),
        scheduled_hours=scheduled_duration.total_seconds() / 3600,
        running_hours=running_duration.total_seconds() / 3600,
        running_in_schedule_hours=shared.total_seconds() / 3600,
        running_outside_schedule_hours=(running_duration - shared).total_seconds() / 3600,
        utilization_pct=100 * shared / scheduled_duration if scheduled_duration else None,
    )


async def import_utilization(payload: UtilizationImport, session: AsyncSession) -> dict[str, bool]:
    await lock_factory(session, write=True)
    if await session.get(Resource, payload.resource_id) is None:
        raise HTTPException(422, "Unknown resource ID")
    scheduled = [[start.isoformat(), end.isoformat()] for start, end in merge_windows(payload.scheduled_windows)]
    running = [[start.isoformat(), end.isoformat()] for start, end in merge_windows(payload.running_windows)]
    existing = await session.scalar(select(ResourceUtilizationWindow).where(
        ResourceUtilizationWindow.source == payload.source,
        ResourceUtilizationWindow.window_id == payload.window_id,
    ))
    if existing:
        if (
            existing.resource_id != payload.resource_id or existing.calendar_reference != payload.calendar_reference
            or in_utc(existing.coverage_start) != payload.coverage_start
            or in_utc(existing.coverage_end) != payload.coverage_end
            or existing.scheduled_windows != scheduled or existing.running_windows != running
        ):
            raise HTTPException(409, "This source and window ID already identify a different observation")
        return {"created": False}

    session.add(ResourceUtilizationWindow(
        source=payload.source, window_id=payload.window_id, resource_id=payload.resource_id,
        calendar_reference=payload.calendar_reference, coverage_start=payload.coverage_start,
        coverage_end=payload.coverage_end, scheduled_windows=scheduled, running_windows=running,
    ))
    await session.commit()
    return {"created": True}


@router.get("/api/resource-utilization")
async def resource_utilization(
    resource_id: Annotated[str, Query(min_length=1, max_length=80)],
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    session: AsyncSession = Depends(get_session),
) -> UtilizationPage:
    await snapshot_factory(session)
    if await session.get(Resource, resource_id) is None:
        raise HTTPException(404, "Resource not found")
    condition = ResourceUtilizationWindow.resource_id == resource_id
    total = await session.scalar(select(func.count()).select_from(ResourceUtilizationWindow).where(condition))
    windows = await session.scalars(select(ResourceUtilizationWindow).where(condition).order_by(
        ResourceUtilizationWindow.coverage_start.desc(), ResourceUtilizationWindow.id.desc(),
    ).offset(offset).limit(limit))
    return UtilizationPage(items=[report_from_window(window) for window in windows], total=total or 0,
                           offset=offset, limit=limit)
