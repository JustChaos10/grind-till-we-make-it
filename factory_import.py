"""Import audit and resource calendar reconciliation."""
from datetime import datetime, timezone
import math
import os
import uuid

from fastapi import HTTPException
from sqlalchemy import DateTime, Integer, JSON, String, select, text
from sqlalchemy.orm import Mapped, mapped_column
from starlette.concurrency import run_in_threadpool

from models import Base, FactoryMasterChange, Part, Resource, WorkOrder
from domain import ALLOYS, CONTINUOUS_STAGES, factory_code, stage_name
from seed import RECIPES
from shift_calendar import CalendarImport, ShiftCalendar, expand_shift_calendar

STALE_IMPORT_MESSAGE = "Source timestamp must be newer than the last accepted import"


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_timestamp: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created: Mapped[int] = mapped_column(Integer)
    updated: Mapped[int] = mapped_column(Integer)
    unchanged: Mapped[int] = mapped_column(Integer)
    rejected: Mapped[int] = mapped_column(Integer)
    rejected_rows: Mapped[list] = mapped_column(JSON)


def parse_timestamp(value, field="X-Source-Timestamp"):
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None or result.utcoffset() is None:
            raise ValueError
        return result.astimezone(timezone.utc)
    except (ValueError, AttributeError, OverflowError):
        raise HTTPException(status_code=422, detail=f"{field} must be an ISO 8601 timestamp with timezone") from None


async def lock_factory(session, *, write=False):
    """Keep a multi-query factory read or write on one consistent revision."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        if write:
            await session.execute(text("SELECT pg_advisory_xact_lock(449010103322)"))
        else:
            await session.execute(text("SELECT pg_advisory_xact_lock_shared(449010103322)"))
    elif dialect == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE" if write else "BEGIN"))
    else:
        raise HTTPException(status_code=503, detail="Factory locking is not supported by this database")


async def snapshot_factory(session):
    """One unchanging view of the factory for a page that only reads; call it before any query.

    PostgreSQL queues a new shared lock behind a waiting writer. With lock_factory, an import that
    waited for a running plan therefore held up every page load until the plan was done. A
    repeatable-read snapshot needs no lock: it shows the factory as it was before a save or after it,
    never part of one. Requests that solve or save must keep using lock_factory.
    """
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
    else:
        await lock_factory(session)


async def require_fresh_import_timestamp(session, source, timestamp, *, write=False):
    stamp = parse_timestamp(timestamp)
    if not stamp and os.getenv("APP_ENV", "development").lower() == "production":
        raise HTTPException(status_code=422, detail="X-Source-Timestamp is required in production")
    await lock_factory(session, write=write)
    previous = (await session.scalars(select(ImportBatch).where(
        ImportBatch.source == source,
        (ImportBatch.created + ImportBatch.updated + ImportBatch.unchanged) > 0,
    ).order_by(ImportBatch.received_at.desc()).limit(1))).first()
    if previous:
        if previous.source_timestamp and not stamp:
            raise HTTPException(status_code=409, detail="A timestamp is required after a timestamped import")
        old = previous.source_timestamp or previous.received_at
        if old.tzinfo is None:
            old = old.replace(tzinfo=timezone.utc)
        if stamp and stamp <= old:
            raise HTTPException(status_code=409, detail=STALE_IMPORT_MESSAGE)
    return stamp


async def begin_batch(session, source, timestamp, *, actor_id=None):
    stamp = await require_fresh_import_timestamp(session, source, timestamp, write=True)
    return ImportBatch(id=str(uuid.uuid4()), source=source, actor_id=actor_id, received_at=datetime.now(timezone.utc),
                       source_timestamp=stamp, created=0, updated=0, unchanged=0, rejected=0, rejected_rows=[])


def finish_batch(session, batch, created, updated, unchanged, rejected):
    batch.created, batch.updated, batch.unchanged = created, updated, unchanged
    batch.rejected, batch.rejected_rows = len(rejected), rejected
    session.add(batch)


async def import_calendar_rows(session, payload, timestamp, *, actor_id=None):
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise HTTPException(status_code=422, detail="Expected an object with a rows array")
    if len(payload["rows"]) > 10000:
        raise HTTPException(status_code=413, detail="Calendar exceeds the 10000 row import limit")
    batch = await begin_batch(session, "calendar", timestamp, actor_id=actor_id)
    resources = {r.id: r for r in (await session.scalars(select(Resource))).all()}
    seen, rejected = set(), []
    updated = unchanged = 0
    for number, row in enumerate(payload["rows"], 1):
        errors = []
        resource_id = row.get("resource_id") if isinstance(row, dict) else None
        if not isinstance(resource_id, str) or not resource_id:
            errors.append("resource_id is required")
        elif resource_id in seen:
            errors.append("duplicate resource_id in import")
        elif resource_id not in resources:
            errors.append("unknown resource_id")
        if isinstance(resource_id, str):
            seen.add(resource_id)
        windows = row.get("blackout_windows") if isinstance(row, dict) else None
        valid = isinstance(windows, list)
        parsed = []
        if valid:
            for window in windows:
                if (not isinstance(window, list) or len(window) != 2 or
                    any(isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) for v in window) or
                    window[0] < 0 or window[1] <= window[0]):
                    valid = False
                    break
                parsed.append([float(window[0]), float(window[1])])
        if valid:
            parsed.sort()
            if any(parsed[i][0] < parsed[i-1][1] for i in range(1, len(parsed))):
                valid = False
        if not valid:
            errors.append("blackout_windows must be non-overlapping [start, end] hours with 0 <= start < end")
        if errors:
            rejected.append({"row": number, "resource_id": resource_id, "errors": errors})
            continue
        resource = resources[resource_id]
        if resource.calendar_coverage is not None and row.get("replace_recurring") is not True:
            rejected.append({"row": number, "resource_id": resource_id,
                             "errors": ["set replace_recurring to true to remove recurring coverage"]})
            continue
        if resource.blackout_windows == parsed and resource.calendar_coverage is None:
            unchanged += 1
        else:
            resource.blackout_windows = parsed
            resource.calendar_coverage = None
            updated += 1
    finish_batch(session, batch, 0, updated, unchanged, rejected)
    await session.commit()
    return {"updated": updated, "unchanged": unchanged, "rejected": len(rejected),
            "rejected_rows": rejected, "batch_id": batch.id}


def _expand_calendar_rows(payload: CalendarImport):
    calendars = {}
    for row in payload.rows:
        if row.resource_id in calendars:
            raise HTTPException(422, f"Duplicate resource_id: {row.resource_id}")
        calendar = ShiftCalendar(model_hour_zero=payload.model_hour_zero, coverage_end=payload.coverage_end,
                                 **row.model_dump(exclude={"resource_id"}))
        try:
            calendars[row.resource_id] = expand_shift_calendar(calendar)
        except ValueError as exc:
            raise HTTPException(422, f"Resource {row.resource_id}: {exc}") from None
    return calendars


async def import_recurring_calendars(session, payload: CalendarImport, timestamp, *, actor_id=None):
    calendars = await run_in_threadpool(_expand_calendar_rows, payload)
    batch = await begin_batch(session, "calendar", timestamp, actor_id=actor_id)
    resources = {resource.id: resource for resource in (await session.scalars(select(Resource))).all()}
    if missing := calendars.keys() - resources.keys():
        raise HTTPException(422, f"Unknown resource_id: {sorted(missing)[0]}")
    coverage = next(iter(calendars.values()))
    for resource in resources.values():
        previous = resource.calendar_coverage
        if previous is None:
            continue
        if previous["model_hour_zero"] != coverage["model_hour_zero"]:
            raise HTTPException(409, "Recurring calendars must keep the installed model_hour_zero")
        if resource.id not in calendars and previous["coverage_end"] != coverage["coverage_end"]:
            raise HTTPException(409, "Include every recurring calendar when changing coverage_end")

    updated = unchanged = 0
    for resource_id, calendar in calendars.items():
        resource = resources[resource_id]
        windows = calendar["blackout_windows"]
        metadata = {key: calendar[key] for key in ("timezone", "model_hour_zero", "coverage_end", "coverage_hours")}
        if resource.blackout_windows == windows and resource.calendar_coverage == metadata:
            unchanged += 1
        else:
            resource.blackout_windows = windows
            resource.calendar_coverage = metadata
            updated += 1
    finish_batch(session, batch, 0, updated, unchanged, [])
    await session.commit()
    return {"updated": updated, "unchanged": unchanged, "rejected": 0, "rejected_rows": [], "batch_id": batch.id,
            "model_hour_zero": coverage["model_hour_zero"], "coverage_end": coverage["coverage_end"]}


async def freshness(session, *, source, offset, limit):
    query = select(
        ImportBatch.id, ImportBatch.source, ImportBatch.received_at, ImportBatch.source_timestamp, ImportBatch.actor_id,
        ImportBatch.created, ImportBatch.updated, ImportBatch.unchanged, ImportBatch.rejected,
    ).where(ImportBatch.source != "demo_seed")
    if source is not None:
        query = query.where(ImportBatch.source == source)
    batches = (await session.execute(
        query.order_by(ImportBatch.received_at.desc(), ImportBatch.id.desc()).offset(offset).limit(limit)
    )).mappings().all()
    return {"batches": [dict(batch) for batch in batches], "offset": offset, "limit": limit}


async def batch_rejections(session, batch_id, *, offset, limit):
    rows = await session.scalar(select(ImportBatch.rejected_rows).where(
        ImportBatch.id == batch_id, ImportBatch.source != "demo_seed",
    ))
    if rows is None:
        raise HTTPException(404, "Import batch not found")
    return {"batch_id": batch_id, "items": rows[offset:offset + limit], "total": len(rows),
            "offset": offset, "limit": limit}


async def dataset_origin(session):
    """Describe known origin without guessing the origin of pre-audit records."""
    # Only the ID: a whole batch row carries its rejected rows.
    marker_id = await session.scalar(select(ImportBatch.id).where(ImportBatch.source == "demo_seed")
                                     .order_by(ImportBatch.received_at.desc()).limit(1))
    modified = await session.scalar(select(select(ImportBatch.id).where(
        ImportBatch.source != "demo_seed", (ImportBatch.created + ImportBatch.updated) > 0,
    ).exists()))
    if marker_id is not None:
        return ("mixed" if modified else "synthetic"), marker_id
    return ("import_activity" if modified else "unknown"), None


async def dataset_metadata(session):
    has_orders = bool(await session.scalar(select(select(WorkOrder.id).exists())))
    populated = has_orders or bool(await session.scalar(select(
        select(Part.id).exists() | select(Resource.id).exists()
    )))
    kind, dataset_id = await dataset_origin(session) if populated else ("empty", None)
    profile = None
    if kind in {"synthetic", "mixed"} and dataset_id:
        # seed.py writes the marker as demo-<profile>-<uuid>; older markers are a bare UUID.
        profile = next((name for name in ("standard", "compact") if dataset_id.startswith(f"demo-{name}-")), None)
    return {
        "dataset_type": kind,
        "dataset_id": dataset_id,
        "dataset_profile": profile,
        "has_orders": has_orders,
        "seed_safe": kind in {"empty", "synthetic"} and os.getenv("APP_ENV", "development").lower() != "production",
    }

async def import_resource_rows(session, payload, timestamp, *, actor_id=None):
    """Upsert resource master records; calendars are managed separately."""
    if not isinstance(payload, dict) or not isinstance(payload.get("rows"), list):
        raise HTTPException(status_code=422, detail="Expected an object with a rows array")
    if len(payload["rows"]) > 10000:
        raise HTTPException(status_code=413, detail="Resource import exceeds the 10000 row limit")
    batch = await begin_batch(session, "resources", timestamp, actor_id=actor_id)
    resources = {r.id: r for r in (await session.scalars(select(Resource))).all()}
    names = {r.name.casefold(): r.id for r in resources.values()}
    moves = (await session.scalars(select(FactoryMasterChange).where(
        FactoryMasterChange.kind == "resource_move",
    ))).all()
    retired = {move.subject_id for move in moves}
    successors = {move.change["after"]["id"] for move in moves}
    seen = set()
    created = updated = unchanged = 0
    rejected = []
    for number, row in enumerate(payload["rows"], 1):
        errors = []
        row = row if isinstance(row, dict) else {}
        rid = row.get("resource_id")
        if not isinstance(rid, str) or not rid.strip() or len(rid) > 80:
            errors.append("resource_id must be a non-empty string of at most 80 characters")
            rid = None
        elif rid in seen:
            errors.append("duplicate resource_id in import")
        if rid:
            seen.add(rid)
        name, plant, stage = row.get("name"), row.get("plant"), stage_name(row.get("stage"))
        for value, field, maximum in ((name, "name", 120), (plant, "plant", 32)):
            if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                errors.append(f"{field} must be a non-empty string of at most {maximum} characters")
        if isinstance(name, str) and name.casefold() in names and names[name.casefold()] != rid:
            errors.append("resource name is already in use")
        if stage is None:
            errors.append("stage must be a supported stage or Site: CODE")
        capacity, setup = row.get("capacity_units"), row.get("setup_changeover_mins", 0)
        if type(capacity) is not int or capacity < 1:
            errors.append("capacity_units must be a positive integer")
        if type(setup) is not int or setup < 0:
            errors.append("setup_changeover_mins must be a non-negative integer")
        alloys, recipes = row.get("alloy_compatibility"), row.get("recipe_compatibility")
        alloys = [factory_code(value, 48, ALLOYS) for value in alloys] if isinstance(alloys, list) else [None]
        recipes = [factory_code(value, 64, RECIPES.values()) for value in recipes] if isinstance(recipes, list) else [None]
        if None in alloys or len(set(alloys)) != len(alloys):
            errors.append("alloy_compatibility must be a list of unique factory alloy IDs")
        if None in recipes or len(set(recipes)) != len(recipes):
            errors.append("recipe_compatibility must be a list of unique factory recipe IDs")
        status = row.get("status", "ACTIVE")
        if status not in ("ACTIVE", "DOWN", "INACTIVE"):
            errors.append("status must be ACTIVE, DOWN, or INACTIVE")
        existing = resources.get(rid)
        feed = row.get("continuous_feed_mins", existing.continuous_feed_mins if existing else None)
        if feed is not None:
            if type(feed) is not int or not 1 <= feed <= 60_000:
                errors.append("continuous_feed_mins must be an integer from 1 to 60000 or null")
            if stage not in CONTINUOUS_STAGES or not recipes or not alloys:
                errors.append("continuous feed requires Debinding or Sintering with approved recipes and alloy qualifications")
            if type(setup) is int and (
                (len(recipes) == 1 and setup != 0) or (len(recipes) > 1 and not 1 <= setup <= 60_000)
            ):
                errors.append("continuous setup must be zero for one recipe or 1 to 60000 minutes for multiple recipes")
        if existing and (existing.plant != plant or existing.stage != stage):
            errors.append("an existing resource's plant and stage cannot be changed")
        if rid in retired:
            errors.append("the resource identity is retired; import the successor resource instead")
        if rid in successors and status == "ACTIVE" and not alloys:
            errors.append("a moved resource requires at least one alloy qualification before activation")
        if errors:
            rejected.append({"row": number, "resource_id": rid, "errors": errors})
            continue
        values = dict(name=name, plant=plant, stage=stage, capacity_units=capacity,
                      setup_changeover_mins=setup, alloy_compatibility=alloys,
                      recipe_compatibility=recipes, status=status, continuous_feed_mins=feed)
        if existing:
            if any(getattr(existing, key) != value for key, value in values.items()):
                names.pop(existing.name.casefold(), None)
                for key, value in values.items():
                    setattr(existing, key, value)
                updated += 1
            else:
                unchanged += 1
        else:
            existing = Resource(id=rid, blackout_windows=[], **values)
            session.add(existing)
            resources[rid] = existing
            created += 1
        names[name.casefold()] = rid
    finish_batch(session, batch, created, updated, unchanged, rejected)
    await session.commit()
    return {"created": created, "updated": updated, "unchanged": unchanged,
            "rejected": len(rejected), "rejected_rows": rejected, "batch_id": batch.id}
