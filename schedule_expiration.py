"""Expire eligible schedules and unreferenced snapshots while preserving audit records."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os

from fastapi import HTTPException
from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import aliased

from factory_import import lock_factory
from models import (
    FactorySnapshot, PlanDecision, ScheduleDispatch, ScheduleLifecycleEvent, ScheduleVersion, ScheduledOperation,
    SolveRequest,
)
from provenance import utc_timestamp
from solve_controls import EXPIRED_SCHEDULE_RECEIPT

BATCH_SIZE = 50


def expiration_policy_days() -> int | None:
    days = os.getenv("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", "").strip()
    if not days:
        return None
    if len(days) > 5 or not days.isascii() or not days.isdecimal() or not 1 <= int(days) <= 36500:
        raise RuntimeError("INDOFLOW_SCHEDULE_EXPIRATION_DAYS must be between 1 and 36500")
    return int(days)


def configured_expiration_policy() -> tuple[int, int] | None:
    days = expiration_policy_days()
    interval = os.getenv("INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS", "").strip()
    if not interval:
        return None
    if days is None or len(interval) > 4 or not interval.isascii() or not interval.isdecimal() \
            or not 1 <= int(interval) <= 8760:
        raise RuntimeError(
            "Automatic schedule expiration requires INDOFLOW_SCHEDULE_EXPIRATION_DAYS and "
            "INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS (1–8760)"
        )
    return days, int(interval)


async def expire_schedule_batch(session, cutoff: datetime, preview_token: str | None, actor_id: str) -> dict:
    return await _process_batch(session, cutoff, expiration_policy_days(), actor_id,
                                apply=preview_token is not None, preview_token=preview_token)


async def expire_scheduled_batch(session, cutoff: datetime, minimum_days: int) -> dict:
    return await _process_batch(session, cutoff, minimum_days, "system:expiration", apply=True)


async def _process_batch(session, cutoff: datetime, minimum_days: int | None, actor_id: str, *,
                         apply: bool, preview_token: str | None = None) -> dict:
    if minimum_days is None:
        raise HTTPException(409, "The factory has not enabled permanent schedule expiration")
    cutoff = cutoff.astimezone(timezone.utc)
    await lock_factory(session, write=apply)
    now = datetime.now(timezone.utc)
    if cutoff > now - timedelta(days=minimum_days):
        raise HTTPException(422, f"The cutoff must be at least {minimum_days} days ago")

    related = aliased(ScheduleVersion)
    dispatched = select(ScheduleDispatch.id).where(ScheduleDispatch.schedule_version_id == ScheduleVersion.id).exists()
    decided = select(PlanDecision.id).where(PlanDecision.schedule_version_id == ScheduleVersion.id).exists()
    referenced = select(related.id).where(
        related.provenance["reference_schedule_version_id"].as_string() == ScheduleVersion.id,
    ).exists()
    snapshot_id = ScheduleVersion.provenance["input_snapshot_id"].as_string()
    rows = (await session.execute(
        select(ScheduleVersion.id, ScheduleVersion.mode, ScheduleVersion.archived_at,
               snapshot_id.label("snapshot_id"))
        .where(ScheduleVersion.archived_at <= cutoff, ~dispatched, ~decided, ~referenced)
        .order_by(ScheduleVersion.archived_at, ScheduleVersion.id)
        .limit(BATCH_SIZE + 1)
    )).all()
    batch = rows[:BATCH_SIZE]
    items = [{"id": row.id, "mode": row.mode, "archived_at": utc_timestamp(row.archived_at)} for row in batch]
    timestamp = utc_timestamp(cutoff)
    token = sha256(json.dumps([timestamp, items], sort_keys=True).encode()).hexdigest() if items else None
    if preview_token is not None and preview_token != token:
        raise HTTPException(409, "The eligible batch changed. Preview it again before deletion")
    if apply and batch:
        await _delete_batch(session, [row.id for row in batch],
                            {row.snapshot_id for row in batch if row.snapshot_id}, actor_id, now, cutoff)
    return {"archived_through": timestamp, "applied": apply,
            "preview_token": token if not apply else None, "has_more": len(rows) > BATCH_SIZE,
            "items": items}


async def _delete_batch(session, ids: list[str], snapshots: set[str], actor_id: str,
                        now: datetime, cutoff: datetime) -> None:
    response = SolveRequest.response
    references = (
        response["baseline"]["schedule_version_id"], response["optimized"]["schedule_version_id"],
        response["saved_scenario"]["id"], response["saved_scenario"]["reference_id"],
    )
    await session.execute(update(SolveRequest).where(or_(*(
        item.as_string().in_(ids) for item in references
    ))).values(response=EXPIRED_SCHEDULE_RECEIPT))
    await session.execute(delete(ScheduledOperation).where(ScheduledOperation.schedule_version_id.in_(ids)))
    await session.execute(delete(ScheduleVersion).where(ScheduleVersion.id.in_(ids)))
    if snapshots:
        still_referenced = select(ScheduleVersion.id).where(
            ScheduleVersion.provenance["input_snapshot_id"].as_string() == FactorySnapshot.id,
        ).exists()
        await session.execute(delete(FactorySnapshot).where(FactorySnapshot.id.in_(snapshots), ~still_referenced))
    session.add_all([
        ScheduleLifecycleEvent(schedule_version_id=schedule_id, occurred_at=now, action="expire",
                               source="expiration", actor_id=actor_id, retention_cutoff=cutoff)
        for schedule_id in ids
    ])
    await session.commit()
