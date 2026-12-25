"""Import and read completed queue visits recorded by a plant system."""

from datetime import datetime
from typing import Annotated, Self

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_session
from domain import is_site_stage, stage_name
from factory_import import lock_factory, snapshot_factory
from models import Part, StageQueueVisit, WorkOrder
from observed_time import ObservedTime, in_utc

router = APIRouter()
SourceName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
VisitID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
OrderNumber = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class QueueVisitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visit_id: VisitID
    wo_number: OrderNumber
    stage: str
    entered_at: ObservedTime
    exited_at: ObservedTime

    @field_validator("stage")
    @classmethod
    def known_stage(cls, stage: str) -> str:
        name = stage_name(stage)
        if name is None:
            raise ValueError("Stage must be a standard stage or Site: CODE")
        return name

    @model_validator(mode="after")
    def ordered_timestamps(self) -> Self:
        if self.exited_at < self.entered_at:
            raise ValueError("Exit cannot precede entry")
        return self


class QueueVisitImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: SourceName
    rows: list[QueueVisitInput] = Field(min_length=1, max_length=500)

    @field_validator("rows")
    @classmethod
    def unique_ids(cls, rows: list[QueueVisitInput]) -> list[QueueVisitInput]:
        if len({row.visit_id for row in rows}) != len(rows):
            raise ValueError("Use each visit ID once per batch")
        return rows


class QueueVisit(BaseModel):
    source: str
    visit_id: str
    stage: str
    entered_at: datetime
    exited_at: datetime
    queue_hours: float


class QueueHistoryPage(BaseModel):
    items: list[QueueVisit]
    total: int
    offset: int
    limit: int


async def import_queue_visits(payload: QueueVisitImport, session: AsyncSession) -> dict[str, int]:
    await lock_factory(session, write=True)
    orders = {
        number: (order_id, route)
        for number, order_id, route in await session.execute(
            select(WorkOrder.wo_number, WorkOrder.id, Part.process_route)
            .join(Part, WorkOrder.part_id == Part.id)
            .where(WorkOrder.wo_number.in_({row.wo_number for row in payload.rows}))
        )
    }
    unknown_orders = {row.wo_number for row in payload.rows} - orders.keys()
    if unknown_orders:
        raise HTTPException(422, f"Unknown work order numbers: {', '.join(sorted(unknown_orders))}")

    existing = {
        visit.visit_id: visit for visit in await session.scalars(select(StageQueueVisit).where(
            StageQueueVisit.source == payload.source,
            StageQueueVisit.visit_id.in_([row.visit_id for row in payload.rows]),
        ))
    }
    new_visits = []
    for row in payload.rows:
        order_id, route = orders[row.wo_number]
        if is_site_stage(row.stage) and row.stage not in (route or ()):
            raise HTTPException(422, f"{row.stage} is outside the route of {row.wo_number}")
        saved = existing.get(row.visit_id)
        if saved is None:
            new_visits.append(StageQueueVisit(
                source=payload.source, visit_id=row.visit_id, work_order_id=order_id, stage=row.stage,
                entered_at=row.entered_at, exited_at=row.exited_at,
            ))
        elif (
            saved.work_order_id != order_id or saved.stage != row.stage
            or in_utc(saved.entered_at) != row.entered_at or in_utc(saved.exited_at) != row.exited_at
        ):
            raise HTTPException(409, f"Visit {row.visit_id} already identifies a different observation")

    session.add_all(new_visits)
    await session.commit()
    return {"created": len(new_visits), "unchanged": len(payload.rows) - len(new_visits)}


@router.get("/api/stage-queue-history")
async def stage_queue_history(
    work_order_id: Annotated[str, Query(min_length=1, max_length=80)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    session: AsyncSession = Depends(get_session),
) -> QueueHistoryPage:
    await snapshot_factory(session)
    if await session.get(WorkOrder, work_order_id) is None:
        raise HTTPException(404, "Work order not found")
    condition = StageQueueVisit.work_order_id == work_order_id
    total = await session.scalar(select(func.count()).select_from(StageQueueVisit).where(condition))
    visits = await session.scalars(select(StageQueueVisit).where(condition).order_by(
        StageQueueVisit.entered_at.desc(), StageQueueVisit.id.desc(),
    ).offset(offset).limit(limit))
    items = []
    for visit in visits:
        entered_at, exited_at = in_utc(visit.entered_at), in_utc(visit.exited_at)
        items.append(QueueVisit(
            source=visit.source, visit_id=visit.visit_id, stage=visit.stage,
            entered_at=entered_at, exited_at=exited_at,
            queue_hours=(exited_at - entered_at).total_seconds() / 3600,
        ))
    return QueueHistoryPage(items=items, total=total or 0, offset=offset, limit=limit)
