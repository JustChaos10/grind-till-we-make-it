"""FastAPI entry point for IndoFlow production planning and execution evidence."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
import csv
from hashlib import sha256
import hashlib
import hmac
import io
import json
import math
import os
import re
import logging
from collections import Counter, defaultdict
from functools import partial
from itertools import islice
from time import perf_counter
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal
from fastapi import Depends, FastAPI, Header, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import (
    BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator,
)
from sqlalchemy import func, insert, or_, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.exc import IntegrityError

from admin_accounts import configured_accounts, named_actor
from baseline import schedule as run_baseline
from database import SessionLocal, get_session, init_db
from domain import (
    ALLOYS, DEFAULT_PLANNING_GRID, INSPECTION_STAGE, MAX_PLANNING_HOURS, ORDER_STATUSES, SEGMENTS, STAGES,
    TERMINAL_ORDER_STATUSES, UNSCHEDULABLE_ORDER_STATUSES, OperationResult, OrderSpec,
    PlanningGrid, continuous_feed, continuous_recipe_allowed, default_route, eligible_resources, factory_code,
    is_site_stage, planning_part, planning_resource,
    stage_name, stage_plants, validate_route,
)
import factory_import  # noqa: F401 - register metadata before database initialization.
from erp_feed import MAX_ERP_CSV_BYTES, configured_erp_feed, configured_erp_sync_interval, fetch_erp_csv
from erp_lots import split_lots
from exception_inbox import ExceptionItem, build_exceptions, router as exception_inbox_router
from execution_wip import apply_execution_wip, preview_execution_wip
from kept_plans import Plan, capped_seconds, kept_plans, plan_key
from planning_insights import adherence, objective_option, promise_summary, release_change
from factory_validation import FactoryDataError, validate_factory_data
from factory_readiness import factory_readiness
from master_data_changes import ResourceMove, SkuChange, change_master_data
from models import (
    FactoryMasterChange, FactorySnapshot, Part, PlanDecision, ProductionEvent, QualityInspection, QualityRelease, Resource,
    ScheduleDispatch, ScheduleExecutionEvent,
    ScheduleLifecycleEvent, ScheduleVersion, ScheduledOperation, WorkOrder, open_work_orders,
)
from plant_transfers import erp_transfers
from observed_time import ObservedTime, in_utc
from published_schedules import PublishedScheduleInput, router as published_schedule_router, save_published_schedule
from quality_release import configured_release_codes, pending_hold, release_evidence
from replay_verification import REPLAY_VERIFICATION_VERSION, schedule_result_fingerprint, solver_runtime
from runtime_archive import archive_current_runtime, load_runtime_archive
from seed import RECIPES, seed_database
from request_telemetry import RequestTelemetry
from shift_calendar import CalendarImport, ShiftCalendar, expand_shift_calendar
from solver import (
    CP_SAT_RANDOM_SEED, CP_SAT_SEARCH_WORKERS, OBJECTIVE_WEIGHTS, apply_configured_limits, deterministic_wall_seconds,
    ObjectiveProfile, SchedulingError, exceeds_cp_sat_model_budget, schedule_objective_value,
    solve as run_solver, uses_continuous_furnace,
)
from solve_controls import claim_request, check_deadline, request_deadline, search_turns, solve_pool
from schedule_expiration import configured_expiration_policy, expire_schedule_batch, expire_scheduled_batch
from stage_queue_history import QueueVisitImport, import_queue_visits, router as stage_queue_router
from resource_utilization import UtilizationImport, import_utilization, router as resource_utilization_router
from transport_capacity import configured_transport_capacity, plan_capacity, scheduled_trips
from validator import ScheduleValidationError, validate_schedule_rows
from verify_replay_bundle import BUNDLE_VERSION, MAX_BUNDLE_BYTES, check_bundle
from work_order_lot_splits import apply_split, preview_split
from work_order_transfers import order_transfer_plan

logger = logging.getLogger("indoflow.import")
retention_logger = logging.getLogger("indoflow.retention")
erp_sync_logger = logging.getLogger("indoflow.erp_sync")
# Separate from the factory revision lock acquired during import.
ERP_SYNC_LOCK = 449010103323
RETENTION_BATCH_SIZE = 50
RETENTION_BATCHES_PER_PASS = 20
MAX_ERP_CSV_ROWS = 10_000
# One process answers every request, so a large import lets the others run after this many rows.
IMPORT_TURN_ROWS = 200
# The import history keeps every rejected row and its reasons; the log only needs enough to notice the problem.
LOGGED_REJECTIONS = 5
MAX_OPERATION_PINS = 100
MAX_FREEZE_OPERATIONS = 3_000
CP_SAT_PIN_LIMIT = 20
# A planner may have to wait for the early search that is running, so longer searches are not started early.
MAX_EARLY_SEARCH_SECONDS = 5
CYCLE_TIME_COLUMNS = {
    "Molding": "molding_cycle_mins",
    "Debinding": "debinding_cycle_mins",
    "Sintering": "sintering_cycle_mins",
    "CNC Machining": "cnc_machining_cycle_mins",
    "Finishing": "finishing_cycle_mins",
    INSPECTION_STAGE: "quality_inspection_cycle_mins",
}


def configured_planning_grid() -> PlanningGrid:
    minutes = os.getenv("INDOFLOW_PLANNING_STEP_MINUTES", str(DEFAULT_PLANNING_GRID.step_minutes)).strip()
    if minutes not in {"1", "5", "15"}:
        raise RuntimeError("INDOFLOW_PLANNING_STEP_MINUTES must be 1, 5, or 15")
    return PlanningGrid(int(minutes))


MIN_PRODUCTION_TOKEN_LENGTH = 32


def _switched_on(name: str) -> bool:
    value = os.getenv(name, "").strip().lower()
    if value in ("", "0", "false", "no"):
        return False
    if value in ("1", "true", "yes"):
        return True
    raise RuntimeError(f"{name} must be true or false")


def deterministic_search_enabled() -> bool:
    """INDOFLOW_DETERMINISTIC_SEARCH: every solve returns the same plan for the same inputs."""
    return _switched_on("INDOFLOW_DETERMINISTIC_SEARCH")


def early_planning_enabled() -> bool:
    """INDOFLOW_EARLY_PLANNING: after an optimize, plan the other goals before anyone asks for them."""
    return _switched_on("INDOFLOW_EARLY_PLANNING")


def _check_solve_deadline(max_solver_seconds: float, _budget: int) -> None:
    """A scenario runs two solves; deterministic ones may take several times the limit.

    With deterministic search everywhere, an objective comparison runs one such solve per objective,
    and may first wait for an early one.
    """
    try:
        deadline = float(os.getenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "30"))
    except ValueError as exc:
        raise RuntimeError("INDOFLOW_SOLVE_DEADLINE_SECONDS must be a number of seconds") from exc
    solves = len(OBJECTIVE_WEIGHTS) + early_planning_enabled() if deterministic_search_enabled() else 2
    required = solves * deterministic_wall_seconds(max_solver_seconds) + 5
    if deadline < required:
        raise RuntimeError(
            f"INDOFLOW_SOLVE_DEADLINE_SECONDS must be at least {required:g} for a "
            f"{max_solver_seconds:g}-second solver limit"
        )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    retention_policy = configured_retention_policy()
    expiration_policy = configured_expiration_policy()
    admin_accounts = configured_accounts()
    validate_observation_credentials(admin_accounts)
    erp_feed = configured_erp_feed()
    erp_sync_interval = configured_erp_sync_interval(erp_feed is not None)
    configured_release_codes()
    configured_planning_grid()
    configured_transport_capacity()
    early_planning_enabled()
    _check_solve_deadline(*apply_configured_limits())
    if os.getenv("APP_ENV", "development").lower() == "production":
        shared_token = os.getenv("INDOFLOW_ADMIN_TOKEN", "")
        if not os.getenv("INDOFLOW_API_TOKEN") or not (shared_token or admin_accounts):
            raise RuntimeError("Production requires INDOFLOW_API_TOKEN and configured administrator credentials")
        if _matches_configured_token(shared_token, "INDOFLOW_API_TOKEN"):
            raise RuntimeError("Production requires separate API and administrator tokens")
        reviewer_token = os.getenv("INDOFLOW_REVIEWER_TOKEN", "")
        if reviewer_token and reviewer_token in {os.getenv("INDOFLOW_API_TOKEN"), shared_token}:
            raise RuntimeError("Production requires a reviewer token different from the API and administrator tokens")
        for name, value in (("INDOFLOW_API_TOKEN", os.getenv("INDOFLOW_API_TOKEN", "")),
                            ("INDOFLOW_ADMIN_TOKEN", shared_token),
                            ("INDOFLOW_REVIEWER_TOKEN", reviewer_token)):
            if value and len(value) < MIN_PRODUCTION_TOKEN_LENGTH:
                raise RuntimeError(
                    f"Production requires {name} to be at least {MIN_PRODUCTION_TOKEN_LENGTH} characters"
                )
        database_url = os.getenv("DATABASE_URL", "")
        if not database_url.startswith(("postgresql+asyncpg://", "postgresql://")):
            raise RuntimeError("Production requires DATABASE_URL using PostgreSQL")
    else:
        await init_db()
    tasks = []
    if retention_policy is not None:
        tasks.append(asyncio.create_task(run_schedule_retention(*retention_policy)))
    if expiration_policy is not None:
        tasks.append(asyncio.create_task(run_schedule_expiration(*expiration_policy)))
    if erp_sync_interval is not None:
        tasks.append(asyncio.create_task(run_erp_sync(erp_sync_interval)))
    try:
        yield
    finally:
        search_turns.stop_early()
        kept_plans.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ScheduleArchiveRequest(StrictModel):
    archived: bool


class InspectionRequest(StrictModel):
    wo_number: str = Field(min_length=1, max_length=40)
    reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    passed: bool


class InspectionApproval(StrictModel):
    inspection_id: str = Field(min_length=1, max_length=80)
    code: str = Field(min_length=1, max_length=64)


class QualityTransferReceipt(StrictModel):
    inspection_id: str = Field(min_length=1, max_length=80)
    destination_plant: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    arrived_at: str = Field(min_length=1, max_length=64)


class ScheduleRetentionRequest(StrictModel):
    created_through: str = Field(min_length=1, max_length=64)
    apply: bool = False
    limit: int = Field(default=50, ge=1, le=200)


class ScheduleExpirationRequest(StrictModel):
    archived_through: str = Field(min_length=1, max_length=64)
    preview_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class SeedResponse(StrictModel):
    message: str
    resources: int
    parts: int
    work_orders: int


class StageQueue(StrictModel):
    stage: str
    queue_depth: int
    avg_wip_age_hours: float


class BoardAlert(StrictModel):
    kind: Literal["resource_down", "stage_queue", "modeled_busy_hours"]
    title: str
    message: str
    subject_id: str | None = None


class RouteMapCell(StrictModel):
    plant: str
    stage: str
    orders: int


class RouteMapTransfer(StrictModel):
    origin: str
    destination: str
    stage: str
    orders: int


class RouteMap(StrictModel):
    """Open orders by plant and current stage, and the cross-plant moves still ahead of them."""
    plants: list[str]
    stages: list[str]
    cells: list[RouteMapCell]
    transfers: list[RouteMapTransfer]
    unassigned_orders: int


class DueOrder(StrictModel):
    wo_number: str
    stage: str
    plant: str | None
    due_date_hours: float
    priority: int


class NeedsDecision(StrictModel):
    """The first items of GET /api/exceptions, so the board agrees with that page."""
    total: int
    counts_by_kind: dict[str, int]
    items: list[ExceptionItem]


class FlowBoardResponse(StrictModel):
    total_wip_orders: int
    avg_wip_age_hours: float
    queues: list[StageQueue]
    # Legacy text alerts, unchanged for existing clients; `alerts` carries the typed form.
    active_bottleneck_alerts: list[str]
    alerts: list[BoardAlert] = []
    route_map: RouteMap | None = None
    # Orders on hold are open but not schedulable; the two due fields leave them out.
    orders_on_hold: int = 0
    due_within_72h: int = 0
    due_next: list[DueOrder] = []
    needs_decision: NeedsDecision | None = None
    # The body of GET /api/factory/metadata, so the page needs no third request.
    dataset: dict | None = None


class FreezeWindow(StrictModel):
    source_schedule_id: str = Field(min_length=1, max_length=80)
    before_hour: float = Field(gt=0, le=MAX_PLANNING_HOURS)


class OptimizeRequest(StrictModel):
    time_limit_seconds: float = Field(default=5.0, ge=0.1, le=60.0)
    objective_profile: ObjectiveProfile = "balanced"
    pin_operation_ids: list[Annotated[str, StringConstraints(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=MAX_OPERATION_PINS,
    )
    freeze_window: FreezeWindow | None = None

    @model_validator(mode="after")
    def use_one_pin_selection(self) -> OptimizeRequest:
        if self.pin_operation_ids and self.freeze_window is not None:
            raise ValueError("Use operation pins or a freeze window for each optimization")
        return self


class ResourceOutage(StrictModel):
    resource_id: str = Field(min_length=1, max_length=80)
    start_hour: float = Field(ge=0, lt=MAX_PLANNING_HOURS)
    end_hour: float = Field(gt=0, le=MAX_PLANNING_HOURS)

    @model_validator(mode="after")
    def end_follows_start(self) -> ResourceOutage:
        if self.end_hour <= self.start_hour:
            raise ValueError("Outage end must be after its start")
        return self


class OrderOverride(StrictModel):
    work_order_id: str = Field(min_length=1, max_length=80)
    quantity: int | None = Field(default=None, ge=1, le=2_147_483_647)
    due_date_hours: float | None = Field(
        default=None, ge=-MAX_PLANNING_HOURS, le=MAX_PLANNING_HOURS,
    )
    priority: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def has_change(self) -> OrderOverride:
        if self.quantity is None and self.due_date_hours is None and self.priority is None:
            raise ValueError("Set quantity, due hour, or priority")
        return self


class InspectionReading(StrictModel):
    characteristic: str = Field(min_length=1, max_length=120)
    measured_value: float = Field(allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=24)
    nominal_value: float | None = Field(default=None, allow_inf_nan=False)
    lower_limit: float | None = Field(default=None, allow_inf_nan=False)
    upper_limit: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_recorded_limits(self):
        if self.lower_limit is not None and self.upper_limit is not None and self.lower_limit > self.upper_limit:
            raise ValueError("lower_limit must not exceed upper_limit")
        return self


class ProductionEventInput(StrictModel):
    source: str = Field(min_length=1, max_length=80)
    external_event_id: str = Field(min_length=1, max_length=128)
    wo_number: str = Field(min_length=1, max_length=40)
    stage: str = Field(min_length=1, max_length=32)
    event_type: Literal["STARTED", "COMPLETED", "BLOCKED", "QUALITY_HOLD", "QUALITY_RELEASED", "INSPECTION_RECORDED"]
    event_at: ObservedTime
    resource_id: str | None = Field(default=None, max_length=80)
    lot_id: str | None = Field(default=None, max_length=100)
    batch_id: str | None = Field(default=None, max_length=100)
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    readings: list[InspectionReading] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def require_inspection_readings(self):
        if self.event_type == "INSPECTION_RECORDED" and not self.readings:
            raise ValueError("INSPECTION_RECORDED requires at least one measurement reading")
        return self


class ProductionEventBatch(StrictModel):
    events: list[ProductionEventInput] = Field(min_length=1, max_length=200)


class ScenarioRequest(StrictModel):
    down_resource_ids: list[str] = Field(default_factory=list)
    resource_outages: list[ResourceOutage] = Field(default_factory=list, max_length=50)
    rush_order_ids: list[str] = Field(default_factory=list)
    order_overrides: list[OrderOverride] = Field(default_factory=list, max_length=50)
    demand_spike_pct: float = Field(default=0.0, ge=0.0, le=300.0)
    time_limit_seconds: float = Field(default=5.0, ge=0.1, le=60.0)
    objective_profile: ObjectiveProfile = "balanced"
    save_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None


class OrderPromiseRequest(StrictModel):
    sku_code: str = Field(min_length=1, max_length=40)
    quantity: int = Field(ge=1, le=1_000_000)
    priority: int = Field(ge=1, le=5)
    requested_due_hours: float = Field(gt=0, le=MAX_PLANNING_HOURS)
    plant: str | None = Field(default=None, min_length=1, max_length=32)
    objective_profile: ObjectiveProfile = "balanced"
    time_limit_seconds: float = Field(default=5.0, ge=0.1, le=60.0)


class ObjectiveComparisonRequest(StrictModel):
    time_limit_seconds: float = Field(default=5.0, ge=0.1, le=60.0)


class PlanDecisionRequest(StrictModel):
    decision: Literal["accepted", "rejected", "needs_changes"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


class ScenarioReplayRequest(StrictModel):
    schedule_id: str = Field(min_length=1, max_length=80)
    time_limit_seconds: float | None = Field(default=None, ge=0.1, le=60.0)
    source: Literal["saved", "current", "verified"] | None = None

    @model_validator(mode="after")
    def validate_verified_budget(self):
        if self.source == "verified" and self.time_limit_seconds is not None:
            raise ValueError("Verified replay requires the original solve budget")
        return self


app = FastAPI(
    title="IndoFlow Scheduling API",
    version="1.0.0",
    lifespan=lifespan,
    description=(
        "Constraint-aware production scheduling and decision support for "
        "metal injection molding plants, with append-only execution evidence. "
        "Schedule runs and normalized production events are stored; optimization "
        "and event imports never change work orders or shop-floor state."
    ),
)
bearer_scheme = HTTPBearer(auto_error=False)
origins = [item.strip() for item in os.getenv(
    "CORS_ORIGINS", "http://localhost:3000,http://localhost:5173"
).split(",") if item.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(RequestTelemetry)


def _matches_configured_token(token: str, variable: str) -> bool:
    expected = os.getenv(variable, "")
    return bool(expected) and hmac.compare_digest(token.encode(), expected.encode())


def _planner_credential(credentials: HTTPAuthorizationCredentials | None) -> str | None:
    """Return "planner", "reviewer", or None in open development mode; raise 401 otherwise."""
    if (
        os.getenv("APP_ENV", "development").lower() != "production"
        and not any(os.getenv(name, "") for name in (
            "INDOFLOW_API_TOKEN", "INDOFLOW_REVIEWER_TOKEN", "INDOFLOW_ADMIN_TOKEN", "INDOFLOW_ADMIN_USERS_FILE",
        ))
    ):
        return None
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else ""
    if token and _matches_configured_token(token, "INDOFLOW_API_TOKEN"):
        return "planner"
    if token and _matches_configured_token(token, "INDOFLOW_REVIEWER_TOKEN"):
        return "reviewer"
    raise HTTPException(status_code=401, detail="Valid IndoFlow bearer token required", headers={"WWW-Authenticate": "Bearer"})


async def require_api_access(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    _planner_credential(credentials)


async def require_schedule_write(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    """Planner routes that run or save schedules refuse the read-only reviewer credential."""
    if _planner_credential(credentials) == "reviewer":
        raise HTTPException(status_code=403, detail="Reviewer credentials are read-only")


async def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str | None:
    return authenticate_admin(credentials)


def authenticate_admin(
    credentials: HTTPAuthorizationCredentials | None, *, allow_development: bool = True,
) -> str | None:
    admin_token = os.getenv("INDOFLOW_ADMIN_TOKEN", "")
    accounts = configured_accounts()
    if (allow_development and os.getenv("APP_ENV", "development").lower() != "production"
            and not accounts and not admin_token and not os.getenv("INDOFLOW_API_TOKEN")):
        return None
    if not (admin_token or accounts):
        raise HTTPException(status_code=503, detail="Administrator credentials are not configured")
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else ""
    actor = named_actor(token, accounts)
    if actor is not None:
        return actor
    if token and _matches_configured_token(token, "INDOFLOW_ADMIN_TOKEN"):
        return None
    raise HTTPException(status_code=403, detail="Administrator bearer token required")


OBSERVATION_FEEDS = ("INDOFLOW_MACHINE_ACTIVITY", "INDOFLOW_QUEUE_VISITS")
DISPATCH_FEED = "INDOFLOW_DISPATCH"


def validate_observation_credentials(admin_accounts: tuple[tuple[str, str], ...]) -> None:
    seen_tokens = {os.getenv(name, "") for name in ("INDOFLOW_API_TOKEN", "INDOFLOW_ADMIN_TOKEN")}
    for prefix in (*OBSERVATION_FEEDS, DISPATCH_FEED):
        token = os.getenv(f"{prefix}_TOKEN", "")
        source = os.getenv(f"{prefix}_SOURCE", "")
        if not (token or source):
            continue
        if (
            len(token) != 64 or any(char not in "0123456789abcdef" for char in token)
            or not source or source.strip() != source or len(source) > 80
            or token in seen_tokens or named_actor(token, admin_accounts) is not None
        ):
            raise RuntimeError(f"{prefix} requires a unique 64-character lowercase hexadecimal token and a source")
        seen_tokens.add(token)


def authenticate_observation(
    prefix: str, source: str, credentials: HTTPAuthorizationCredentials | None,
) -> None:
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else ""
    if token and _matches_configured_token(token, f"{prefix}_TOKEN"):
        if source != os.getenv(f"{prefix}_SOURCE"):
            raise HTTPException(status_code=403, detail="Observation source does not match the feed credential")
        return
    collector_configured = any(os.getenv(f"{feed}_TOKEN") for feed in OBSERVATION_FEEDS)
    authenticate_admin(credentials, allow_development=not collector_configured)


from provenance import (  # noqa: E402
    REPLAY_SNAPSHOT_VERSION, factory_fingerprint, factory_snapshot_payload, load_replay_snapshot,
    router as provenance_router, save_replay_snapshot, snapshot_fingerprint, utc_timestamp,
)


class DispatchApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_version_id: str = Field(min_length=1, max_length=80)
    planning_origin: ObservedTime
    # Required to release a plan whose latest planner decision is against it.
    override_reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)] | None = None


class DispatchExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dispatch_id: int = Field(ge=1, le=2_147_483_647)
    event_id: str = Field(min_length=1, max_length=120)
    operation_id: str = Field(min_length=1, max_length=80)
    status: Literal["IN_PROGRESS", "COMPLETED", "CANCELED"]
    occurred_at: ObservedTime


async def require_dispatch_feed(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> str:
    source = os.getenv(f"{DISPATCH_FEED}_SOURCE", "")
    if not source or not os.getenv(f"{DISPATCH_FEED}_TOKEN"):
        raise HTTPException(503, "Schedule dispatch feed is not configured")
    token = credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else ""
    if not token or not _matches_configured_token(token, f"{DISPATCH_FEED}_TOKEN"):
        raise HTTPException(403, "Schedule dispatch feed bearer token required")
    return source


def dispatch_summary(row: ScheduleDispatch) -> dict:
    return {
        "id": row.id,
        "schedule_version_id": row.schedule_version_id,
        "source": row.source,
        "released_by": row.actor_id,
        "released_at": utc_timestamp(row.released_at),
        "planning_origin": utc_timestamp(row.planning_origin),
        "operation_count": len(row.manifest["operations"]) if row.operation_count is None else row.operation_count,
    }


def dispatch_event(row: ScheduleExecutionEvent) -> dict:
    return {
        "id": row.id,
        "dispatch_id": row.dispatch_id,
        "event_id": row.event_id,
        "operation_id": row.operation_id,
        "status": row.status,
        "occurred_at": utc_timestamp(row.occurred_at),
    }


async def _latest_decision(session: AsyncSession, schedule_id: str) -> PlanDecision | None:
    return await session.scalar(select(PlanDecision).where(
        PlanDecision.schedule_version_id == schedule_id,
    ).order_by(PlanDecision.id.desc()).limit(1))


def _needs_override(decision: PlanDecision | None) -> bool:
    return decision is not None and decision.decision in ("rejected", "needs_changes")


@app.get("/api/admin/schedule-dispatch/preview")
async def preview_schedule_dispatch(
    schedule_version_id: Annotated[str, Query(min_length=1, max_length=80)],
    session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict:
    """What the administrator should know before releasing: the planner's latest decision."""
    if actor_id is None:
        raise HTTPException(403, "Named administrator required")
    if await session.get(ScheduleVersion, schedule_version_id) is None:
        raise HTTPException(404, "Saved schedule not found")
    latest = await _latest_decision(session, schedule_version_id)
    return {
        "schedule_version_id": schedule_version_id,
        "latest_decision": _decision_view(latest) if latest else None,
        "override_reason_required": _needs_override(latest),
    }


@app.post("/api/admin/schedule-dispatch")
async def approve_schedule_dispatch(
    request: DispatchApproval,
    session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "Named administrator required")
    source = os.getenv(f"{DISPATCH_FEED}_SOURCE", "")
    if not source or not os.getenv(f"{DISPATCH_FEED}_TOKEN"):
        raise HTTPException(503, "Schedule dispatch feed is not configured")
    planning_origin = request.planning_origin.astimezone(timezone.utc)
    origin = utc_timestamp(planning_origin)
    await factory_import.lock_factory(session, write=True)
    version = await session.scalar(select(ScheduleVersion).where(
        ScheduleVersion.id == request.schedule_version_id,
    ).with_for_update())
    if version is None:
        raise HTTPException(404, "Saved schedule not found")
    existing = await session.scalar(select(ScheduleDispatch).where(ScheduleDispatch.schedule_version_id == version.id))
    if existing:
        if existing.source != source or utc_timestamp(existing.planning_origin) != origin:
            raise HTTPException(409, "Schedule was released with a different destination or planning origin")
        return dispatch_summary(existing)
    provenance = version.provenance or {}
    if version.archived_at or version.mode != "INDOFLOW_OPTIMIZED" or not provenance.get("feasible"):
        raise HTTPException(409, "Only active, feasible optimizer schedules can be released")
    decision = await _latest_decision(session, version.id)
    if _needs_override(decision) and request.override_reason is None:
        verdict = "rejected this plan" if decision.decision == "rejected" else "asked for changes to this plan"
        raise HTTPException(
            409, f"{decision.actor} {verdict}: {decision.reason}. Give an override reason to release it anyway.",
        )
    calendar_origin = provenance.get("model_hour_zero")
    if calendar_origin and utc_timestamp(factory_import.parse_timestamp(calendar_origin, "model_hour_zero")) != origin:
        raise HTTPException(409, "Planning origin must match the saved factory calendar")
    resources, parts, work_orders = await _load_factory(session)
    if provenance.get("input_snapshot_id") != factory_fingerprint(resources, parts, work_orders):
        raise HTTPException(409, "Factory inputs changed. Optimize again before releasing a schedule.")
    latest = await session.scalar(select(ScheduleDispatch).order_by(ScheduleDispatch.id.desc()).limit(1))
    if latest is not None:
        terminal_operations = await session.scalar(select(func.count()).select_from(ScheduleExecutionEvent).where(
            ScheduleExecutionEvent.dispatch_id == latest.id,
            ScheduleExecutionEvent.status.in_(("COMPLETED", "CANCELED")),
        ))
        if terminal_operations != len(latest.manifest["operations"]):
            raise HTTPException(409, "Finish or cancel all operations in the current release first")
    rows = (await session.execute(
        select(ScheduledOperation, WorkOrder.wo_number, WorkOrder.source_order_number)
        .join(WorkOrder, WorkOrder.id == ScheduledOperation.work_order_id)
        .where(ScheduledOperation.schedule_version_id == version.id)
        .order_by(ScheduledOperation.start_hour, ScheduledOperation.id)
    )).all()
    if not rows:
        raise HTTPException(409, "Schedule has no operations to release")
    transport_trips = []
    if any(order.stage_transfers for order in work_orders):
        if provenance.get("operation_count") != len(rows) or "planning_step_minutes" not in provenance:
            raise HTTPException(409, "Optimize again before checking transport for this release.")
        try:
            grid = PlanningGrid(provenance["planning_step_minutes"])
            trips = scheduled_trips((operation for operation, _, _ in rows), resources, work_orders, grid)
            if trips:
                capacity = configured_transport_capacity()
                if capacity is None:
                    raise ValueError("Transport fleet and dock capacity are not configured")
                transport = await solve_pool.run(
                    lambda: plan_capacity(trips, capacity, grid, planning_origin), wait_for_early=False,
                )
                if transport["status"] != "feasible":
                    raise ValueError(transport["detail"])
                transport_trips = transport["trips"]
        except (KeyError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
    operations = [{
        "id": operation.id,
        "work_order_id": operation.work_order_id,
        "work_order_number": wo_number,
        "source_order_number": source_order_number,
        "resource_id": operation.resource_id,
        "stage": operation.stage,
        "batch_id": operation.batch_id,
        "start_hour": operation.start_hour,
        "end_hour": operation.end_hour,
    } for operation, wo_number, source_order_number in rows]
    manifest = {"schema_version": 1, "input_snapshot_id": provenance["input_snapshot_id"], "operations": operations}
    if transport_trips:
        manifest["transport_trips"] = transport_trips
    if _needs_override(decision):
        manifest["decision_override"] = {
            "decision_id": decision.id, "decision": decision.decision, "reason": request.override_reason,
        }
    release = ScheduleDispatch(
        schedule_version_id=version.id, source=source, actor_id=actor_id,
        released_at=datetime.now(timezone.utc), planning_origin=planning_origin, manifest=manifest,
        operation_count=len(operations),
    )
    session.add(release)
    await session.commit()
    return dispatch_summary(release)


@app.get("/api/admin/schedule-dispatch")
async def schedule_dispatch_status(
    schedule_version_id: Annotated[str, Query(min_length=1, max_length=80)],
    after_id: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "Named administrator required")
    release = await session.scalar(select(ScheduleDispatch).where(
        ScheduleDispatch.schedule_version_id == schedule_version_id,
    ))
    if release is None:
        raise HTTPException(404, "Released schedule not found")
    events = (await session.scalars(select(ScheduleExecutionEvent).where(
        ScheduleExecutionEvent.dispatch_id == release.id, ScheduleExecutionEvent.id > after_id,
    ).order_by(ScheduleExecutionEvent.id).limit(101))).all()
    page = events[:100]
    return {
        **dispatch_summary(release),
        "decision_override": release.manifest.get("decision_override"),
        "events": [dispatch_event(event) for event in page],
        "next_after_id": page[-1].id if page else after_id,
        "has_more": len(events) > len(page),
    }


@app.get("/api/integration/schedule-dispatch")
async def dispatch_feed(
    dispatch_id: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
    after_id: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    source: str = Depends(require_dispatch_feed),
    session: AsyncSession = Depends(get_session),
) -> dict:
    statement = select(ScheduleDispatch).where(ScheduleDispatch.source == source)
    if dispatch_id is not None:
        release = await session.scalar(statement.where(ScheduleDispatch.id == dispatch_id))
        if release is None:
            raise HTTPException(404, "Released schedule not found")
        # The override records an internal discussion; the receiving system gets only the release.
        manifest = {key: value for key, value in release.manifest.items() if key != "decision_override"}
        return {**dispatch_summary(release), **manifest}
    releases = (await session.scalars(
        statement.options(defer(ScheduleDispatch.manifest))  # Each file can be megabytes; a summary needs none.
        .where(ScheduleDispatch.id > after_id).order_by(ScheduleDispatch.id).limit(51)
    )).all()
    page = releases[:50]
    for release in page:
        if release.operation_count is None:  # Saved without the count, so this file must be read after all.
            await session.refresh(release, ["manifest"])
    return {
        "items": [dispatch_summary(release) for release in page],
        "next_after_id": page[-1].id if page else after_id,
        "has_more": len(releases) > len(page),
    }


@app.post("/api/integration/schedule-execution")
async def record_schedule_execution(
    request: DispatchExecution,
    source: str = Depends(require_dispatch_feed),
    session: AsyncSession = Depends(get_session),
) -> dict:
    await factory_import.lock_factory(session, write=True)
    release = await session.scalar(select(ScheduleDispatch).where(
        ScheduleDispatch.id == request.dispatch_id, ScheduleDispatch.source == source,
    ))
    if release is None:
        raise HTTPException(404, "Released schedule not found")
    occurred_at = utc_timestamp(request.occurred_at)
    previous_receipt = await session.scalar(select(ScheduleExecutionEvent).where(
        ScheduleExecutionEvent.dispatch_id == release.id, ScheduleExecutionEvent.event_id == request.event_id,
    ))
    if previous_receipt:
        if (previous_receipt.operation_id, previous_receipt.status, utc_timestamp(previous_receipt.occurred_at)) != (
            request.operation_id, request.status, occurred_at,
        ):
            raise HTTPException(409, "Event ID already identifies a different receipt")
        return dispatch_event(previous_receipt)
    if not any(operation["id"] == request.operation_id for operation in release.manifest["operations"]):
        raise HTTPException(404, "Operation is not in this release")
    if request.occurred_at < datetime.fromisoformat(utc_timestamp(release.released_at)):
        raise HTTPException(409, "Execution occurred before the schedule was released")
    latest = await session.scalar(select(ScheduleExecutionEvent).where(
        ScheduleExecutionEvent.dispatch_id == release.id, ScheduleExecutionEvent.operation_id == request.operation_id,
    ).order_by(ScheduleExecutionEvent.id.desc()).limit(1))
    if latest and (
        latest.status != "IN_PROGRESS" or request.status == "IN_PROGRESS"
        or request.occurred_at < datetime.fromisoformat(utc_timestamp(latest.occurred_at))
    ):
        raise HTTPException(409, "Execution event does not advance the operation")
    event = ScheduleExecutionEvent(
        dispatch_id=release.id, event_id=request.event_id, operation_id=request.operation_id,
        status=request.status, occurred_at=request.occurred_at.astimezone(timezone.utc),
    )
    session.add(event)
    await session.commit()
    return dispatch_event(event)


app.include_router(provenance_router, dependencies=[Depends(require_api_access)])
app.include_router(published_schedule_router, dependencies=[Depends(require_api_access)])
app.include_router(stage_queue_router, dependencies=[Depends(require_api_access)])
app.include_router(exception_inbox_router, dependencies=[Depends(require_api_access)])
app.include_router(resource_utilization_router, dependencies=[Depends(require_api_access)])


@app.post("/api/import/stage-queue-visits")
async def save_stage_queue_visits(
    payload: QueueVisitImport,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_session),
):
    authenticate_observation("INDOFLOW_QUEUE_VISITS", payload.source, credentials)
    return await import_queue_visits(payload, session)


@app.post("/api/import/resource-utilization")
async def save_utilization(
    payload: UtilizationImport,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_session),
):
    authenticate_observation("INDOFLOW_MACHINE_ACTIVITY", payload.source, credentials)
    return await import_utilization(payload, session)


@app.put("/api/schedules/{schedule_id}/archive")
async def set_schedule_archive_status(
    schedule_id: str, request: ScheduleArchiveRequest, session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict[str, str | None]:
    await factory_import.lock_factory(session, write=True)
    occurred_at = datetime.now(timezone.utc)
    archived_at = occurred_at if request.archived else None
    previous_state = (ScheduleVersion.archived_at.is_(None) if request.archived
                      else ScheduleVersion.archived_at.is_not(None))
    statement = (
        update(ScheduleVersion)
        .where(ScheduleVersion.id == schedule_id, previous_state)
        .values(archived_at=archived_at)
        .returning(ScheduleVersion.id)
    )
    if (await session.execute(statement)).scalar_one_or_none() is not None:
        session.add(ScheduleLifecycleEvent(
            schedule_version_id=schedule_id,
            occurred_at=occurred_at,
            action="archive" if request.archived else "restore",
            source="manual",
            actor_id=actor_id,
        ))
    else:
        row = (await session.execute(select(ScheduleVersion.archived_at).where(
            ScheduleVersion.id == schedule_id,
        ))).one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        archived_at = row.archived_at
    await session.commit()
    return {"id": schedule_id, "archived_at": utc_timestamp(archived_at) if archived_at else None}


@app.get("/api/admin/schedule-lifecycle", dependencies=[Depends(require_admin)])
async def schedule_lifecycle_history(
    schedule_id: Annotated[str | None, Query(min_length=1, max_length=80)] = None,
    after_id: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Read recorded schedule changes in event order."""
    statement = select(ScheduleLifecycleEvent).where(ScheduleLifecycleEvent.id > after_id)
    if schedule_id is not None:
        statement = statement.where(ScheduleLifecycleEvent.schedule_version_id == schedule_id)
    rows = (await session.scalars(statement.order_by(ScheduleLifecycleEvent.id).limit(limit + 1))).all()
    page = rows[:limit]
    return {
        "items": [
            {
                "id": row.id,
                "schedule_version_id": row.schedule_version_id,
                "occurred_at": utc_timestamp(row.occurred_at),
                "action": row.action,
                "source": row.source,
                "actor_id": row.actor_id,
                "retention_cutoff": utc_timestamp(row.retention_cutoff) if row.retention_cutoff else None,
            }
            for row in page
        ],
        "next_after_id": page[-1].id if page else after_id,
        "has_more": len(rows) > limit,
    }


@app.get("/api/admin/schedule-retention", dependencies=[Depends(require_admin)])
async def schedule_retention_report(
    archived_through: Annotated[str, Query(min_length=1, max_length=64)],
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """List archived schedules at or before the supplied cutoff for owner review."""
    cutoff = factory_import.parse_timestamp(archived_through, "archived_through")
    statement = (
        select(ScheduleVersion.id, ScheduleVersion.mode, ScheduleVersion.created_at, ScheduleVersion.archived_at)
        .where(ScheduleVersion.archived_at <= cutoff)
        .order_by(ScheduleVersion.archived_at, ScheduleVersion.id)
        .offset(offset)
        .limit(limit + 1)
    )
    rows = (await session.execute(statement)).all()
    return {
        "archived_through": utc_timestamp(cutoff),
        "offset": offset,
        "limit": limit,
        "has_more": len(rows) > limit,
        "items": [
            {
                "id": row.id,
                "mode": row.mode,
                "created_at": utc_timestamp(row.created_at),
                "archived_at": utc_timestamp(row.archived_at),
            }
            for row in rows[:limit]
        ],
    }


@app.post("/api/admin/schedule-retention")
async def schedule_retention_batch(
    request: ScheduleRetentionRequest, session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict:
    """Preview or archive one batch without removing saved operations."""
    cutoff = factory_import.parse_timestamp(request.created_through, "created_through")
    return await archive_retention_batch(session, cutoff, apply=request.apply, limit=request.limit, actor_id=actor_id)


@app.post("/api/admin/schedule-expiration")
async def schedule_expiration(
    request: ScheduleExpirationRequest, session: AsyncSession = Depends(get_session),
    actor_id: str | None = Depends(require_admin),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to expire schedules")
    cutoff = factory_import.parse_timestamp(request.archived_through, "archived_through")
    return await expire_schedule_batch(session, cutoff, request.preview_token, actor_id)


async def archive_retention_batch(
    session: AsyncSession, cutoff: datetime, *, apply: bool, limit: int, actor_id: str | None,
) -> dict:
    if apply:
        await factory_import.lock_factory(session, write=True)

    active_versions = select(
        ScheduleVersion.id, ScheduleVersion.mode, ScheduleVersion.created_at,
        func.row_number().over(
            partition_by=ScheduleVersion.mode,
            order_by=(ScheduleVersion.created_at.desc(), ScheduleVersion.id.desc()),
        ).label("rank"),
    ).where(ScheduleVersion.archived_at.is_(None)).subquery()
    eligible = (
        select(active_versions.c.id, active_versions.c.mode, active_versions.c.created_at)
        .where(active_versions.c.rank > 1, active_versions.c.created_at <= cutoff)
        .order_by(active_versions.c.created_at, active_versions.c.id)
        .limit(limit + 1)
    )
    candidates = (await session.execute(eligible)).all()
    batch = candidates[:limit]
    archived_at = None
    if apply and batch:
        archived_at = datetime.now(timezone.utc)
        changed_ids = set((await session.scalars(
            update(ScheduleVersion)
            .where(ScheduleVersion.id.in_([row.id for row in batch]), ScheduleVersion.archived_at.is_(None))
            .values(archived_at=archived_at)
            .returning(ScheduleVersion.id)
        )).all())
        batch = [row for row in batch if row.id in changed_ids]
        session.add_all([
            ScheduleLifecycleEvent(
                schedule_version_id=row.id,
                occurred_at=archived_at,
                action="archive",
                source="retention",
                actor_id=actor_id,
                retention_cutoff=cutoff,
            )
            for row in batch
        ])
        await session.commit()

    return {
        "created_through": utc_timestamp(cutoff),
        "applied": apply,
        "limit": limit,
        "has_more": len(candidates) > limit,
        "items": [
            {
                "id": row.id,
                "mode": row.mode,
                "created_at": utc_timestamp(row.created_at),
                "archived_at": utc_timestamp(archived_at) if archived_at else None,
            }
            for row in batch
        ],
    }


def configured_retention_policy() -> tuple[int, int] | None:
    days = os.getenv("INDOFLOW_RETENTION_DAYS", "")
    interval = os.getenv("INDOFLOW_RETENTION_INTERVAL_HOURS", "")
    if not days and not interval:
        return None
    if (not days.isascii() or not days.isdecimal() or len(days) > 5
            or not interval.isascii() or not interval.isdecimal() or len(interval) > 4
            or not 1 <= int(days) <= 36_500 or not 1 <= int(interval) <= 8_760):
        raise RuntimeError(
            "Set both INDOFLOW_RETENTION_DAYS (1–36500) and "
            "INDOFLOW_RETENTION_INTERVAL_HOURS (1–8760) to enable automatic schedule retention"
        )
    return int(days), int(interval)


async def run_schedule_retention(days: int, interval_hours: int) -> None:
    while True:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        count = 0
        has_more = False
        try:
            for _ in range(RETENTION_BATCHES_PER_PASS):
                async with SessionLocal() as session:
                    batch = await archive_retention_batch(
                        session, cutoff, apply=True, limit=RETENTION_BATCH_SIZE, actor_id="system:retention",
                    )
                count += len(batch["items"])
                has_more = batch["has_more"]
                if not has_more:
                    break
        except Exception:
            retention_logger.exception("Schedule retention pass failed after archiving %d schedules", count)
        else:
            if count:
                retention_logger.info("Schedule retention archived %d schedules through %s", count, cutoff.isoformat())
            if has_more:
                retention_logger.info("Schedule retention backlog will continue on the next pass")
        await asyncio.sleep(interval_hours * 3600)


async def run_schedule_expiration(days: int, interval_hours: int) -> None:
    while True:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        count = 0
        try:
            for _ in range(RETENTION_BATCHES_PER_PASS):
                async with SessionLocal() as session:
                    batch = await expire_scheduled_batch(session, cutoff, days)
                count += len(batch["items"])
                if not batch["has_more"]:
                    break
            else:
                retention_logger.info("Schedule expiration backlog will continue on the next pass")
        except Exception:
            retention_logger.exception("Schedule expiration pass failed after deleting %d schedules", count)
        else:
            if count:
                retention_logger.info("Schedule expiration deleted %d schedules through %s", count, cutoff.isoformat())
        await asyncio.sleep(interval_hours * 3600)


@app.get("/health")
async def health(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Database is not ready") from exc
    return {"status": "ready", "service": "IndoFlow"}


@app.get("/health/live")
async def liveness() -> dict[str, str]:
    return {"status": "alive", "service": "IndoFlow"}


@app.post("/api/seed", response_model=SeedResponse, dependencies=[Depends(require_admin)])
async def seed(only_safe: bool = False, profile: Literal["standard", "compact"] = "standard") -> SeedResponse:
    """Reset and repopulate a deterministic synthetic demo dataset."""
    if os.getenv("APP_ENV", "development").lower() == "production":
        raise HTTPException(status_code=404, detail="Seed endpoint disabled in production")
    counts = await seed_database(only_safe=only_safe, profile=profile)
    if counts is None:
        raise HTTPException(status_code=409, detail="Demo seeding is unsafe for the current factory dataset")
    return SeedResponse(message="Factory data reset and seeded", **counts)


async def _read_import_body(request: Request, label: str) -> bytes:
    message = f"{label} exceeds the 5 MiB import limit"
    try:
        if int(request.headers.get("content-length", "0")) > MAX_ERP_CSV_BYTES:
            raise HTTPException(status_code=413, detail=message)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid Content-Length header") from None
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_ERP_CSV_BYTES:
            raise HTTPException(status_code=413, detail=message)
        body.extend(chunk)
    return bytes(body)


@app.post("/api/import/published-schedules", status_code=201, dependencies=[Depends(require_admin)])
async def import_published_schedule(request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    body = await _read_import_body(request, "Published schedule")
    try:
        payload = PublishedScheduleInput.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False, include_context=False, include_url=False)) from None
    return await save_published_schedule(session, payload)


@app.post("/api/import/erp-csv")
async def import_erp_csv(
    request: Request, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    """Commit valid ERP rows and report the reasons for rejected rows."""
    body = await _read_import_body(request, "CSV")
    return await _reconcile_erp_csv(
        body, request.headers.get("x-source-timestamp"), session, preview=False, actor_id=actor_id,
    )


@app.post("/api/import/erp-csv/preview", dependencies=[Depends(require_admin)])
async def preview_erp_csv(request: Request, session: AsyncSession = Depends(get_session)) -> dict:
    """Check an ERP CSV against the current factory revision without importing it."""
    body = await _read_import_body(request, "CSV")
    return await _reconcile_erp_csv(body, request.headers.get("x-source-timestamp"), session, preview=True)


@app.post("/api/import/erp-feed")
async def import_erp_feed(
    actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    body, timestamp = await fetch_erp_csv()
    return await _reconcile_erp_csv(body, timestamp, session, preview=False, actor_id=actor_id)


@app.post("/api/import/erp-feed/preview", dependencies=[Depends(require_admin)])
async def preview_erp_feed(session: AsyncSession = Depends(get_session)) -> dict:
    body, timestamp = await fetch_erp_csv()
    return await _reconcile_erp_csv(body, timestamp, session, preview=True)


async def sync_erp_once() -> dict | None:
    async with SessionLocal() as session:
        if session.get_bind().dialect.name == "postgresql":
            locked = await session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": ERP_SYNC_LOCK})
            if not locked:
                return None
        body, timestamp = await fetch_erp_csv()
        try:
            return await _reconcile_erp_csv(body, timestamp, session, preview=False, actor_id="system:erp-sync")
        except HTTPException as exc:
            if exc.status_code != 409 or exc.detail != factory_import.STALE_IMPORT_MESSAGE:
                raise
            return None


async def run_erp_sync(interval_minutes: int) -> None:
    while True:
        try:
            result = await sync_erp_once()
            if result is not None:
                erp_sync_logger.info("Scheduled ERP import completed with %d rejected rows", result["rejected"])
        except HTTPException as exc:
            erp_sync_logger.warning("Scheduled ERP import failed with status %d", exc.status_code)
        except Exception as exc:
            erp_sync_logger.error("Scheduled ERP import failed (%s)", type(exc).__name__)
        await asyncio.sleep(interval_minutes * 60)


async def _reconcile_erp_csv(
    body: bytes, timestamp: str | None, session: AsyncSession, *, preview: bool, actor_id: str | None = None,
) -> dict:
    try:
        text_body = body.decode("utf-8-sig")
        if "\x00" in text_body:
            raise HTTPException(status_code=400, detail="CSV must not contain NUL characters")
        reader = csv.DictReader(io.StringIO(text_body, newline=""), strict=True)
        headers = reader.fieldnames
    except (UnicodeDecodeError, csv.Error) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid UTF-8 CSV: {exc}") from exc
    if not headers:
        raise HTTPException(status_code=422, detail="CSV must include a header row")
    normalized_headers = [name.strip().casefold() for name in headers]
    if "" in normalized_headers or len(set(normalized_headers)) != len(normalized_headers):
        raise HTTPException(status_code=422, detail="CSV headers must be non-empty and unique")
    required_headers = {"wo_number", "sku_code", "plant", "segment", "alloy_family", "quantity", "due_date_hours", "current_stage"}
    missing_headers = sorted(required_headers - set(normalized_headers))
    if missing_headers:
        raise HTTPException(status_code=422, detail=f"CSV is missing required columns: {', '.join(missing_headers)}")
    try:
        rows = list(islice(reader, MAX_ERP_CSV_ROWS + 1))
    except csv.Error as exc:
        raise HTTPException(status_code=400, detail=f"Invalid CSV: {exc}") from exc
    if len(rows) > MAX_ERP_CSV_ROWS:
        raise HTTPException(status_code=413, detail="CSV exceeds the 10000 row import limit")

    def canonical(value: str | None, values: tuple[str, ...]) -> str | None:
        key = (value or "").strip().casefold().replace("_", "-")
        return next((item for item in values if item.casefold() == key), None)

    from factory_import import begin_batch, finish_batch, parse_timestamp, require_fresh_import_timestamp

    approved_releases = configured_release_codes()
    quality_releases = []
    batch = None
    if preview:
        source_timestamp = await require_fresh_import_timestamp(session, "erp", timestamp)
    else:
        batch = await begin_batch(session, "erp", timestamp, actor_id=actor_id)
        source_timestamp = batch.source_timestamp
    existing_parts = {
        part.sku_code.casefold(): part
        for part in (await session.scalars(select(Part))).all()
    }
    order_header = headers[normalized_headers.index("wo_number")]
    reserved_order_ids = {str(row.get(order_header) or "").strip().casefold() for row in rows}
    # A file can change only the orders it names and can depend on the lots split from them. Read the few
    # columns that identify every order, then load just those in full. Matching stays Python's casefold.
    order_keys = {row.wo_number.casefold(): row for row in await session.execute(select(
        WorkOrder.id, WorkOrder.wo_number, WorkOrder.source_order_number, WorkOrder.lot_split_superseded_at,
    ))}
    replaced_sources: set[str] = set()
    needed_ids = []
    for number, key in order_keys.items():
        source = (key.source_order_number or "").casefold()
        if key.lot_split_superseded_at is not None:
            replaced_sources.add(source or number)
        if number in reserved_order_ids or (source and source in reserved_order_ids):
            needed_ids.append(key.id)
    existing_orders: dict[str, WorkOrder] = {}
    for start in range(0, len(needed_ids), 5000):  # A database limits how many values one query may name.
        for order in await session.scalars(select(WorkOrder).where(WorkOrder.id.in_(needed_ids[start:start + 5000]))):
            existing_orders[order.wo_number.casefold()] = order
    local_releases = dict((await session.execute(
        select(QualityRelease.order_id, func.max(func.coalesce(
            QualityRelease.receipt_recorded_at, QualityRelease.released_at,
        )))
        .join(factory_import.ImportBatch, QualityRelease.import_batch_id == factory_import.ImportBatch.id)
        .where(factory_import.ImportBatch.source == "quality")
        .group_by(QualityRelease.order_id)
    )).all())
    awaiting_quality_transfers = set(await session.scalars(
        select(QualityRelease.order_id).where(QualityRelease.resulting_status == "AWAITING_TRANSFER")
    ))
    existing_lots: dict[str, list[WorkOrder]] = {}
    for order in existing_orders.values():
        if order.lot_split_superseded_at is None and order.source_order_number:
            existing_lots.setdefault(order.source_order_number.casefold(), []).append(order)
    generated_lot_ids: set[str] = set()
    seen_orders: set[str] = set()
    revised_parts = set(await session.scalars(select(FactoryMasterChange.subject_id).where(
        FactoryMasterChange.kind == "sku_process",
    )))
    resources = (await session.scalars(select(Resource))).all()
    known_plants = sorted({resource.plant for resource in resources})
    known_alloys = {alloy for resource in resources for alloy in resource.alloy_compatibility} | set(ALLOYS)
    furnace_recipes: dict[tuple[str, str], set[str]] = {}
    debinding_recipes: dict[tuple[str, str], set[str]] = {}
    site_stage_qualifications = set()
    for resource in resources:
        if is_site_stage(resource.stage):
            site_stage_qualifications.update((resource.stage, resource.plant, alloy) for alloy in resource.alloy_compatibility)
        if resource.stage == "Sintering":
            for alloy in resource.alloy_compatibility:
                furnace_recipes.setdefault((resource.plant, alloy), set()).update(resource.recipe_compatibility)
        if resource.stage == "Debinding" and resource.status == "ACTIVE" and continuous_feed(resource) is not None:
            recipes = [recipe for recipe in resource.recipe_compatibility if continuous_recipe_allowed(resource, recipe)]
            for alloy in resource.alloy_compatibility:
                debinding_recipes.setdefault((resource.plant, alloy), set()).update(recipes)
    imported = created = updated = unchanged = 0
    rejected = []
    for row_number, raw in enumerate(rows, start=2):
        if row_number % IMPORT_TURN_ROWS == 0:
            # Saving in parts matters as much: 10,000 changed orders saved at once also block. The commit
            # stays at the end, so nobody sees half an import and a failure saves nothing.
            if batch is not None:
                await session.flush()
            await asyncio.sleep(0)
        row = {
            key.strip().casefold(): str(value or "").strip()
            for key, value in raw.items() if key is not None
        }
        errors: list[str] = []
        if None in raw:
            errors.append("row has more values than the CSV header")
        if any(value is None for value in raw.values()):
            errors.append("row has fewer values than the CSV header")
        wo_number = row.get("wo_number", "")
        order_key = wo_number.casefold()
        sku_code = row.get("sku_code", "").upper()
        if not wo_number:
            errors.append("wo_number is required")
        elif wo_number.casefold() in seen_orders:
            errors.append(f"duplicate work-order ID '{wo_number}'")
        if wo_number:
            seen_orders.add(wo_number.casefold())
        for field, value, limit in (
            ("wo_number", wo_number, 40),
            ("sku_code", sku_code, 40),
            ("part_name", row.get("part_name", ""), 160),
            ("tool_id", row.get("tool_id", ""), 80),
        ):
            if len(value) > limit:
                errors.append(f"{field} must have at most {limit} characters")
        quantity_text = row.get("quantity", "")
        try:
            quantity = int(quantity_text)
            if quantity <= 0:
                errors.append("quantity must be greater than zero")
            elif quantity > 2_147_483_647:
                errors.append("quantity must be at most 2147483647")
        except (TypeError, ValueError):
            quantity = 0
            errors.append("quantity must be a positive integer")
        existing_part = existing_parts.get(sku_code.casefold())
        alloy_input = row.get("alloy_family", "")
        alloy = canonical(alloy_input, ALLOYS) or factory_code(alloy_input, 48)
        if alloy not in known_alloys and (not existing_part or alloy != existing_part.alloy_family):
            errors.append(f"unknown or missing alloy_family '{row.get('alloy_family', '')}'")
        recipe_input = row.get("sintering_recipe_id", "").strip()
        recipe = factory_code(recipe_input, 64, RECIPES.values())
        if recipe_input and recipe is None:
            errors.append(f"invalid sintering_recipe_id '{recipe_input}'")
        debinding_input = row.get("debinding_recipe_id", "")
        debinding_recipe = factory_code(debinding_input, 64) if debinding_input else None
        if debinding_input and debinding_recipe is None:
            errors.append(f"invalid debinding_recipe_id '{debinding_input}'")
        stage = stage_name(row.get("current_stage"))
        if not stage:
            errors.append(f"current_stage must be one of: {', '.join(STAGES)}, or Site: CODE")
        route_input = row.get("process_route", "")
        process_route = None
        if route_input:
            process_route = [stage_name(value) or "" for value in route_input.split(">")]
            try:
                validate_route(tuple(process_route))
            except ValueError as exc:
                errors.append(str(exc))
            else:
                if stage and stage not in process_route:
                    errors.append(f"current_stage '{stage}' must be present in process_route")
        segment = canonical(row.get("segment"), SEGMENTS)
        if not segment:
            errors.append(f"unknown or missing segment '{row.get('segment', '')}'; choose one of: {', '.join(SEGMENTS)}")
        try:
            due = float(row.get("due_date_hours", ""))
            if not math.isfinite(due):
                raise ValueError
        except (TypeError, ValueError):
            due = 0.0
            errors.append("due_date_hours must be a finite number")
        try:
            priority = int(row.get("priority") or "3")
            if not 1 <= priority <= 5:
                raise ValueError
        except ValueError:
            priority = 3
            errors.append("priority must be an integer from 1 to 5")
        try:
            wip_age = float(row.get("wip_age_hours") or "0")
            if not math.isfinite(wip_age) or wip_age < 0:
                raise ValueError
        except ValueError:
            wip_age = 0.0
            errors.append("wip_age_hours must be a non-negative finite number")
        machining_value = row.get("requires_machining", "true").casefold()
        if machining_value not in {"1", "0", "true", "false", "yes", "no", "y", "n"}:
            errors.append("requires_machining must be true or false")
        requires_machining = machining_value in {"1", "true", "yes", "y"}
        if not sku_code:
            errors.append("sku_code is required")
        plant_input = row.get("plant", "")
        plant = next((name for name in known_plants if name.casefold() == plant_input.casefold()), None)
        if not plant:
            errors.append(f"unknown or missing plant '{plant_input}'; choose one of: {', '.join(known_plants)}")
        if existing_part and not recipe_input:
            recipe = existing_part.sintering_recipe_id
        if existing_part and not debinding_input:
            debinding_recipe = existing_part.debinding_recipe_id
        if existing_part and alloy and existing_part.alloy_family != alloy:
            errors.append(
                f"SKU {sku_code} is registered as {existing_part.alloy_family}, not {alloy}"
            )
        full_route = process_route or default_route(requires_machining)
        if existing_part is None and not recipe_input:
            recipe = RECIPES.get(alloy) or ("NONE" if "Sintering" not in full_route else None)
        cycle_times: dict[str, float] = {}
        for cycle_stage, column in CYCLE_TIME_COLUMNS.items():
            cycle_text = row.get(column, "")
            if not cycle_text:
                if existing_part is None and cycle_stage in full_route:
                    errors.append(f"{column} is required for new SKU {sku_code} because its route includes {cycle_stage}")
                continue
            try:
                cycle_value = float(cycle_text)
                if not math.isfinite(cycle_value) or cycle_value <= 0:
                    raise ValueError
                cycle_times[cycle_stage] = cycle_value
            except (TypeError, ValueError):
                errors.append(f"{column} must be a positive finite number of minutes")
        if row.get("site_cycle_times_mins"):
            try:
                site_times = json.loads(row["site_cycle_times_mins"], object_pairs_hook=list)
                if not row["site_cycle_times_mins"].startswith("{"):
                    raise ValueError("Expected a JSON object")
                for key, minutes in site_times:
                    site_stage = stage_name(key)
                    if (
                        not site_stage or not is_site_stage(site_stage) or site_stage in cycle_times
                        or type(minutes) not in (int, float) or not math.isfinite(minutes) or minutes <= 0
                    ):
                        raise ValueError("Expected a unique site stage and positive minutes")
                    cycle_times[site_stage] = minutes
            except (ValueError, OverflowError):
                errors.append("site_cycle_times_mins must map unique Site: CODE stages to positive finite minutes per part")
        if existing_part:
            if segment and existing_part.segment != segment:
                errors.append(f"SKU {sku_code} is registered in segment {existing_part.segment}, not {segment}")
            if recipe and existing_part.sintering_recipe_id != recipe:
                errors.append(f"SKU {sku_code} is registered with recipe {existing_part.sintering_recipe_id}, not {recipe}")
            if debinding_input and existing_part.debinding_recipe_id != debinding_recipe:
                errors.append(f"SKU {sku_code} has a different registered debinding_recipe_id")
            registered_route = tuple(existing_part.process_route or default_route(existing_part.requires_machining))
            if route_input and registered_route != tuple(process_route or ()):
                errors.append(f"SKU {sku_code} has a different registered process_route")
            if "requires_machining" in row and existing_part.requires_machining != requires_machining:
                errors.append(f"SKU {sku_code} has a different registered machining requirement")
            if row.get("tool_id") and existing_part.tool_id != row["tool_id"]:
                errors.append(f"SKU {sku_code} is registered with a different physical tool_id")
            for cycle_stage, cycle_value in cycle_times.items():
                registered = (existing_part.cycle_times_mins or {}).get(cycle_stage)
                if registered is None or abs(float(registered) - cycle_value) > 1e-6:
                    errors.append(f"SKU {sku_code} has a different registered {cycle_stage} cycle time")
        existing_order = existing_orders.get(wo_number.casefold())
        queue_entered_at = None
        if "queue_entered_at" in row:
            try:
                queue_entered_at = parse_timestamp(row["queue_entered_at"], "queue_entered_at")
            except HTTPException as exc:
                errors.append(exc.detail)
            if queue_entered_at and source_timestamp and queue_entered_at > source_timestamp:
                errors.append("queue_entered_at must be at or before X-Source-Timestamp")
        if existing_order and existing_order.current_stage == stage and existing_order.plant == plant:
            recorded_entry = existing_order.queue_entered_at
            if "queue_entered_at" not in row:
                queue_entered_at = recorded_entry
            elif recorded_entry and queue_entered_at:
                # SQLite returns naive datetimes even for timezone-aware columns.
                if recorded_entry.tzinfo is None:
                    recorded_entry = recorded_entry.replace(tzinfo=timezone.utc)
                if recorded_entry == queue_entered_at:
                    queue_entered_at = existing_order.queue_entered_at
        if existing_order and existing_part and existing_order.part_id != existing_part.id:
            errors.append("existing work order belongs to a different SKU")
        selected_route = registered_route if existing_part else full_route
        for site_stage in {name for name in cycle_times if is_site_stage(name)} - set(selected_route):
            errors.append(f"{site_stage} in site_cycle_times_mins is outside the SKU route")
        if existing_part is None:
            for site_stage in (name for name in selected_route if is_site_stage(name) and name not in cycle_times):
                errors.append(f"site_cycle_times_mins is required for {site_stage} on new SKU {sku_code}")
        if stage and stage not in selected_route:
            errors.append("current_stage must be present in the registered route")
        transfers = None
        locations = {}
        if plant and stage in selected_route:
            remaining_route = selected_route[selected_route.index(stage):]
            # The lot has finished the stage before and has not left yet: the row repeats what is recorded.
            waiting = bool(existing_order and (existing_order.stage_transfers or {}).get(stage)
                           and (existing_order.current_stage, existing_order.plant) == (stage, plant))
            try:
                if (not waiting and existing_order and existing_order.stage_transfers
                        and existing_order.current_stage in selected_route):
                    previous_route = selected_route[selected_route.index(existing_order.current_stage):]
                    expected_plant = stage_plants(
                        existing_order.plant, previous_route, existing_order.stage_transfers
                    ).get(stage)
                    if expected_plant and expected_plant != plant:
                        raise ValueError(f"Work order must be reported at {expected_plant} for {stage}")
                transfers = erp_transfers(row.get("stage_transfers"), remaining_route, plant, known_plants,
                                          existing_order, waiting=waiting)
                locations = stage_plants(plant, remaining_route, transfers)
            except ValueError as exc:
                errors.append(str(exc))
        for operation, operation_plant in locations.items():
            if is_site_stage(operation) and (operation, operation_plant, alloy) not in site_stage_qualifications:
                errors.append(f"{operation} must have a resource qualified for the alloy at {operation_plant}")
        if existing_part is None and "Sintering" in full_route:
            sintering_plant = locations.get("Sintering")
            qualified_recipes = furnace_recipes.get((sintering_plant, alloy), ()) if sintering_plant else {
                item for (_, qualified_alloy), recipes in furnace_recipes.items()
                if qualified_alloy == alloy for item in recipes
            }
            if not recipe or (recipe != RECIPES.get(alloy) and recipe not in qualified_recipes):
                errors.append("sintering_recipe_id must be qualified for the alloy at the selected plant")
        if existing_part is None and debinding_recipe:
            debinding_plant = locations.get("Debinding")
            qualified_recipes = debinding_recipes.get((debinding_plant, alloy), ()) if debinding_plant else {
                item for (_, qualified_alloy), recipes in debinding_recipes.items()
                if qualified_alloy == alloy for item in recipes
            }
            if "Debinding" not in full_route or debinding_recipe not in qualified_recipes:
                errors.append("debinding_recipe_id requires Debinding in the route and a qualified continuous lane")
        status = (row.get("status") or (existing_order.status if existing_order else "QUEUED")).upper()
        if status == "CANCELED":
            status = "CANCELLED"
        if (existing_order and existing_order.part_id in revised_parts
                and existing_order.status in TERMINAL_ORDER_STATUSES and status not in TERMINAL_ORDER_STATUSES):
            errors.append("Use a new ERP work order for a SKU with a revised process")
        release = None
        local_release = local_releases.get(existing_order.id) if existing_order else None
        if existing_order and existing_order.id in awaiting_quality_transfers:
            errors.append("Record arrival for the approved quality transfer before importing changes to this order")
        if local_release and (source_timestamp is None or source_timestamp <= local_release.replace(tzinfo=timezone.utc)):
            errors.append("X-Source-Timestamp must be newer than the in-app quality release")
        if (local_release and stage in selected_route and existing_order.current_stage in selected_route
                and selected_route.index(stage) < selected_route.index(existing_order.current_stage)):
            errors.append("The imported stage predates the in-app quality release")
        if local_release and existing_order.status == "COMPLETED" and status not in TERMINAL_ORDER_STATUSES:
            errors.append("An order completed by in-app quality release cannot be reopened by import")
        if status not in ORDER_STATUSES:
            errors.append(f"status must be one of: {', '.join(sorted(ORDER_STATUSES))}")
        else:
            try:
                release = release_evidence(row, existing_order, status, source_timestamp, approved_releases)
            except ValueError as exc:
                errors.append(str(exc))
        hold_since = None
        if status == "QUALITY_HOLD" or (status == "CANCELLED" and pending_hold(existing_order)):
            hold_since = existing_order.quality_hold_since if pending_hold(existing_order) else None
            if hold_since is None:
                hold_since = source_timestamp or (batch.received_at if batch else None)
        split_requested = row.get("split_oversize", "").casefold()
        if split_requested not in {"", "true", "false"}:
            errors.append("split_oversize must be true or false")
        recorded_lots = existing_lots.get(order_key, [])
        lot_values = []
        if existing_order and existing_order.lot_split_superseded_at and not recorded_lots:
            errors.append("A replaced lot cannot be changed through ERP import")
        if not errors and recorded_lots:
            unstarted_group = status == "QUEUED" or (
                status == "IN_PROGRESS" and any(lot.status == "IN_PROGRESS" for lot in recorded_lots)
            )
            if (split_requested != "true" and order_key not in replaced_sources) or not unstarted_group:
                errors.append("Use the generated lot numbers to change a split order")
            elif any(lot.part_id != (existing_part.id if existing_part else None) for lot in recorded_lots):
                errors.append("Split order belongs to a different SKU")
            elif quantity != sum(lot.quantity for lot in recorded_lots):
                errors.append("The source quantity of a split order cannot change")
        elif not errors and split_requested == "true":
            if status != "QUEUED" or (existing_order and existing_order.locked_resource_id):
                errors.append("Only new queued work orders can be split")
            else:
                try:
                    part_for_capacity = existing_part or Part(
                        alloy_family=alloy, sintering_recipe_id=recipe, debinding_recipe_id=debinding_recipe,
                    )
                    lot_values = split_lots(wo_number, quantity, part_for_capacity, locations, resources)
                    if lot_values and existing_order:
                        errors.append("An existing work order cannot be split through ERP import")
                    elif len(generated_lot_ids) + len(lot_values) > MAX_ERP_CSV_ROWS:
                        errors.append("Import would exceed the generated lot limit")
                    elif any(
                        number.casefold() in reserved_order_ids
                        or number.casefold() in order_keys
                        or number.casefold() in generated_lot_ids
                        for number, _ in lot_values
                    ):
                        errors.append("A generated lot number is already assigned")
                except ValueError as exc:
                    errors.append(str(exc))
        if existing_order and existing_order.source_order_number and quantity != existing_order.quantity:
            errors.append("The quantity of a generated lot cannot change")
        if errors:
            if batch is not None and len(rejected) < LOGGED_REJECTIONS:
                logger.warning("ERP CSV row %d rejected for %s: %s", row_number, wo_number or "<missing ID>", "; ".join(errors))
            rejected.append({"row": row_number, "work_order_id": wo_number or None, "errors": errors})
            continue

        if recorded_lots:
            unchanged += len(recorded_lots)
            imported += 1
            continue

        part = existing_part
        if part is None:
            part = Part(
                id=f"erp-part-{uuid.uuid4().hex}",
                sku_code=sku_code,
                name=row.get("part_name") or sku_code,
                segment=segment,
                alloy_family=alloy,
                sintering_recipe_id=recipe,
                debinding_recipe_id=debinding_recipe,
                cycle_times_mins=cycle_times,
                requires_machining=requires_machining,
                process_route=process_route,
                tool_id=row.get("tool_id") or None,
            )
            if batch is not None:
                session.add(part)
            existing_parts[sku_code.casefold()] = part
        values = dict(part_id=part.id, plant=plant, quantity=quantity,
                      due_date_hours=due, priority=priority, current_stage=stage,
                      status=status, wip_age_hours=wip_age, queue_entered_at=queue_entered_at,
                      stage_transfers=transfers, quality_hold_since=hold_since)
        if lot_values:
            for number, lot_quantity in lot_values:
                generated_lot_ids.add(number.casefold())
                if batch is not None:
                    session.add(WorkOrder(
                        id=f"erp-wo-{uuid.uuid4().hex}", wo_number=number,
                        source_order_number=wo_number, **{**values, "quantity": lot_quantity},
                    ))
            created += len(lot_values)
        elif existing_order:
            if any(getattr(existing_order, key) != value for key, value in values.items()):
                if batch is not None:
                    for key, value in values.items():
                        if getattr(existing_order, key) != value:
                            setattr(existing_order, key, value)
                        else:
                            # Every changed order writes the same columns, so the database gets one batch.
                            flag_modified(existing_order, key)
                    if release is not None:
                        code, released_at = release
                        quality_releases.append(QualityRelease(
                            order_id=existing_order.id, import_batch_id=batch.id, code=code,
                            released_at=released_at, resulting_status=status,
                        ))
                updated += 1
            else:
                unchanged += 1
        else:
            if batch is not None:
                session.add(WorkOrder(id=f"erp-wo-{uuid.uuid4().hex}", wo_number=wo_number, **values))
            created += 1
        imported += 1

    result = {"created": created, "updated": updated, "unchanged": unchanged,
              "rejected": len(rejected), "rejected_rows": rejected}
    if batch is None:
        return {**result, "preview": True, "accepted": imported}
    if len(rejected) > LOGGED_REJECTIONS:
        logger.warning("ERP CSV import %s rejected %d rows in total; see its import history", batch.id, len(rejected))
    finish_batch(session, batch, created, updated, unchanged, rejected)
    if quality_releases:
        await session.flush()
        session.add_all(quality_releases)
    await session.commit()
    return {**result, "imported": imported, "batch_id": batch.id}


def require_named_quality_actor(actor_id: str | None) -> str:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required for quality actions")
    if not configured_release_codes():
        raise HTTPException(409, "The factory must configure approved quality release codes")
    return actor_id


def inspection_hold(order: WorkOrder | None) -> datetime:
    if order is None:
        raise HTTPException(404, "Work order was not found")
    if order.current_stage != INSPECTION_STAGE or order.status != "QUALITY_HOLD" or not order.quality_hold_since:
        raise HTTPException(409, "The work order must have a timestamped hold at Quality Inspection")
    return order.quality_hold_since.replace(tzinfo=timezone.utc)


def inspection_view(inspection: QualityInspection) -> dict:
    return {
        "inspection_id": inspection.id,
        "inspected_at": utc_timestamp(inspection.inspected_at),
        "actor_id": inspection.actor_id,
        "reference": inspection.reference,
        "passed": inspection.passed,
        "release_batch_id": inspection.release_batch_id,
    }


async def awaiting_quality_transfer(session: AsyncSession, order_id: str) -> QualityRelease | None:
    return await session.scalar(select(QualityRelease).where(
        QualityRelease.order_id == order_id, QualityRelease.resulting_status == "AWAITING_TRANSFER",
    ))


def quality_release_view(inspection: QualityInspection, release: QualityRelease) -> dict:
    return {
        **inspection_view(inspection), "resulting_status": release.resulting_status,
        "release_code": release.code, "released_at": utc_timestamp(release.released_at),
        "transfer": release.transfer,
    }


def next_inspection_stage(part: Part) -> str | None:
    route = part.process_route or default_route(part.requires_machining)
    if INSPECTION_STAGE not in route:
        raise HTTPException(409, "Quality Inspection must be present on the registered route")
    remaining = route[route.index(INSPECTION_STAGE) + 1:]
    return remaining[0] if remaining else None


def advance_inspected_order(order: WorkOrder, next_stage: str | None, entered_at: datetime) -> None:
    order.status = "QUEUED" if next_stage else "COMPLETED"
    order.current_stage = next_stage or INSPECTION_STAGE
    order.queue_entered_at = entered_at if next_stage else None
    order.quality_hold_since = None
    order.locked_resource_id = None
    order.locked_until_hour = 0


@app.get("/api/admin/quality/inspections")
async def list_inspections(
    wo_number: Annotated[str, Query(min_length=1, max_length=40)],
    actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    require_named_quality_actor(actor_id)
    order = await session.scalar(select(WorkOrder).where(func.lower(WorkOrder.wo_number) == wo_number.strip().lower()))
    if order is None:
        raise HTTPException(404, "Work order was not found")
    held_at = order.quality_hold_since if order.status == "QUALITY_HOLD" and order.current_stage == INSPECTION_STAGE else None
    inspections = (await session.execute(select(QualityInspection, QualityRelease).outerjoin(
        QualityRelease, (QualityRelease.order_id == QualityInspection.order_id)
        & (QualityRelease.import_batch_id == QualityInspection.release_batch_id),
    ).where(
        QualityInspection.order_id == order.id,
    ).order_by(QualityInspection.inspected_at.desc(), QualityInspection.id.desc()).limit(20))).all()
    latest = inspections[0][0] if inspections else None
    pending = await awaiting_quality_transfer(session, order.id) if held_at else None
    releasable = (
        not pending and latest and latest.passed and held_at
        and utc_timestamp(latest.hold_started_at) == utc_timestamp(held_at)
    )
    return {
        "wo_number": order.wo_number, "stage": order.current_stage, "status": order.status,
        "can_inspect": held_at is not None and pending is None, "release_codes": sorted(configured_release_codes()),
        "releasable_inspection_id": latest.id if releasable else None,
        "items": [
            quality_release_view(inspection, release) if release else inspection_view(inspection)
            for inspection, release in inspections
        ],
    }


class ConfirmedWorkOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    wo_number: str = Field(min_length=1, max_length=40)
    preview_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


@app.post("/api/admin/master-data-change")
async def update_master_data(
    request: Annotated[SkuChange | ResourceMove, Field(discriminator="kind")],
    actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to change master data")
    await factory_import.lock_factory(session, write=request.preview_token is not None)
    return await change_master_data(session, request, actor_id)


class LotSplitRequest(ConfirmedWorkOrderRequest):
    in_process_quantity: int | None = Field(default=None, ge=1, le=2_147_483_647)


class ExecutionWipRequest(StrictModel):
    dispatch_id: int = Field(ge=1, le=2_147_483_647)
    preview_token: str | None = Field(default=None, min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


@app.post("/api/admin/execution-wip")
async def update_wip_from_execution(
    request: ExecutionWipRequest, actor_id: str | None = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to update work in progress")
    await factory_import.lock_factory(session, write=request.preview_token is not None)
    if request.preview_token:
        return await apply_execution_wip(
            session, request.dispatch_id, request.preview_token, actor_id, configured_planning_grid(),
        )
    return {**await preview_execution_wip(session, request.dispatch_id, configured_planning_grid()), "applied": False}


@app.post("/api/admin/work-order-lot-split")
async def split_work_order(
    request: LotSplitRequest, actor_id: str | None = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to split work orders")
    await factory_import.lock_factory(session, write=request.preview_token is not None)
    if request.preview_token:
        return await apply_split(
            session, request.wo_number, request.preview_token, actor_id, request.in_process_quantity,
        )
    plan, _ = await preview_split(session, request.wo_number, request.in_process_quantity)
    return plan


class WorkOrderTransferRequest(ConfirmedWorkOrderRequest):
    transfers: dict[str, dict] | None = Field(default=None, max_length=20)
    recommend: bool = False

    @model_validator(mode="after")
    def select_one_route_source(self):
        if self.recommend == (self.transfers is not None):
            raise ValueError("Supply transfers or request an approved route recommendation")
        return self


@app.get("/api/admin/work-order-transfers")
async def load_work_order_transfers(
    wo_number: Annotated[str, Query(min_length=1, max_length=40)],
    actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to manage cross-plant routes")
    return await order_transfer_plan(session, wo_number.strip())


@app.post("/api/admin/work-order-transfers")
async def change_work_order_transfers(
    request: WorkOrderTransferRequest, actor_id: str | None = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    if actor_id is None:
        raise HTTPException(403, "A named administrator is required to manage cross-plant routes")
    await factory_import.lock_factory(session, write=request.preview_token is not None)
    return await order_transfer_plan(
        session, request.wo_number, request.transfers, request.preview_token, actor_id, recommend=request.recommend,
    )


@app.post("/api/admin/quality/inspections")
async def record_inspection(
    request: InspectionRequest, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    actor = require_named_quality_actor(actor_id)
    await factory_import.lock_factory(session, write=True)
    order = await session.scalar(select(WorkOrder).where(func.lower(WorkOrder.wo_number) == request.wo_number.strip().lower()))
    held_at = inspection_hold(order)
    now = datetime.now(timezone.utc)
    if now <= held_at:
        raise HTTPException(409, "Inspection must take place after the recorded hold")
    previous = await session.scalar(select(QualityInspection).where(
        QualityInspection.order_id == order.id, QualityInspection.hold_started_at == held_at,
        QualityInspection.reference == request.reference,
    ))
    if previous:
        if previous.passed != request.passed:
            raise HTTPException(409, "Inspection reference already has a different result for this hold")
        return inspection_view(previous)
    if await awaiting_quality_transfer(session, order.id):
        raise HTTPException(409, "The approved quality transfer is awaiting arrival")
    inspection = QualityInspection(
        order_id=order.id, hold_started_at=held_at, inspected_at=now, actor_id=actor,
        reference=request.reference, passed=request.passed,
    )
    session.add(inspection)
    await session.commit()
    return inspection_view(inspection)


@app.post("/api/admin/quality/releases")
async def approve_inspection_release(
    request: InspectionApproval, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    actor = require_named_quality_actor(actor_id)
    code = factory_code(request.code.strip(), 64)
    if code not in configured_release_codes():
        raise HTTPException(422, "Choose a factory-approved quality release code")
    await factory_import.lock_factory(session, write=True)
    inspection = await session.get(QualityInspection, request.inspection_id)
    if inspection is None:
        raise HTTPException(404, "Inspection was not found")
    order = await session.get(WorkOrder, inspection.order_id)
    if inspection.release_batch_id:
        released = await session.get(QualityRelease, (order.id, inspection.release_batch_id))
        if released.code != code:
            raise HTTPException(409, "Inspection already has a different approved release code")
        return quality_release_view(inspection, released)
    held_at = inspection_hold(order)
    if not inspection.passed or inspection.hold_started_at.replace(tzinfo=timezone.utc) != held_at:
        raise HTTPException(409, "A passing inspection from the current hold is required")
    latest = await session.scalar(select(QualityInspection.id).where(
        QualityInspection.order_id == order.id, QualityInspection.hold_started_at == held_at,
    ).order_by(QualityInspection.inspected_at.desc(), QualityInspection.id.desc()).limit(1))
    if latest != inspection.id:
        raise HTTPException(409, "Use the latest inspection recorded for this hold")
    part = await session.get(Part, order.part_id)
    next_stage = next_inspection_stage(part)
    planned_transfer = (order.stage_transfers or {}).get(next_stage) if next_stage else None
    now = datetime.now(timezone.utc)
    batch = factory_import.ImportBatch(
        id=str(uuid.uuid4()), source="quality", actor_id=actor, received_at=now, source_timestamp=now,
    )
    factory_import.finish_batch(session, batch, 0, 1, 0, [])
    await session.flush()
    transfer = None
    if planned_transfer:
        transfer = {
            "origin_plant": order.plant, "destination_plant": planned_transfer["plant"],
            "destination_stage": next_stage, "receipt": None,
        }
    else:
        advance_inspected_order(order, next_stage, now)
    inspection.release_batch_id = batch.id
    release = QualityRelease(
        order_id=order.id, import_batch_id=batch.id, code=code, released_at=now,
        resulting_status="AWAITING_TRANSFER" if transfer else order.status, transfer=transfer,
    )
    session.add(release)
    await session.commit()
    return quality_release_view(inspection, release)


@app.post("/api/admin/quality/transfer-receipts")
async def receive_quality_transfer(
    request: QualityTransferReceipt,
    actor_id: str | None = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    actor = require_named_quality_actor(actor_id)
    await factory_import.lock_factory(session, write=True)
    inspection = await session.get(QualityInspection, request.inspection_id)
    if inspection is None:
        raise HTTPException(404, "Inspection was not found")
    release = await session.get(QualityRelease, (inspection.order_id, inspection.release_batch_id)) if (
        inspection.release_batch_id
    ) else None
    if release is None or not release.transfer:
        raise HTTPException(409, "An approved cross-plant quality transfer is required")
    transfer = release.transfer
    if request.destination_plant != transfer["destination_plant"]:
        raise HTTPException(409, "Receipt must name the approved destination plant")
    arrived_at = factory_import.parse_timestamp(request.arrived_at, "arrived_at")
    receipt = transfer["receipt"]
    if receipt:
        if receipt["reference"] != request.reference or receipt["arrived_at"] != utc_timestamp(arrived_at):
            raise HTTPException(409, "The transfer already has a different receipt")
        return quality_release_view(inspection, release)
    now = datetime.now(timezone.utc)
    if not release.released_at.replace(tzinfo=timezone.utc) <= arrived_at <= now:
        raise HTTPException(409, "Arrival must be between the approval time and the current time")
    order = await session.get(WorkOrder, inspection.order_id)
    held_at = inspection_hold(order)
    part = await session.get(Part, order.part_id)
    next_stage = next_inspection_stage(part)
    remaining_transfers = dict(order.stage_transfers or {})
    destination = remaining_transfers.get(next_stage, {}).get("plant")
    if (held_at != inspection.hold_started_at.replace(tzinfo=timezone.utc)
            or order.plant != transfer["origin_plant"] or next_stage != transfer["destination_stage"]
            or destination != transfer["destination_plant"]):
        raise HTTPException(409, "The work order or its approved route changed after the quality release")
    del remaining_transfers[next_stage]
    order.stage_transfers = remaining_transfers or None
    order.plant = destination
    advance_inspected_order(order, next_stage, arrived_at)
    release.resulting_status = order.status
    release.receipt_recorded_at = now
    release.transfer = {**transfer, "receipt": {
        "reference": request.reference, "arrived_at": utc_timestamp(arrived_at),
        "recorded_at": utc_timestamp(now), "actor_id": actor,
    }}
    await session.commit()
    return quality_release_view(inspection, release)


@app.post("/api/import/resources")
async def import_resources(
    request: Request, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    from factory_import import import_resource_rows
    try:
        payload = json.loads(await _read_import_body(request, "JSON"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    return await import_resource_rows(session, payload, request.headers.get("x-source-timestamp"), actor_id=actor_id)


@app.post("/api/import/calendar")
async def import_calendar(
    request: Request, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    from factory_import import import_calendar_rows
    try:
        payload = json.loads(await _read_import_body(request, "JSON"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON") from exc
    return await import_calendar_rows(session, payload, request.headers.get("x-source-timestamp"), actor_id=actor_id)


@app.post("/api/import/calendar/preview", dependencies=[Depends(require_admin)])
async def preview_shift_calendar(request: Request) -> dict:
    body = await _read_import_body(request, "Shift calendar")
    try:
        calendar = ShiftCalendar.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False, include_context=False, include_url=False)) from None
    try:
        return expand_shift_calendar(calendar)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.post("/api/import/calendar/recurring")
async def import_recurring_calendar(
    request: Request, actor_id: str | None = Depends(require_admin), session: AsyncSession = Depends(get_session),
) -> dict:
    body = await _read_import_body(request, "Shift calendar import")
    try:
        payload = CalendarImport.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False, include_context=False, include_url=False)) from None
    return await factory_import.import_recurring_calendars(
        session, payload, request.headers.get("x-source-timestamp"), actor_id=actor_id,
    )


@app.get("/api/import/freshness", dependencies=[Depends(require_api_access)])
async def import_freshness(
    source: Literal["erp", "calendar", "resources"] | None = None,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await factory_import.freshness(session, source=source, offset=offset, limit=limit)


@app.get("/api/import/batches/{batch_id}/rejections", dependencies=[Depends(require_admin)])
async def import_batch_rejections(
    batch_id: str,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await factory_import.batch_rejections(session, batch_id, offset=offset, limit=limit)


@app.get("/api/factory/metadata", dependencies=[Depends(require_api_access)])
async def factory_metadata(session: AsyncSession = Depends(get_session)) -> dict:
    await factory_import.snapshot_factory(session)
    return await factory_import.dataset_metadata(session)


@app.get("/api/factory/readiness", dependencies=[Depends(require_api_access)])
async def factory_readiness_report(session: AsyncSession = Depends(get_session)) -> dict:
    """Read-only input coverage and consistency review for the current factory snapshot."""
    await factory_import.snapshot_factory(session)
    resources = list((await session.scalars(select(Resource).order_by(Resource.id))).all())
    parts = list((await session.scalars(select(Part).order_by(Part.sku_code))).all())
    orders = list((await session.scalars(select(WorkOrder).order_by(WorkOrder.wo_number))).all())
    metadata = await factory_import.dataset_metadata(session)
    return factory_readiness(resources, parts, orders, metadata["dataset_type"])


@app.get("/api/flow-board", response_model=FlowBoardResponse, dependencies=[Depends(require_api_access)])
async def flow_board(session: AsyncSession = Depends(get_session)) -> FlowBoardResponse:
    await factory_import.snapshot_factory(session)
    open_orders = list((await session.scalars(open_work_orders())).all())
    resources = list((await session.scalars(select(Resource))).all())
    total = len(open_orders)
    avg_age = round(sum(order.wip_age_hours for order in open_orders) / max(1, total), 2)
    configured_stages = {resource.stage for resource in resources} | {order.current_stage for order in open_orders}
    queues = []
    for stage in (*STAGES, *sorted(stage for stage in configured_stages if is_site_stage(stage))):
        if stage == INSPECTION_STAGE and stage not in configured_stages:
            continue
        stage_orders = [order for order in open_orders if order.current_stage == stage]
        queues.append(StageQueue(
            stage=stage,
            queue_depth=len(stage_orders),
            avg_wip_age_hours=round(
                sum(order.wip_age_hours for order in stage_orders) / max(1, len(stage_orders)), 2
            ),
        ))
    alerts = []
    typed_alerts = []
    for resource in resources:
        if resource.status == "DOWN":
            alerts.append(f"{resource.name} at {resource.plant} is down")
            typed_alerts.append(BoardAlert(
                kind="resource_down", title="Resource down", subject_id=resource.id,
                message=f"{resource.name} at {resource.plant} is marked down in the resource catalog.",
            ))
    queue_depths = sorted((queue.queue_depth for queue in queues), reverse=True)
    if queue_depths and queue_depths[0] > 0:
        highest = queue_depths[0]
        for queue in queues:
            if queue.queue_depth == highest and highest >= 20:
                alerts.append(f"{queue.stage} queue has {highest} work orders")
                typed_alerts.append(BoardAlert(
                    kind="stage_queue", title="Largest stage queue", subject_id=queue.stage,
                    message=f"{queue.stage} has {highest} of the {total} open work orders. "
                            "A long queue does not prove a bottleneck.",
                ))
    latest = await session.scalar(
        select(ScheduleVersion).order_by(ScheduleVersion.created_at.desc()).limit(1)
    )
    if latest and latest.bottleneck_resource_id:
        resource = next((item for item in resources if item.id == latest.bottleneck_resource_id), None)
        if resource:
            alerts.append(f"Latest schedule identifies {resource.name} as the active bottleneck")
            typed_alerts.append(BoardAlert(
                kind="modeled_busy_hours", title="Most modeled busy hours", subject_id=resource.id,
                message=f"The latest saved schedule gives {resource.name} the most modeled busy hours. "
                        "This is a model signal, not measured utilization or a proven bottleneck.",
            ))
    active = [order for order in open_orders if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES]
    due_next = sorted(active, key=lambda order: (order.due_date_hours, order.wo_number))
    dataset = await factory_import.dataset_metadata(session)
    decisions = await build_exceptions(session, resources, open_orders, dataset_type=dataset["dataset_type"])
    return FlowBoardResponse(
        dataset=dataset,
        total_wip_orders=total,
        orders_on_hold=total - len(active),
        due_within_72h=sum(order.due_date_hours <= 72 for order in active),
        due_next=[DueOrder(
            wo_number=order.wo_number, stage=order.current_stage, plant=order.plant,
            due_date_hours=order.due_date_hours, priority=order.priority,
        ) for order in due_next[:5]],
        needs_decision=NeedsDecision(
            total=decisions.total, counts_by_kind=decisions.counts_by_kind, items=decisions.items[:3],
        ),
        avg_wip_age_hours=avg_age,
        queues=queues,
        active_bottleneck_alerts=alerts,
        alerts=typed_alerts,
        route_map=await _route_map(session, open_orders, resources, [queue.stage for queue in queues]),
    )


async def _route_map(session, open_orders, resources, stage_order) -> RouteMap:
    """Count open orders per plant and stage, and the transfers on each order's remaining route."""
    parts = {part.id: part for part in (await session.scalars(select(Part))).all()}
    cells: dict[tuple[str, str], int] = defaultdict(int)
    transfers: dict[tuple[str, str, str], int] = defaultdict(int)
    unassigned = 0
    for order in open_orders:
        if not order.plant:
            unassigned += 1
            continue
        cells[(order.plant, order.current_stage)] += 1
        part = parts.get(order.part_id)
        if part is None or not order.stage_transfers:
            continue
        route = list(part.process_route or default_route(part.requires_machining))
        remaining = route[route.index(order.current_stage):] if order.current_stage in route else []
        locations = stage_plants(order.plant, remaining, order.stage_transfers)
        for origin, stage in zip([order.plant, *locations.values()], remaining):
            if origin != locations[stage]:
                transfers[(origin, locations[stage], stage)] += 1
    plants = sorted({resource.plant for resource in resources if resource.plant} | {plant for plant, _ in cells})
    return RouteMap(
        plants=plants,
        stages=stage_order,
        cells=[RouteMapCell(plant=plant, stage=stage, orders=count) for (plant, stage), count in sorted(cells.items())],
        transfers=[RouteMapTransfer(origin=a, destination=b, stage=stage, orders=count)
                   for (a, b, stage), count in sorted(transfers.items())],
        unassigned_orders=unassigned,
    )


@app.get("/api/catalog", dependencies=[Depends(require_api_access)])
async def catalog(session: AsyncSession = Depends(get_session)) -> dict:
    await factory_import.snapshot_factory(session)
    """Return the public IDs and labels needed to configure what-if runs."""
    resources = list((await session.scalars(select(Resource).order_by(Resource.stage, Resource.name))).all())
    parts = {part.id: part for part in (await session.scalars(select(Part))).all()}
    orders = list((await session.scalars(open_work_orders().order_by(WorkOrder.due_date_hours, WorkOrder.wo_number))).all())

    def order_choice(order: WorkOrder) -> dict:
        return {
            "id": order.id,
            "wo_number": order.wo_number,
            "source_order_number": order.source_order_number,
            "stage_transfers": order.stage_transfers,
            "sku_code": parts[order.part_id].sku_code,
            "plant": order.plant,
            "stage": order.current_stage,
            "status": order.status,
            "due_date_hours": order.due_date_hours,
            "priority": order.priority,
        }

    return {
        "planning_step_minutes": configured_planning_grid().step_minutes,
        "parts": [{
            "sku_code": part.sku_code,
            "name": part.name,
            "segment": part.segment,
        } for part in sorted(parts.values(), key=lambda item: item.sku_code)],
        "resources": [{
            "id": resource.id,
            "name": resource.name,
            "plant": resource.plant,
            "stage": resource.stage,
            "status": resource.status,
        } for resource in resources],
        "work_orders": [order_choice(order) for order in orders
                        if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES],
        # Not planning choices: these orders can only be looked up, for example in the order trace.
        "held_work_orders": [order_choice(order) for order in orders if order.status.upper() == "QUALITY_HOLD"],
    }


def _utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _utc_datetime(value).isoformat().replace("+00:00", "Z")


def _event_payload_hash(event: ProductionEventInput, work_order_id: str) -> str:
    payload = {
        "source": event.source,
        "external_event_id": event.external_event_id,
        "work_order_id": work_order_id,
        "stage": event.stage,
        "event_type": event.event_type,
        "event_at": _utc_datetime(event.event_at).isoformat(),
        "resource_id": event.resource_id,
        "lot_id": event.lot_id,
        "batch_id": event.batch_id,
        "quantity": event.quantity,
        "readings": [reading.model_dump(mode="json") for reading in event.readings],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@app.post("/api/import/production-events", dependencies=[Depends(require_admin)])
async def import_production_events(
    request: ProductionEventBatch,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Append normalized ERP/MES events; identical source events are safe to retry."""
    await factory_import.lock_factory(session, write=True)
    # Loading every order would hold the write lock for longer as history grows. SQL lower() and casefold()
    # agree on plain ASCII only (and on "I" only outside Turkish databases, hence replace), so any order
    # number with other characters is loaded and matched below.
    named = {event.wo_number.strip().casefold() for event in request.events}
    orders = list((await session.scalars(select(WorkOrder).where(or_(
        func.lower(func.replace(WorkOrder.wo_number, "I", "i")).in_([number for number in named if number.isprintable()]),
        WorkOrder.wo_number.regexp_match("[^ -~]"),
    )))).all())
    order_by_number = {order.wo_number.casefold(): order for order in orders}
    parts = {part.id: part for part in (await session.scalars(select(Part))).all()}
    resources = {resource.id: resource for resource in (await session.scalars(select(Resource))).all()}
    route_by_order: dict[str, tuple[str, ...]] = {}
    staged: dict[tuple[str, str], ProductionEvent] = {}
    new_rows: list[ProductionEvent] = []
    duplicate_count = 0
    received_at = datetime.now(timezone.utc)

    existing = list((await session.scalars(select(ProductionEvent).where(
        ProductionEvent.source.in_({event.source for event in request.events}),
        ProductionEvent.external_event_id.in_({event.external_event_id for event in request.events}),
    ))).all())
    existing_by_key = {(event.source, event.external_event_id): event for event in existing}

    for index, event in enumerate(request.events, start=1):
        if _utc_datetime(event.event_at) > received_at + timedelta(minutes=5):
            raise HTTPException(status_code=422, detail=f"Event {index}: event_at is more than five minutes in the future; check the source system clock.")
        key = (event.source, event.external_event_id)
        order = order_by_number.get(event.wo_number.strip().casefold())
        if order is None:
            raise HTTPException(status_code=422, detail=f"Event {index}: unknown wo_number '{event.wo_number}'.")
        part = parts.get(order.part_id)
        if part is None:
            raise HTTPException(status_code=409, detail=f"Event {index}: work order '{order.wo_number}' references a missing part master.")
        if order.id not in route_by_order:
            route_by_order[order.id] = tuple(part.process_route or default_route(part.requires_machining))
        if event.stage not in route_by_order[order.id]:
            raise HTTPException(
                status_code=422,
                detail=f"Event {index}: stage '{event.stage}' is not in the registered route for '{order.wo_number}'.",
            )
        if event.resource_id:
            resource = resources.get(event.resource_id)
            if resource is None:
                raise HTTPException(status_code=422, detail=f"Event {index}: unknown resource_id '{event.resource_id}'.")
            if resource.stage != event.stage:
                raise HTTPException(status_code=422, detail=f"Event {index}: resource '{resource.name}' is not a {event.stage} resource.")
            # The order holds its present plant and the moves still ahead, so nothing says where a finished stage ran.
            route = route_by_order[order.id]
            ahead = route[route.index(order.current_stage):] if order.current_stage in route else route
            plant = stage_plants(order.plant, ahead, order.stage_transfers).get(event.stage)
            if plant and resource.plant != plant:
                raise HTTPException(status_code=422, detail=f"Event {index}: resource '{resource.name}' belongs to another plant.")
        if event.quantity is not None and event.quantity > order.quantity:
            raise HTTPException(
                status_code=422,
                detail=f"Event {index}: quantity {event.quantity} exceeds work-order quantity {order.quantity}.",
            )

        fingerprint = _event_payload_hash(event, order.id)
        prior = staged.get(key) or existing_by_key.get(key)
        if prior is not None:
            if prior.payload_hash != fingerprint:
                raise HTTPException(
                    status_code=409,
                    detail=f"Event {index}: source '{event.source}' already used external_event_id '{event.external_event_id}' with different content.",
                )
            duplicate_count += 1
            continue

        row = ProductionEvent(
            id=f"pe-{uuid.uuid4().hex}",
            source=event.source,
            external_event_id=event.external_event_id,
            payload_hash=fingerprint,
            work_order_id=order.id,
            stage=event.stage,
            event_type=event.event_type,
            event_at=_utc_datetime(event.event_at),
            received_at=received_at,
            resource_id=event.resource_id,
            lot_id=event.lot_id,
            batch_id=event.batch_id,
            quantity=event.quantity,
            readings=[reading.model_dump(mode="json") for reading in event.readings],
        )
        staged[key] = row
        new_rows.append(row)

    session.add_all(new_rows)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Production event identity was inserted concurrently; retry the same batch safely.") from exc

    return {
        "accepted_count": len(new_rows),
        "duplicate_count": duplicate_count,
        "event_ids": [row.id for row in new_rows],
        "work_order_state_changed": False,
    }


@app.get("/api/work-orders/{wo_number}/traceability", dependencies=[Depends(require_api_access)])
async def work_order_traceability(
    wo_number: str,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Show the latest saved plan alongside immutable observed production events."""
    order = await session.scalar(select(WorkOrder).where(WorkOrder.wo_number == wo_number))
    if order is None:
        raise HTTPException(status_code=404, detail=f"Unknown work order '{wo_number}'.")
    part = await session.get(Part, order.part_id)
    if part is None:
        raise HTTPException(status_code=409, detail="Work order references a missing part master.")
    route = tuple(part.process_route or default_route(part.requires_machining))
    events = list((await session.scalars(
        select(ProductionEvent)
        .where(ProductionEvent.work_order_id == order.id)
        .order_by(ProductionEvent.event_at, ProductionEvent.id)
    )).all())
    resource_rows = list((await session.scalars(select(Resource))).all())
    resource_by_id = {resource.id: resource for resource in resource_rows}
    latest_schedule = await session.scalar(
        select(ScheduleVersion)
        .where(ScheduleVersion.mode == "INDOFLOW_OPTIMIZED")
        .order_by(ScheduleVersion.created_at.desc())
        .limit(1)
    )

    planned_operations = []
    if latest_schedule is not None:
        operations = list((await session.scalars(
            select(ScheduledOperation)
            .where(
                ScheduledOperation.schedule_version_id == latest_schedule.id,
                ScheduledOperation.work_order_id == order.id,
            )
            .order_by(ScheduledOperation.start_hour, ScheduledOperation.stage)
        )).all())
        origin = _utc_datetime(latest_schedule.planning_origin_at) if latest_schedule.planning_origin_at else None
        for operation in operations:
            stage_events = [event for event in events if event.stage == operation.stage]
            started = [event for event in stage_events if event.event_type == "STARTED"]
            completed = [event for event in stage_events if event.event_type == "COMPLETED"]
            latest_stage_event = max(stage_events, key=lambda event: (_utc_datetime(event.event_at), event.id), default=None)
            planned_start = origin + timedelta(hours=operation.start_hour) if origin else None
            planned_end = origin + timedelta(hours=operation.end_hour) if origin else None
            actual_start = min((_utc_datetime(event.event_at) for event in started), default=None)
            actual_end = max((_utc_datetime(event.event_at) for event in completed), default=None)
            planned_operations.append({
                "stage": operation.stage,
                "resource_id": operation.resource_id,
                "resource_name": resource_by_id[operation.resource_id].name if operation.resource_id in resource_by_id else None,
                "batch_id": operation.batch_id,
                "planned_start_hour": operation.start_hour,
                "planned_end_hour": operation.end_hour,
                "planned_start_at": _iso_utc(planned_start),
                "planned_end_at": _iso_utc(planned_end),
                "actual_start_at": _iso_utc(actual_start),
                "actual_completion_at": _iso_utc(actual_end),
                "start_variance_hours": round((actual_start - planned_start).total_seconds() / 3600, 2) if actual_start and planned_start else None,
                "completion_variance_hours": round((actual_end - planned_end).total_seconds() / 3600, 2) if actual_end and planned_end else None,
                "latest_observed_event": latest_stage_event.event_type if latest_stage_event else None,
                "execution_evidence": "OBSERVED" if stage_events else "NO_EVENTS_REPORTED",
            })

    quality_events = [event for event in events if event.event_type in ("QUALITY_HOLD", "QUALITY_RELEASED")]
    latest_quality_event = quality_events[-1] if quality_events else None
    if latest_quality_event and latest_quality_event.event_type == "QUALITY_HOLD":
        quality_disposition = "QUALITY_HOLD_RECORDED"
    elif latest_quality_event and latest_quality_event.event_type == "QUALITY_RELEASED":
        quality_disposition = "QUALITY_RELEASE_EVENT_RECORDED"
    elif any(event.event_type == "INSPECTION_RECORDED" for event in events):
        quality_disposition = "INSPECTION_EVIDENCE_RECORDED_NO_DISPOSITION"
    else:
        quality_disposition = "NO_QUALITY_EVENT_RECORDED"

    return {
        "work_order": {
            "id": order.id,
            "wo_number": order.wo_number,
            "sku_code": part.sku_code,
            "part_name": part.name,
            "plant": order.plant,
            "quantity": order.quantity,
            "status": order.status,
            "current_stage": order.current_stage,
            "due_date_hours": order.due_date_hours,
            "alloy_family": part.alloy_family,
            "sintering_recipe_id": part.sintering_recipe_id,
            "tool_id": part.tool_id,
            "process_route": list(route),
        },
        "schedule": {
            "schedule_version_id": latest_schedule.id if latest_schedule else None,
            "planning_origin_at": _iso_utc(latest_schedule.planning_origin_at) if latest_schedule else None,
            "operations": planned_operations,
        },
        "events": [{
            "id": event.id,
            "source": event.source,
            "external_event_id": event.external_event_id,
            "event_type": event.event_type,
            "stage": event.stage,
            "event_at": _iso_utc(event.event_at),
            "received_at": _iso_utc(event.received_at),
            "resource_id": event.resource_id,
            "resource_name": resource_by_id[event.resource_id].name if event.resource_id in resource_by_id else None,
            "lot_id": event.lot_id,
            "batch_id": event.batch_id,
            "quantity": event.quantity,
            "readings": event.readings,
        } for event in events],
        "quality_disposition": quality_disposition,
        "automatic_release": False,
    }


async def _load_factory(session: AsyncSession):
    resources = list((await session.scalars(select(Resource).order_by(Resource.id))).all())
    parts = list((await session.scalars(select(Part).order_by(Part.sku_code))).all())
    work_orders = list((await session.scalars(select(WorkOrder).order_by(WorkOrder.wo_number))).all())
    if not resources or not parts or not work_orders:
        raise HTTPException(status_code=409, detail="Factory data is empty. Load the factory master data and work orders first.")
    try:
        validate_factory_data(resources, parts, work_orders)
    except FactoryDataError as exc:
        raise HTTPException(status_code=409, detail=f"Factory data needs correction: {exc}") from exc
    return resources, parts, work_orders


def _order_specs(work_orders: list[WorkOrder]) -> list[OrderSpec]:
    return [OrderSpec(
        id=order.id,
        wo_number=order.wo_number,
        part_id=order.part_id,
        quantity=order.quantity,
        due_date_hours=order.due_date_hours,
        priority=order.priority,
        current_stage=order.current_stage,
        wip_age_hours=order.wip_age_hours,
        status=order.status,
        locked_resource_id=order.locked_resource_id,
        locked_until_hour=order.locked_until_hour,
        plant=order.plant,
        stage_transfers=order.stage_transfers,
    ) for order in work_orders]


def _timeline(
    result, orders: list[WorkOrder], parts: list[Part], resources: list[Resource],
    operation_ids: list[str] | None = None,
) -> list[dict]:
    """Rows for the page; `operation_ids` are the saved IDs of `result.operations`, in the same order."""
    order_map = {order.id: order for order in orders}
    part_map = {part.id: part for part in parts}
    resource_map = {resource.id: resource for resource in resources}
    stage_counts = Counter((op.work_order_id, op.stage) for op in result.operations)
    identities = Counter((op.work_order_id, op.stage, op.operation_key) for op in result.operations)

    def operation_key(operation: OperationResult) -> str | None:
        order_stage = (operation.work_order_id, operation.stage)
        identity = (*order_stage, operation.operation_key)
        if identities[identity] != 1 or (operation.operation_key is None and stage_counts[order_stage] != 1):
            return None
        # Only matches rows between timelines, so 64 bits are plenty.
        return sha256(json.dumps(identity, ensure_ascii=True).encode("ascii")).hexdigest()[:16]

    rows = zip(result.operations, operation_ids or [None] * len(result.operations), strict=True)
    return [{
        # Saved plans only: pinning a row of one needs no second request.
        **({"operation_id": operation_id} if operation_id else {}),
        "operation_key": operation_key(operation),
        "work_order_id": operation.work_order_id,
        "wo_number": order_map[operation.work_order_id].wo_number,
        "sku_code": part_map[order_map[operation.work_order_id].part_id].sku_code,
        "resource_id": operation.resource_id,
        "resource_name": resource_map[operation.resource_id].name,
        "plant": resource_map[operation.resource_id].plant,
        "stage": operation.stage,
        "start_hour": operation.start_hour,
        "end_hour": operation.end_hour,
        "batch_id": operation.batch_id,
        "is_late": operation.is_late,
        "delay_reason": operation.delay_reason,
    } for operation, operation_id in sorted(
        rows, key=lambda row: (row[0].start_hour, row[0].stage, row[0].work_order_id),
    )]


def _why_late(result, orders: list[WorkOrder]) -> list[dict]:
    order_map = {order.id: order for order in orders}
    return [{
        "work_order_id": order_id,
        "wo_number": order_map[order_id].wo_number,
        "due_date_hours": order_map[order_id].due_date_hours,
        "completion_hours": result.completion_hours[order_id],
        "delay_hours": round(max(0, result.completion_hours[order_id] - order_map[order_id].due_date_hours), 2),
        "priority": order_map[order_id].priority,
        "explanation": result.explanations.get(order_id, "Production capacity and stage precedence"),
    } for order_id in result.late_order_ids]


def _planning_origin_at(provenance: dict) -> datetime | None:
    """The instant solver hour zero stands for: the calendar's model hour zero, else the capture time."""
    for key in ("model_hour_zero", "captured_at"):
        value = provenance.get(key)
        if value:
            try:
                return factory_import.parse_timestamp(value, key)
            except HTTPException:
                return None
    return None


async def _persist_schedule(
    session: AsyncSession, result, provenance: dict, *, mode: str | None = None,
) -> tuple[str, list[str]]:
    """Add the run; returns its ID and one operation ID per `result.operations`."""
    version_id = f"sv-{uuid.uuid4().hex}"
    version = ScheduleVersion(
        id=version_id,
        created_at=datetime.now(timezone.utc),
        # Traceability turns solver hours into timestamps from this instant.
        planning_origin_at=_planning_origin_at(provenance),
        mode=mode or result.mode,
        total_late_orders=result.metrics["late_orders"],
        avg_wip_age_hours=result.metrics["avg_wip_age_hours"],
        bottleneck_resource_id=result.metrics.get("bottleneck_resource_id"),
        summary_metrics=result.metrics,
        provenance=provenance,
    )
    session.add(version)
    await session.flush()
    operation_ids = [f"op-{uuid.uuid4().hex}" for _ in result.operations]
    # Plain rows: one object per operation takes about four times as long, and every other request waits for it.
    # render_nulls: without it, a new statement starts whenever batch_id or delay_reason changes to or from None.
    await session.execute(insert(ScheduledOperation).execution_options(render_nulls=True), [{
        "id": operation_id,
        "schedule_version_id": version_id,
        "work_order_id": operation.work_order_id,
        "resource_id": operation.resource_id,
        "stage": operation.stage,
        "start_hour": operation.start_hour,
        "end_hour": operation.end_hour,
        "batch_id": operation.batch_id,
        "is_late": operation.is_late,
        "delay_reason": operation.delay_reason,
    } for operation_id, operation in zip(operation_ids, result.operations, strict=True)])
    return version_id, operation_ids


def _validate_generated_schedule(
    result, orders, parts, resources, *, grid, unavailable_resource_ids=None, calendar_coverage=None,
) -> dict:
    """Reject solver output before exposing it or persisting a schedule run.

    Returns the validation receipt: the rule families the independent checks examined.
    """
    try:
        if any(
            not grid.includes_hour(hour)
            for operation in result.operations
            for hour in (operation.start_hour, operation.end_hour)
        ):
            raise ScheduleValidationError("Operation is outside the planning grid")
        receipt = validate_schedule_rows(
            result.operations,
            orders,
            parts,
            resources,
            unavailable_resource_ids=unavailable_resource_ids,
            grid=grid,
        )
    except (ScheduleValidationError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(
            status_code=500,
            detail="Generated schedule failed independent validation",
        ) from exc
    receipt.record("planning_grid", len(result.operations))
    if calendar_coverage and any(op.end_hour > calendar_coverage["coverage_hours"] for op in result.operations):
        raise HTTPException(409, "Schedule extends past the recurring calendar coverage. Extend the factory calendar.")
    if calendar_coverage:
        receipt.record("calendar_coverage", len(result.operations))
    return receipt.as_dict()


@app.post("/api/schedule/optimize", dependencies=[Depends(require_schedule_write)])
async def optimize(
    request: OptimizeRequest,
    session: AsyncSession = Depends(get_session),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    async with request_deadline(session) as deadline:
        await factory_import.lock_factory(session, write=session.get_bind().dialect.name == "sqlite")
        request_data = request.model_dump(exclude_none=True)
        if not request.pin_operation_ids:
            request_data.pop("pin_operation_ids")
        record = await claim_request(session, idempotency_key, request_data)
        if record is not None and record.response is not None:
            return record.response
        response, early_searches = await _optimize_run(request, session)
        if record is not None:
            record.response = response
        check_deadline(deadline)
        await session.commit()
        if early_searches:
            search_turns.start_early(early_searches)
        return response


async def _load_operation_pins(
    session: AsyncSession, request: OptimizeRequest, snapshot_id: str, grid: PlanningGrid,
    continuous_ids: set[str],
) -> tuple[dict, tuple[OperationResult, ...]]:
    freeze = request.freeze_window
    operation_ids = request.pin_operation_ids
    if freeze is None:
        if len(set(operation_ids)) != len(operation_ids):
            raise HTTPException(status_code=422, detail="Select each pinned operation once")
        rows = (await session.scalars(select(ScheduledOperation).where(ScheduledOperation.id.in_(operation_ids)))).all()
        if len(rows) != len(operation_ids):
            raise HTTPException(status_code=404, detail="A pinned operation no longer exists")
        version_ids = {row.schedule_version_id for row in rows}
        if len(version_ids) != 1:
            raise HTTPException(status_code=422, detail="Select pins from one saved schedule")
        version_id = version_ids.pop()
    else:
        version_id = freeze.source_schedule_id
    version = await session.get(ScheduleVersion, version_id)
    if version is None and freeze is not None:
        raise HTTPException(status_code=404, detail="The freeze window's source schedule no longer exists")
    if version is None or version.mode not in {"NAIVE_ERP", "INDOFLOW_OPTIMIZED"}:
        raise HTTPException(status_code=422, detail="Pins must come from a saved FIFO or optimized schedule")
    if (version.provenance or {}).get("input_snapshot_id") != snapshot_id:
        raise HTTPException(status_code=409, detail="Pinned operations belong to a different factory snapshot")
    if (version.provenance or {}).get("planning_step_minutes", DEFAULT_PLANNING_GRID.step_minutes) != grid.step_minutes:
        raise HTTPException(status_code=409, detail="Pinned operations use a different planning resolution")
    cutoff = None
    if freeze is not None:
        ticks = round(freeze.before_hour * grid.ticks_per_hour)
        if ticks < 1 or not grid.includes_hour(freeze.before_hour):
            raise HTTPException(status_code=422, detail=f"Use {grid.step_minutes}-minute steps for the freeze cutoff")
        cutoff = grid.ticks_to_hours(ticks)
        rows = (await session.scalars(
            select(ScheduledOperation)
            .where(ScheduledOperation.schedule_version_id == version_id, ScheduledOperation.start_hour < cutoff)
            .order_by(ScheduledOperation.start_hour, ScheduledOperation.id)
            .limit(MAX_FREEZE_OPERATIONS + 1)
        )).all()
        if not rows:
            raise HTTPException(status_code=422, detail="No operations start before the freeze cutoff")
        if len(rows) > MAX_FREEZE_OPERATIONS:
            raise HTTPException(status_code=422, detail=f"The freeze window includes more than {MAX_FREEZE_OPERATIONS} operations")
        operation_ids = [row.id for row in rows]
    if any(
        (row.batch_id is not None) != (row.stage == "Sintering" and row.resource_id not in continuous_ids)
        for row in rows
    ):
        raise HTTPException(status_code=422, detail="The saved operation has incomplete or invalid furnace batch data")
    if freeze is None:
        cycles = {
            (row.batch_id, row.resource_id, row.start_hour, row.end_hour)
            for row in rows if row.batch_id is not None
        }
        if cycles:
            additional = (await session.scalars(
                select(ScheduledOperation).where(
                    ScheduledOperation.schedule_version_id == version_id,
                    ScheduledOperation.stage == "Sintering",
                    ScheduledOperation.id.not_in(operation_ids),
                    tuple_(
                        ScheduledOperation.batch_id, ScheduledOperation.resource_id,
                        ScheduledOperation.start_hour, ScheduledOperation.end_hour,
                    ).in_(cycles),
                ).order_by(ScheduledOperation.start_hour, ScheduledOperation.id).limit(MAX_OPERATION_PINS + 1)
            )).all()
            if len(rows) + len(additional) > MAX_OPERATION_PINS:
                raise HTTPException(
                    status_code=422, detail=f"The selection includes more than {MAX_OPERATION_PINS} operations with full furnace batches",
                )
            rows = [*rows, *additional]
            operation_ids = [*operation_ids, *(row.id for row in additional)]
    provenance = {"source_schedule_id": version_id, "source_operation_ids": operation_ids}
    if cutoff is not None:
        provenance["freeze_before_hour"] = cutoff
    return provenance, tuple(_saved_operation(row) for row in rows)


def _saved_operation(row: ScheduledOperation) -> OperationResult:
    return OperationResult(row.work_order_id, row.resource_id, row.stage, row.start_hour, row.end_hour, row.batch_id)


def _validate_pin_source(operations, specs, parts, resources, coverage_hours, grid):
    try:
        validate_schedule_rows(operations, specs, parts, resources, grid=grid)
    except (ScheduleValidationError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(status_code=422, detail="The saved pin source failed schedule validation") from exc
    if any(not grid.includes_hour(hour) for op in operations for hour in (op.start_hour, op.end_hour)):
        raise HTTPException(status_code=422, detail="The saved pin source has times outside the scheduling grid")
    if coverage_hours is not None and any(op.end_hour > coverage_hours for op in operations):
        raise HTTPException(status_code=422, detail="The saved pin source extends past the current calendar coverage")


def _goal_searches(snapshot_id, specs, resources, parts, *, time_limit_seconds, grid, calendar_coverage):
    """Two functions for planning a goal without pins, both through the kept plans.

    ``plan(goal, button)`` answers a click. ``prepare(goal)`` searches before one. Compare goals and
    Optimize build their searches here, so the same key always stands for the same search.
    """
    deterministic = deterministic_search_enabled()
    transport = _transport_inputs(calendar_coverage)
    # A search can outlive its request, whose database rows then lose their values. These copies do not.
    machines = [planning_resource(resource, grid) for resource in resources]
    part_map = {part.id: planning_part(part) for part in parts}
    kept_plans.use_snapshot(snapshot_id)

    def key(goal):
        return plan_key(snapshot_id, goal, time_limit_seconds, grid, deterministic)

    def search(goal):
        return _timed_schedule(
            run_solver, specs, machines, part_map, time_limit_seconds=time_limit_seconds, objective_profile=goal,
            grid=grid, deterministic=deterministic, **transport,
        )

    def plan(goal, button) -> Plan:
        found = kept_plans.find_or_solve(key(goal), button, lambda: search(goal))
        if found.result.metrics.get("search_mode") == "dispatch":
            # Dispatch only records the limit it was given; it never reads the clock.
            found.result.metrics["solver_time_limit_seconds"] = time_limit_seconds
        return found

    def prepare(goal) -> None:
        kept_plans.prepare(key(goal), lambda: search(goal))

    return plan, prepare


def _early_searches(prepare, request: OptimizeRequest, optimized: Plan) -> list:
    """The goals to plan before anyone asks, if Compare goals would ask for the same searches."""
    compare_seconds = ObjectiveComparisonRequest.model_fields["time_limit_seconds"].default
    if (
        not early_planning_enabled()
        or capped_seconds(request.time_limit_seconds) != capped_seconds(compare_seconds)
        or optimized.elapsed_ms > MAX_EARLY_SEARCH_SECONDS * 1_000
    ):
        return []
    return [partial(prepare, goal) for goal in OBJECTIVE_WEIGHTS if goal != request.objective_profile]


async def _optimize_run(request: OptimizeRequest, session: AsyncSession) -> tuple[dict, list]:
    """Save and compare FIFO ERP and optimized CP-SAT schedules. Also returns searches worth starting early."""
    grid = configured_planning_grid()
    resources, parts, work_orders = await _load_factory(session)
    calendar_coverage = next((resource.calendar_coverage for resource in resources if resource.calendar_coverage), None)
    snapshot_payload = factory_snapshot_payload(resources, parts, work_orders)
    input_snapshot_id = snapshot_fingerprint(snapshot_payload)
    captured_at = datetime.now(timezone.utc).isoformat()
    specs = _order_specs(work_orders)
    part_map = {part.id: part for part in parts}
    pin_provenance = None
    pins: tuple[OperationResult, ...] = ()
    pin_source: tuple[OperationResult, ...] = ()
    coverage_hours = calendar_coverage["coverage_hours"] if calendar_coverage else None
    if request.pin_operation_ids or request.freeze_window is not None:
        continuous_ids = {resource.id for resource in resources if continuous_feed(resource) is not None}
        pin_provenance, pins = await _load_operation_pins(session, request, input_snapshot_id, grid, continuous_ids)
        try:
            use_dispatch = len(pins) > CP_SAT_PIN_LIMIT or await solve_pool.run(
                lambda: uses_continuous_furnace(specs, resources, part_map)
                or exceeds_cp_sat_model_budget(specs, resources, part_map),
            )
        except (SchedulingError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if use_dispatch:
            rows = (await session.scalars(select(ScheduledOperation).where(
                ScheduledOperation.schedule_version_id == pin_provenance["source_schedule_id"],
            ).order_by(ScheduledOperation.id))).all()
            pin_source = tuple(_saved_operation(row) for row in rows)

    def make_runs():
        if pin_source:
            _validate_pin_source(pin_source, specs, parts, resources, coverage_hours, grid)
        baseline = _timed_schedule(run_baseline, specs, resources, part_map, grid=grid)
        if pin_provenance is None:
            return baseline, plan(request.objective_profile, "optimize")
        # Pins and freeze windows never read or write the kept plans.
        return baseline, Plan(*_timed_schedule(
            run_solver, specs, resources, part_map,
            time_limit_seconds=request.time_limit_seconds, objective_profile=request.objective_profile,
            pinned_operations=pins, pin_source_operations=pin_source, calendar_coverage_hours=coverage_hours,
            grid=grid, deterministic=deterministic_search_enabled(), **_transport_inputs(calendar_coverage),
        ), solved_at=captured_at)

    try:
        if pin_provenance is None:
            plan, prepare = _goal_searches(
                input_snapshot_id, specs, resources, parts, time_limit_seconds=request.time_limit_seconds,
                grid=grid, calendar_coverage=calendar_coverage,
            )
        (baseline_result, baseline_ms), optimized = await solve_pool.run(make_runs)
    except (SchedulingError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    optimized_result, optimized_ms = optimized.result, optimized.elapsed_ms
    baseline_validation = _validate_generated_schedule(
        baseline_result, specs, parts, resources, grid=grid, calendar_coverage=calendar_coverage,
    )
    optimized_validation = _validate_generated_schedule(
        optimized_result, specs, parts, resources, grid=grid, calendar_coverage=calendar_coverage,
    )
    common = _input_provenance(input_snapshot_id, captured_at, calendar_coverage, resources)
    baseline_provenance = {**common, **_solver_provenance(
        baseline_result, baseline_ms, grid=grid, baseline=True, validation=baseline_validation,
    )}
    optimized_provenance = {**common, **_solver_provenance(
        optimized_result, optimized_ms, grid=grid, validation=optimized_validation,
    )}
    if pin_provenance is not None:
        times = {(op.work_order_id, op.stage): (op.resource_id, op.start_hour, op.end_hour)
                 for op in optimized_result.operations}
        if any(times.get((pin.work_order_id, pin.stage)) != (pin.resource_id, pin.start_hour, pin.end_hour)
               for pin in pins):
            raise HTTPException(status_code=500, detail="Generated schedule failed independent pin validation")
        optimized_provenance["operation_pins"] = pin_provenance
    if optimized.reused:
        # captured_at is this click. The search ran earlier, and solve_elapsed_ms is the time it took then.
        optimized_provenance.update(reused=True, solved_at=optimized.solved_at)
    if any(order.stage_transfers for order in work_orders):
        await save_replay_snapshot(session, input_snapshot_id, snapshot_payload)
        for provenance in (baseline_provenance, optimized_provenance):
            provenance["replay_snapshot_version"] = REPLAY_SNAPSHOT_VERSION
    baseline_id, baseline_operation_ids = await _persist_schedule(session, baseline_result, baseline_provenance)
    optimized_id, optimized_operation_ids = await _persist_schedule(session, optimized_result, optimized_provenance)

    comparison = {
        "baseline": {**baseline_result.metrics, "schedule_version_id": baseline_id, "provenance": baseline_provenance},
        "optimized": {**optimized_result.metrics, "schedule_version_id": optimized_id, "provenance": optimized_provenance},
        "delta": {
            "late_orders": optimized_result.metrics["late_orders"] - baseline_result.metrics["late_orders"],
            "avg_wip_age_hours": round(optimized_result.metrics["avg_wip_age_hours"] - baseline_result.metrics["avg_wip_age_hours"], 2),
            "throughput": optimized_result.metrics["throughput"] - baseline_result.metrics["throughput"],
            "furnace_batch_efficiency_pct": round(
                optimized_result.metrics["furnace_batch_efficiency_pct"] - baseline_result.metrics["furnace_batch_efficiency_pct"], 1
            ),
        },
        "objective": _objective_comparison(specs, baseline_result, optimized_result, request.objective_profile, grid),
    }
    transport = await _transport_comparison(optimized_result, resources, work_orders, grid, calendar_coverage)
    if transport is not None:
        comparison["transport"] = transport
    released = await session.scalar(select(ScheduleDispatch).order_by(ScheduleDispatch.id.desc()).limit(1))
    if released is not None:
        comparison["release_change"] = {
            "dispatch_id": released.id,
            "released_at": utc_timestamp(released.released_at),
            **release_change(
                released.manifest["operations"], optimized_result.operations,
                _origin_offset_hours(calendar_coverage, released.planning_origin), grid.ticks_to_hours(1),
            ),
        }
    response = {
        "comparison": comparison,
        "gantt": {
            "baseline": _timeline(baseline_result, work_orders, parts, resources, baseline_operation_ids),
            "optimized": _timeline(optimized_result, work_orders, parts, resources, optimized_operation_ids),
        },
        "why_late": {
            "baseline": _why_late(baseline_result, work_orders),
            "optimized": _why_late(optimized_result, work_orders),
        },
    }
    return response, _early_searches(prepare, request, optimized) if pin_provenance is None else []


async def _transport_comparison(result, resources, work_orders, grid, calendar_coverage) -> dict | None:
    """Run the release-time fleet and dock check on the proposed plan; None when no order crosses plants."""
    if not any(order.stage_transfers for order in work_orders):
        return None
    try:
        trips = scheduled_trips(result.operations, resources, work_orders, grid)
        if not trips:
            return {"status": "no_transfers", "detail": None, "trips": 0}
        capacity = configured_transport_capacity()
        if capacity is None:
            return {"status": "not_configured", "detail": "Transport fleet and dock capacity are not configured",
                    "trips": len(trips)}
        origin = factory_import.parse_timestamp(
            calendar_coverage["model_hour_zero"] if calendar_coverage else None, "model_hour_zero",
        )
        check = await solve_pool.run(lambda: plan_capacity(trips, capacity, grid, origin), wait_for_early=False)
    except (HTTPException, KeyError, ValueError) as exc:
        # The check could not run (for example a lane without configured capacity); never report it as passed.
        detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
        return {"status": "not_checked", "detail": detail, "trips": 0}
    if check["status"] == "feasible":
        return {"status": "feasible", "detail": None, "trips": len(check["trips"])}
    if check["status"] == "infeasible":
        return {"status": "over_capacity", "detail": check["detail"], "trips": len(trips)}
    return {"status": "not_checked", "detail": check["detail"], "trips": len(trips)}


def _origin_offset_hours(calendar_coverage, release_origin) -> float:
    """Hours from a release's planning origin to the current model hour zero (now, without a calendar)."""
    if not calendar_coverage or not calendar_coverage.get("model_hour_zero"):
        current = datetime.now(timezone.utc)
    else:
        current = factory_import.parse_timestamp(calendar_coverage["model_hour_zero"], "model_hour_zero")
    return (current - in_utc(release_origin)).total_seconds() / 3600


PROMISE_ORDER_ID = "order-promise-quote"


@app.post("/api/schedule/promise", dependencies=[Depends(require_schedule_write)])
async def promise_order(request: OrderPromiseRequest, session: AsyncSession = Depends(get_session)) -> dict:
    """Quote a prospective order: its planned finish and the existing orders it would delay. Saves nothing."""
    async with request_deadline(session):
        await factory_import.lock_factory(session)
        grid = configured_planning_grid()
        resources, parts, work_orders = await _load_factory(session)
        part = next((item for item in parts if item.sku_code.casefold() == request.sku_code.casefold()), None)
        if part is None:
            raise HTTPException(422, f"Unknown sku_code '{request.sku_code}'. Use a registered part from GET /api/catalog.")
        route = list(part.process_route or default_route(part.requires_machining))
        active = [resource for resource in resources if resource.status == "ACTIVE"]
        # Quotes stay at one plant: offer plants where every stage on the route is qualified.
        route_plants = sorted(
            candidate for candidate in {resource.plant for resource in active if resource.plant}
            if all(eligible_resources(active, part, stage, plant=candidate) for stage in route)
        )
        if not route_plants:
            raise HTTPException(422, f"No single plant has qualified resources for every stage of {part.sku_code}")
        plant = request.plant or (route_plants[0] if len(route_plants) == 1 else None)
        if plant is None:
            raise HTTPException(422, f"Choose the plant for {part.sku_code}: " + ", ".join(route_plants))
        if plant not in route_plants:
            raise HTTPException(
                422, f"{part.sku_code} cannot run its whole route at {plant}. Plants that can: " + ", ".join(route_plants),
            )
        specs = _order_specs(work_orders)
        # An order larger than the furnace or vessel capacity is quoted as lots, as ERP import splits it.
        try:
            lots = split_lots("QUOTE", request.quantity, part, stage_plants(plant, route, None), resources)
        except ValueError as exc:
            raise HTTPException(422, f"IndoFlow cannot plan this order: {exc}") from exc
        quotes = [
            OrderSpec(
                id=f"{PROMISE_ORDER_ID}-{index + 1}", wo_number=f"QUOTE-{index + 1}", part_id=part.id,
                quantity=size, due_date_hours=request.requested_due_hours, priority=request.priority,
                current_stage=route[0], wip_age_hours=0.0, plant=plant,
            )
            for index, size in enumerate([size for _, size in lots] or [request.quantity])
        ]
        calendar_coverage = next((item.calendar_coverage for item in resources if item.calendar_coverage), None)
        part_map = {item.id: item for item in parts}
        solve_options = {
            "time_limit_seconds": request.time_limit_seconds, "objective_profile": request.objective_profile,
            "grid": grid, "deterministic": True, **_transport_inputs(calendar_coverage),
        }
        try:
            reference, quoted = await solve_pool.run(lambda: (
                run_solver(specs, resources, part_map, **solve_options),
                run_solver([*specs, *quotes], resources, part_map, **solve_options),
            ))
        except (SchedulingError, ValueError) as exc:
            raise HTTPException(422, f"IndoFlow cannot plan this order: {exc}") from exc
        _validate_generated_schedule(reference, specs, parts, resources, grid=grid, calendar_coverage=calendar_coverage)
        validation = _validate_generated_schedule(
            quoted, [*specs, *quotes], parts, resources, grid=grid, calendar_coverage=calendar_coverage,
        )
        return {
            "sku_code": part.sku_code, "quantity": request.quantity, "priority": request.priority,
            "plant": plant, "objective_profile": request.objective_profile,
            "lots": [quote.quantity for quote in quotes],
            # A planning estimate for a planner, never a delivery commitment.
            "estimate_only": True,
            "not_a_customer_quote": True,
            "limitations": [
                "No price, material availability, inspection plan, certification, shipping, or calendar-date "
                "lead time is modeled.",
                "This is a planning estimate only; a planner must review it before making a delivery commitment.",
            ],
            "operations": [
                operation for operation in _timeline(quoted, [*specs, *quotes], parts, resources)
                if operation["work_order_id"] in {quote.id for quote in quotes}
            ],
            **promise_summary(reference, quoted, specs, quotes, grid.ticks_to_hours(1)),
            "validation_passed": bool(validation.get("passed")),
            "dataset_type": (await factory_import.dataset_metadata(session))["dataset_type"],
        }


@app.post("/api/schedule/objectives", dependencies=[Depends(require_schedule_write)])
async def compare_objectives(
    request: ObjectiveComparisonRequest, session: AsyncSession = Depends(get_session),
) -> dict:
    """Compare one plan per objective for the current inputs, searching those not planned yet. Saves nothing."""
    async with request_deadline(session):
        await factory_import.lock_factory(session)
        grid = configured_planning_grid()
        resources, parts, work_orders = await _load_factory(session)
        specs = _order_specs(work_orders)
        part_map = {item.id: item for item in parts}
        calendar_coverage = next((item.calendar_coverage for item in resources if item.calendar_coverage), None)
        try:
            plan, _ = _goal_searches(
                factory_fingerprint(resources, parts, work_orders), specs, resources, parts,
                time_limit_seconds=request.time_limit_seconds, grid=grid, calendar_coverage=calendar_coverage,
            )
            results = await solve_pool.run(
                lambda: [(profile, plan(profile, "compare").result) for profile in OBJECTIVE_WEIGHTS],
            )
            reference = await solve_pool.run(lambda: run_baseline(specs, resources, part_map, grid=grid))
        except (SchedulingError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        for _, result in results:
            _validate_generated_schedule(result, specs, parts, resources, grid=grid, calendar_coverage=calendar_coverage)
        options = [objective_option(profile, result) for profile, result in results]
        return {
            "reference": objective_option("fifo_reference", reference)["metrics"],
            "options": options,
            "reproducible": all(option["reproducible"] for option in options),
            "distinct_plans": len({option["plan_fingerprint"] for option in options}),
        }


def _decision_view(row: PlanDecision) -> dict:
    return {
        "id": row.id, "schedule_version_id": row.schedule_version_id, "decision": row.decision,
        "reason": row.reason, "actor": row.actor, "decided_at": utc_timestamp(row.decided_at),
    }


@app.get("/api/schedules/{schedule_id}/decisions", dependencies=[Depends(require_api_access)])
async def list_plan_decisions(
    schedule_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")],
    session: AsyncSession = Depends(get_session),
) -> dict:
    if await session.get(ScheduleVersion, schedule_id) is None:
        raise HTTPException(404, "Schedule not found")
    rows = (await session.scalars(select(PlanDecision).where(
        PlanDecision.schedule_version_id == schedule_id,
    ).order_by(PlanDecision.id))).all()
    return {"schedule_version_id": schedule_id, "decisions": [_decision_view(row) for row in rows]}


@app.post("/api/schedules/{schedule_id}/decisions", status_code=201, dependencies=[Depends(require_schedule_write)])
async def record_plan_decision(
    request: PlanDecisionRequest,
    schedule_id: Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")],
    session: AsyncSession = Depends(get_session),
    user: Annotated[str | None, Header(alias="X-IndoFlow-User")] = None,
) -> dict:
    """Record a planner's decision and reason. The gateway supplies the signed-in name."""
    # One save at a time for each plan, so a repeated request sees the first entry.
    if session.get_bind().dialect.name == "sqlite":
        await factory_import.lock_factory(session, write=True)
    version = await session.scalar(select(ScheduleVersion).where(
        ScheduleVersion.id == schedule_id,
    ).with_for_update())
    if version is None:
        raise HTTPException(404, "Schedule not found")
    if version.mode not in ("INDOFLOW_OPTIMIZED", "SCENARIO"):
        raise HTTPException(409, "Record decisions on a proposed or scenario plan, not the FIFO reference")
    actor = user if user and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}", user) else "api-client"
    # The page sends a decision again when the answer to the first try was lost.
    latest = await _latest_decision(session, schedule_id)
    if latest and (latest.decision, latest.reason, latest.actor) == (request.decision, request.reason, actor):
        return _decision_view(latest)
    row = PlanDecision(
        schedule_version_id=schedule_id, decision=request.decision, reason=request.reason, actor=actor,
        decided_at=datetime.now(timezone.utc),
    )
    session.add(row)
    await session.commit()
    return _decision_view(row)


@app.get("/api/admin/execution-adherence")
async def execution_adherence(
    dispatch_id: Annotated[int, Query(ge=1, le=2_147_483_647)],
    session: AsyncSession = Depends(get_session),
    actor: str | None = Depends(require_admin),
) -> dict:
    """Planned versus recorded start and finish for each operation of a release."""
    release = await session.get(ScheduleDispatch, dispatch_id)
    if release is None:
        raise HTTPException(404, "Released schedule not found")
    events = (await session.scalars(select(ScheduleExecutionEvent).where(
        ScheduleExecutionEvent.dispatch_id == release.id,
    ))).all()
    grid = configured_planning_grid()
    return {
        "dispatch_id": release.id, "released_at": utc_timestamp(release.released_at),
        **adherence(release, events, datetime.now(timezone.utc), grid.step_minutes),
    }


def _transport_inputs(calendar_coverage) -> dict:
    """Fleet and dock capacity for joint planning, with the model hour zero its closures need."""
    capacity = configured_transport_capacity()
    if capacity is None:
        return {}
    origin = None
    if calendar_coverage and calendar_coverage.get("model_hour_zero"):
        origin = factory_import.parse_timestamp(calendar_coverage["model_hour_zero"], "model_hour_zero")
    return {"transport": capacity, "transport_origin": origin}


def _objective_comparison(specs, baseline_result, optimized_result, profile: ObjectiveProfile, grid) -> dict:
    """Score both plans on the objective the solver minimized, so a regression is visible."""
    reference = schedule_objective_value(specs, baseline_result.operations, objective_profile=profile, grid=grid)
    proposed = schedule_objective_value(specs, optimized_result.operations, objective_profile=profile, grid=grid)
    return {
        "profile": profile,
        "reference_value": reference,
        "proposed_value": proposed,
        "proposed_worse": proposed > reference,
    }


def _timed_schedule(method, *args, **kwargs):
    start = perf_counter()
    result = method(*args, **kwargs)
    return result, round((perf_counter() - start) * 1_000, 2)


def _input_provenance(input_snapshot_id, captured_at, calendar_coverage, resources):
    provenance = {
        "input_snapshot_id": input_snapshot_id,
        "captured_at": captured_at,
        "metric_definition_version": "schedule-metrics-v1",
        "time_origin": "planning_snapshot_relative_hours",
    }
    continuous_ids = sorted(resource.id for resource in resources if continuous_feed(resource) is not None)
    if continuous_ids:
        provenance["continuous_furnace_resource_ids"] = continuous_ids
    if calendar_coverage:
        provenance["model_hour_zero"] = calendar_coverage["model_hour_zero"]
        provenance["calendar_coverage_end"] = calendar_coverage["coverage_end"]
        provenance["resource_calendar_timezones"] = {
            resource.id: resource.calendar_coverage["timezone"]
            for resource in resources if resource.calendar_coverage
        }
    return provenance


def _solver_provenance(result, elapsed_ms, *, grid, validation: dict, baseline=False):
    cp_status = None if baseline else result.metrics["cp_sat_status"]
    solver_status = "HEURISTIC" if baseline else result.metrics["solver_status"]
    method = "HEURISTIC" if "FALLBACK" in solver_status or solver_status.startswith("HEURISTIC_") else "CP_SAT"
    profile = None if baseline else result.metrics.get("objective_profile")
    return {
        "method": "FIFO_BASELINE" if baseline else method,
        "solver_status": solver_status,
        "cp_sat_status": cp_status,
        # Feasible means the independent validator passed this exact schedule.
        "feasible": bool(validation.get("passed")),
        "validation": validation,
        "solve_elapsed_ms": elapsed_ms,
        "planning_step_minutes": grid.step_minutes,
        "operation_count": len(result.operations),
        # False when the clock ended the search: the same inputs may then give another plan.
        "reproducible": baseline or bool(result.metrics.get("reproducible")),
        "objective_profile": profile,
        "objective_value": None if baseline else result.metrics.get("objective_value"),
        "objective_lower_bound": None if baseline else result.metrics.get("objective_lower_bound"),
        "optimality_gap_pct": None if baseline else result.metrics.get("optimality_gap_pct"),
        "solver_config": None if cp_status is None or cp_status.startswith("NOT_RUN_") else {
            "time_limit_seconds": result.metrics["solver_time_limit_seconds"],
            "random_seed": CP_SAT_RANDOM_SEED,
            "search_workers": 1 if result.metrics.get("search_mode") == "deterministic" else CP_SAT_SEARCH_WORKERS,
            "objective_weights": OBJECTIVE_WEIGHTS.get(profile),
        },
    }


@app.post("/api/schedule/simulate", dependencies=[Depends(require_schedule_write)])
async def simulate(
    request: ScenarioRequest,
    session: AsyncSession = Depends(get_session),
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict:
    saving = request.save_name is not None
    if saving and idempotency_key is None:
        raise HTTPException(422, "Idempotency-Key is required when saving a scenario")
    async with request_deadline(session) as deadline:
        await factory_import.lock_factory(session, write=saving and session.get_bind().dialect.name == "sqlite")
        if not saving:
            return await _simulate_run(request, session)
        record = await claim_request(session, idempotency_key, {"saved_scenario": request.model_dump()})
        if record is not None and record.response is not None:
            return record.response
        response = await _simulate_run(request, session)
        if record is not None:
            record.response = response
        check_deadline(deadline)
        await session.commit()
        return response


@app.post("/api/schedule/replay", dependencies=[Depends(require_schedule_write)])
async def replay_scenario(
    request: ScenarioReplayRequest, session: AsyncSession = Depends(get_session),
) -> dict:
    async with request_deadline(session):
        await factory_import.lock_factory(session)
        version = await session.get(ScheduleVersion, request.schedule_id)
        if version is None or version.mode != "SCENARIO":
            raise HTTPException(404, "Saved scenario not found")
        provenance = version.provenance or {}
        saved_inputs = provenance.get("scenario_inputs")
        name = provenance.get("scenario_name")
        saved_snapshot = provenance.get("input_snapshot_id")
        if not isinstance(saved_inputs, dict) or not name or not saved_snapshot:
            raise HTTPException(409, "This scenario has incomplete saved inputs")
        snapshot_version = provenance.get("replay_snapshot_version")
        source = request.source or ("saved" if snapshot_version is not None else "current")
        factory = None
        captured_at = None
        expected = None
        if source == "verified":
            expected = provenance.get("replay_verification")
            if not isinstance(expected, dict) or expected.get("version") not in (1, REPLAY_VERIFICATION_VERSION):
                raise HTTPException(409, "This scenario predates verified replay")
            if expected.get("version") == REPLAY_VERIFICATION_VERSION and not expected.get("reproducible"):
                raise HTTPException(
                    409,
                    "This scenario's search stopped on the wall-clock safety limit, so it cannot be "
                    "reproduced exactly. Replay it from the saved snapshot instead.",
                )
            if expected.get("runtime") != solver_runtime():
                raise HTTPException(
                    409,
                    "Verified replay requires the original scheduling runtime. Download the replay bundle and "
                    "run verify_replay_bundle.py --use-archived-runtime to verify it with the archived code.",
                )
        if source in ("saved", "verified"):
            if snapshot_version is None:
                raise HTTPException(409, "This scenario predates retained factory snapshots")
            factory = await load_replay_snapshot(session, saved_snapshot, snapshot_version)
            captured_at = provenance.get("captured_at")
        try:
            grid = PlanningGrid(provenance.get("planning_step_minutes", DEFAULT_PLANNING_GRID.step_minutes))
            inputs = ScenarioRequest.model_validate({
                **saved_inputs,
                "objective_profile": provenance.get("objective_profile"),
                "time_limit_seconds": request.time_limit_seconds or provenance.get("scenario_time_limit_seconds", 3.0),
                "save_name": None,
            })
        except ValueError as exc:
            raise HTTPException(409, "This scenario uses incompatible saved inputs") from exc
        response = await _simulate_run(
            inputs, session, factory=factory, captured_at=captured_at, grid=grid, expected_replay=expected,
        )
        return {
            **response,
            "replayed_scenario": {
                "id": version.id,
                "name": name,
                "source": source,
                "same_snapshot": response["provenance"]["input_snapshot_id"] == saved_snapshot,
                **({"verified_result": True} if expected is not None else {}),
            },
        }


@app.post("/api/admin/transport-preview")
async def preview_schedule_transport(
    schedule_id: Annotated[str, Query(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")],
    session: AsyncSession = Depends(get_session),
    actor: str | None = Depends(require_admin),
):
    if actor is None:
        raise HTTPException(403, "A named administrator is required to preview transport")
    capacity = configured_transport_capacity()
    if capacity is None:
        raise HTTPException(409, "Transport fleet and dock capacity are not configured")
    await factory_import.lock_factory(session)
    version = await session.get(ScheduleVersion, schedule_id)
    if version is None:
        raise HTTPException(404, "Saved schedule not found")
    provenance = version.provenance or {}
    snapshot_id = provenance.get("input_snapshot_id")
    snapshot_version = provenance.get("replay_snapshot_version")
    if not snapshot_id or snapshot_version is None:
        raise HTTPException(409, "This schedule has no retained transfer inputs. Save a new run with cross-plant orders.")
    if "operation_count" not in provenance:
        raise HTTPException(409, "This schedule predates transport checks. Save a new run to check transport capacity.")
    resources, _parts, orders = await load_replay_snapshot(session, snapshot_id, snapshot_version)
    rows = list(await session.scalars(select(ScheduledOperation).where(
        ScheduledOperation.schedule_version_id == schedule_id,
    ).limit(100_001)))
    if len(rows) > 100_000:
        raise HTTPException(409, "Transport preview supports schedules with up to 100,000 operations")
    if provenance["operation_count"] != len(rows):
        raise HTTPException(409, "This schedule is missing saved operations")
    try:
        grid = PlanningGrid(provenance["planning_step_minutes"])
        trips = scheduled_trips(rows, resources, orders, grid)
        model_origin = factory_import.parse_timestamp(provenance.get("model_hour_zero"), "model_hour_zero")
        await session.rollback()
        result = await solve_pool.run(lambda: plan_capacity(trips, capacity, grid, model_origin))
    except (KeyError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return JSONResponse({
        "schedule_id": schedule_id, "input_snapshot_id": snapshot_id,
        "model_hour_zero": provenance.get("model_hour_zero"), "transfer_count": len(trips), **result,
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/admin/schedule-replay-bundle")
async def download_replay_bundle(
    schedule_id: Annotated[str, Query(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")],
    session: AsyncSession = Depends(get_session),
    actor: str | None = Depends(require_admin),
) -> JSONResponse:
    if actor is None:
        raise HTTPException(403, "A named administrator is required to export factory inputs")
    await factory_import.lock_factory(session)
    version = await session.get(ScheduleVersion, schedule_id)
    if version is None or version.mode != "SCENARIO":
        raise HTTPException(404, "Saved scenario not found")
    provenance = version.provenance or {}
    snapshot_id = provenance.get("input_snapshot_id")
    snapshot = await session.get(FactorySnapshot, snapshot_id) if snapshot_id else None
    if snapshot is None or snapshot.schema_version != provenance.get("replay_snapshot_version"):
        raise HTTPException(409, "The original factory snapshot is missing or uses an unsupported version")
    bundle = {
        "bundle_version": BUNDLE_VERSION,
        "schedule_id": schedule_id,
        "snapshot_version": snapshot.schema_version,
        "snapshot_id": snapshot_id,
        "factory_snapshot": snapshot.payload,
        "captured_at": provenance.get("captured_at"),
        "planning_step_minutes": provenance.get("planning_step_minutes"),
        "objective_profile": provenance.get("objective_profile"),
        "time_limit_seconds": provenance.get("scenario_time_limit_seconds"),
        "scenario_inputs": provenance.get("scenario_inputs"),
        "verification": provenance.get("replay_verification"),
    }
    runtime = (provenance.get("replay_verification") or {}).get("runtime")
    archive = await load_runtime_archive(session, runtime) if isinstance(runtime, str) else None
    if archive is not None:
        bundle["runtime_archive"] = archive
    try:
        check_bundle(bundle, REPLAY_SNAPSHOT_VERSION)
        response = JSONResponse(bundle, headers={
            "Content-Disposition": f'attachment; filename="indoflow-replay-{schedule_id}.json"',
            "Cache-Control": "no-store",
        })
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if len(response.body) > MAX_BUNDLE_BYTES:
        raise HTTPException(413, "Replay bundle exceeds 64 MiB")
    return response


def _scenario_grid_hour(hour: float, grid: PlanningGrid, collection: str, index: int, field: str) -> float:
    if not grid.includes_hour(hour):
        raise HTTPException(status_code=422, detail=[{
            "loc": ["body", collection, index, field],
            "msg": f"Use {grid.step_minutes}-minute steps",
        }])
    return grid.ticks_to_hours(round(hour * grid.ticks_per_hour))


async def _simulate_run(
    request: ScenarioRequest,
    session: AsyncSession,
    *,
    factory: tuple[list[Resource], list[Part], list[WorkOrder]] | None = None,
    captured_at: str | None = None,
    grid: PlanningGrid | None = None,
    expected_replay: dict | None = None,
) -> dict:
    """Report the what-if impact and stage a schedule pair when saving."""
    grid = grid or configured_planning_grid()
    resources, parts, work_orders = factory if factory is not None else await _load_factory(session)
    calendar_coverage = next((resource.calendar_coverage for resource in resources if resource.calendar_coverage), None)
    snapshot_payload = factory_snapshot_payload(resources, parts, work_orders)
    input_snapshot_id = snapshot_fingerprint(snapshot_payload)
    captured_at = captured_at or datetime.now(timezone.utc).isoformat()
    resource_ids = {resource.id for resource in resources}
    order_ids = {order.id for order in work_orders}
    unknown_resources = sorted(set(request.down_resource_ids) - resource_ids)
    unknown_orders = sorted(set(request.rush_order_ids) - order_ids)
    if unknown_resources:
        raise HTTPException(status_code=422, detail=f"Unknown down_resource_ids: {unknown_resources}")
    if unknown_orders:
        raise HTTPException(status_code=422, detail=f"Unknown rush_order_ids: {unknown_orders}")
    unavailable_orders = sorted(order.id for order in work_orders
                                if order.id in request.rush_order_ids
                                and order.status.upper() in UNSCHEDULABLE_ORDER_STATUSES)
    if unavailable_orders:
        raise HTTPException(status_code=422, detail=f"Unschedulable rush_order_ids: {unavailable_orders}")

    active_resource_ids = {resource.id for resource in resources if resource.status == "ACTIVE"}
    outage_windows: dict[str, list[list[float]]] = {}
    timed_outages = []
    for index, outage in enumerate(request.resource_outages):
        if outage.resource_id not in active_resource_ids or outage.resource_id in request.down_resource_ids:
            raise HTTPException(status_code=422, detail=[{
                "loc": ["body", "resource_outages", index, "resource_id"],
                "msg": "Choose an active machine without a full-horizon outage",
            }])
        start = _scenario_grid_hour(outage.start_hour, grid, "resource_outages", index, "start_hour")
        end = _scenario_grid_hour(outage.end_hour, grid, "resource_outages", index, "end_hour")
        if end <= start:
            raise HTTPException(status_code=422, detail=[{
                "loc": ["body", "resource_outages", index, "end_hour"],
                "msg": "Outage end must be after its start",
            }])
        outage_windows.setdefault(outage.resource_id, []).append([start, end])
        timed_outages.append(outage.model_copy(update={"start_hour": start, "end_hour": end}).model_dump())
    scenario_resources = [
        Resource(
            id=resource.id, name=resource.name, stage=resource.stage, plant=resource.plant,
            capacity_units=resource.capacity_units, alloy_compatibility=resource.alloy_compatibility,
            recipe_compatibility=resource.recipe_compatibility, setup_changeover_mins=resource.setup_changeover_mins,
            continuous_feed_mins=resource.continuous_feed_mins, calendar_coverage=resource.calendar_coverage,
            status=resource.status, blackout_windows=[*(resource.blackout_windows or []), *outage_windows[resource.id]],
        ) if resource.id in outage_windows else resource
        for resource in resources
    ]

    original_specs = _order_specs(work_orders)
    rush_ids = set(request.rush_order_ids)
    schedulable_order_ids = {
        order.id for order in original_specs if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES
    }
    order_overrides: dict[str, OrderOverride] = {}
    for index, override in enumerate(request.order_overrides):
        order_id = override.work_order_id
        if order_id not in schedulable_order_ids or order_id in rush_ids or order_id in order_overrides:
            raise HTTPException(status_code=422, detail=[{
                "loc": ["body", "order_overrides", index, "work_order_id"],
                "msg": "Choose a unique schedulable work order without a rush preset",
            }])
        if override.due_date_hours is not None:
            due = _scenario_grid_hour(override.due_date_hours, grid, "order_overrides", index, "due_date_hours")
            override = override.model_copy(update={"due_date_hours": due})
        order_overrides[order_id] = override
    factor = 1.0 + request.demand_spike_pct / 100.0
    scenario_specs = []
    for order in original_specs:
        changes = {"quantity": max(1, math.ceil(order.quantity * factor))}
        if order.id in rush_ids:
            changes.update(due_date_hours=min(order.due_date_hours, 24.0), priority=5)
        if order.id in order_overrides:
            changes.update(order_overrides[order.id].model_dump(exclude={"work_order_id"}, exclude_none=True))
        scenario_specs.append(replace(order, **changes))
    part_map = {part.id: part for part in parts}
    transport_inputs = _transport_inputs(calendar_coverage)
    # Saved scenarios can be verified later, so they use deterministic search.
    # Version 1 records came from time-limited parallel search and replay that way.
    deterministic = request.save_name is not None or (
        expected_replay is not None and expected_replay.get("version") == REPLAY_VERIFICATION_VERSION
    ) or (deterministic_search_enabled() and expected_replay is None)
    try:
        reference_run, scenario_run = await solve_pool.run(lambda: (
            _timed_schedule(
                run_solver, original_specs, resources, part_map,
                time_limit_seconds=request.time_limit_seconds, objective_profile=request.objective_profile,
                grid=grid, deterministic=deterministic, **transport_inputs,
            ),
            _timed_schedule(
                run_solver, scenario_specs, scenario_resources, part_map,
                down_resource_ids=set(request.down_resource_ids),
                time_limit_seconds=request.time_limit_seconds,
                objective_profile=request.objective_profile,
                grid=grid, deterministic=deterministic, **transport_inputs,
            ),
        ))
    except (SchedulingError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    reference, reference_ms = reference_run
    scenario, scenario_ms = scenario_run
    replay_verification = None
    if request.save_name is not None or expected_replay is not None:
        if expected_replay is not None and expected_replay.get("version") == 1:
            replay_verification = {"version": 1}
        else:
            replay_verification = {
                "version": REPLAY_VERIFICATION_VERSION,
                "reproducible": bool(reference.metrics.get("reproducible") and scenario.metrics.get("reproducible")),
            }
        replay_verification |= {
            "runtime": solver_runtime(),
            "reference": schedule_result_fingerprint(reference),
            "scenario": schedule_result_fingerprint(scenario),
        }
        if request.save_name is not None and session is not None:
            # Keep the code behind this result so it stays verifiable after upgrades.
            await archive_current_runtime(session)
    if (expected_replay or {}).get("reproducible") and not replay_verification["reproducible"]:
        # The clock ended this search, not its work limit, so its result says nothing about the saved one.
        raise HTTPException(
            409,
            "The check ran out of time before it finished, so it shows neither a match nor a difference. "
            "Try again when the server is less busy.",
        )
    if expected_replay is not None and replay_verification != expected_replay:
        raise HTTPException(409, "The solver returned a different result from the saved schedule")
    reference_validation = _validate_generated_schedule(
        reference, original_specs, parts, resources, grid=grid, calendar_coverage=calendar_coverage,
    )
    scenario_validation = _validate_generated_schedule(
        scenario,
        scenario_specs,
        parts,
        scenario_resources,
        unavailable_resource_ids=set(request.down_resource_ids),
        calendar_coverage=calendar_coverage,
        grid=grid,
    )

    original_by_id = {order.id: order for order in original_specs}
    scenario_by_id = {order.id: order for order in scenario_specs}
    due_impact = []
    for order_id in sorted(original_by_id):
        baseline_end = reference.completion_hours.get(order_id)
        scenario_end = scenario.completion_hours.get(order_id)
        if baseline_end is None or scenario_end is None:
            continue
        before_due = original_by_id[order_id].due_date_hours
        after_due = scenario_by_id[order_id].due_date_hours
        delay_before = max(0.0, baseline_end - before_due)
        delay_after = max(0.0, scenario_end - after_due)
        if (order_id in rush_ids or order_id in order_overrides
                or abs(scenario_end - baseline_end) >= 0.25 or abs(delay_after - delay_before) >= 0.25 or abs(after_due - before_due) >= 0.25):
            due_impact.append({
                "work_order_id": order_id,
                "wo_number": original_by_id[order_id].wo_number,
                "plant": original_by_id[order_id].plant,
                "priority": scenario_by_id[order_id].priority,
                "due_date_before_hours": before_due,
                "due_date_scenario_hours": after_due,
                "completion_before_hours": baseline_end,
                "completion_scenario_hours": scenario_end,
                "completion_delta_hours": round(scenario_end - baseline_end, 2),
                "late_before": delay_before > 0,
                "late_scenario": delay_after > 0,
                "delay_delta_hours": round(delay_after - delay_before, 2),
            })
    scenario_inputs = {
        "down_resource_ids": request.down_resource_ids,
        **({"resource_outages": timed_outages} if timed_outages else {}),
        "rush_order_ids": request.rush_order_ids,
        **({"order_overrides": [override.model_dump(exclude_none=True) for override in order_overrides.values()]}
           if order_overrides else {}),
        "demand_spike_pct": request.demand_spike_pct,
    }
    input_provenance = _input_provenance(input_snapshot_id, captured_at, calendar_coverage, resources)
    input_provenance["planning_step_minutes"] = grid.step_minutes
    reference_provenance = _solver_provenance(reference, reference_ms, grid=grid, validation=reference_validation)
    scenario_provenance = _solver_provenance(scenario, scenario_ms, grid=grid, validation=scenario_validation)
    saved_scenario = None
    if request.save_name is not None:
        await save_replay_snapshot(session, input_snapshot_id, snapshot_payload)
        input_provenance["replay_snapshot_version"] = REPLAY_SNAPSHOT_VERSION
        reference_id, _ = await _persist_schedule(
            session, reference, {**input_provenance, **reference_provenance}, mode="SCENARIO_REFERENCE",
        )
        scenario_id, _ = await _persist_schedule(
            session, scenario, {
                **input_provenance,
                **scenario_provenance,
                "scenario_name": request.save_name,
                "scenario_inputs": scenario_inputs,
                "scenario_time_limit_seconds": request.time_limit_seconds,
                "reference_schedule_version_id": reference_id,
                "replay_verification": replay_verification,
            }, mode="SCENARIO",
        )
        saved_scenario = {"id": scenario_id, "name": request.save_name, "reference_id": reference_id}
    return {
        "provenance": {**input_provenance, "persisted": saved_scenario is not None,
                       "reference": reference_provenance,
                       "scenario": scenario_provenance,
                       "reference_solver_status": reference.metrics["solver_status"],
                       "scenario_solver_status": scenario.metrics["solver_status"],
                       "reference_cp_sat_status": reference.metrics["cp_sat_status"],
                       "scenario_cp_sat_status": scenario.metrics["cp_sat_status"]},
        "scenario_inputs": scenario_inputs,
        **({"saved_scenario": saved_scenario} if saved_scenario is not None else {}),
        "reference_metrics": reference.metrics,
        "scenario_metrics": scenario.metrics,
        "delta": {
            "late_orders": scenario.metrics["late_orders"] - reference.metrics["late_orders"],
            "avg_wip_age_hours": round(scenario.metrics["avg_wip_age_hours"] - reference.metrics["avg_wip_age_hours"], 2),
            "throughput": scenario.metrics["throughput"] - reference.metrics["throughput"],
            "bottleneck_before": reference.metrics.get("bottleneck_resource_id"),
            "bottleneck_after": scenario.metrics.get("bottleneck_resource_id"),
        },
        "due_date_impact": due_impact,
        "why_late": _why_late(scenario, [
            WorkOrder(
                id=spec.id,
                wo_number=spec.wo_number,
                part_id=spec.part_id,
                quantity=spec.quantity,
                due_date_hours=spec.due_date_hours,
                priority=spec.priority,
                current_stage=spec.current_stage,
                status="QUEUED",
                wip_age_hours=spec.wip_age_hours,
                plant=spec.plant,
            ) for spec in scenario_specs
        ]),
        "gantt": _timeline(scenario, work_orders, parts, resources),
    }
