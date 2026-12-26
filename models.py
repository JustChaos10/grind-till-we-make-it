"""IndoFlow persistence models."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, JSON, Select, String, Text, UniqueConstraint,
    func, select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from domain import TERMINAL_ORDER_STATUSES


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Resource(Base):
    __tablename__ = "resources"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    plant: Mapped[str] = mapped_column(String(32), index=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    capacity_units: Mapped[int] = mapped_column(Integer, default=1)
    alloy_compatibility: Mapped[list[str]] = mapped_column(JSON, default=list)
    recipe_compatibility: Mapped[list[str]] = mapped_column(JSON, default=list)
    setup_changeover_mins: Mapped[int] = mapped_column(Integer, default=0)
    continuous_feed_mins: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Absolute planning-horizon blackout intervals in hours, e.g. [[8, 16]].
    # Weekly shift rules should be expanded to these windows for each horizon.
    blackout_windows: Mapped[list[list[float]]] = mapped_column(JSON, default=list)
    calendar_coverage: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", index=True)


class ResourceUtilizationWindow(Base):
    __tablename__ = "resource_utilization_windows"
    __table_args__ = (
        UniqueConstraint("source", "window_id", name="uq_resource_utilization_source_window"),
        Index("ix_resource_utilization_resource_time", "resource_id", "coverage_start", "id"),
        CheckConstraint("coverage_start < coverage_end", name="ck_resource_utilization_coverage_order"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(80))
    window_id: Mapped[str] = mapped_column(String(120))
    resource_id: Mapped[str] = mapped_column(ForeignKey("resources.id", ondelete="RESTRICT"))
    calendar_reference: Mapped[str] = mapped_column(String(120))
    coverage_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    coverage_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scheduled_windows: Mapped[list[list[str]]] = mapped_column(JSON)
    running_windows: Mapped[list[list[str]]] = mapped_column(JSON)


class Part(Base):
    __tablename__ = "parts"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    sku_code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    segment: Mapped[str] = mapped_column(String(32), index=True)
    alloy_family: Mapped[str] = mapped_column(String(48), index=True)
    sintering_recipe_id: Mapped[str] = mapped_column(String(64), index=True)
    debinding_recipe_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cycle_times_mins: Mapped[dict[str, float]] = mapped_column(JSON)
    requires_machining: Mapped[bool] = mapped_column(Boolean, default=True)
    # NULL preserves the legacy default route for existing parts.
    process_route: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    tool_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)


class WorkOrder(Base):
    __tablename__ = "work_orders"
    __table_args__ = (Index("ix_work_orders_status_due", "status", "due_date_hours"),)

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    wo_number: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    source_order_number: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    lot_split_superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stage_transfers: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    part_id: Mapped[str] = mapped_column(ForeignKey("parts.id", ondelete="RESTRICT"), index=True)
    # Plant selected by ERP/planning; NULL is retained for legacy records until backfilled.
    plant: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    due_date_hours: Mapped[float] = mapped_column(Float)
    priority: Mapped[int] = mapped_column(Integer, default=3)
    current_stage: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(24), default="QUEUED", index=True)
    wip_age_hours: Mapped[float] = mapped_column(Float, default=0)
    queue_entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    quality_hold_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    locked_resource_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    locked_until_hour: Mapped[float] = mapped_column(Float, default=0)


def open_work_orders() -> Select[tuple[WorkOrder]]:
    """Select every order that is not finished, held orders included.

    Finished orders are never purged, so a screen about current work must not load them.
    """
    return select(WorkOrder).where(func.upper(WorkOrder.status).not_in(sorted(TERMINAL_ORDER_STATUSES)))


class WorkOrderLotSplit(Base):
    __tablename__ = "work_order_lot_splits"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_order_number: Mapped[str] = mapped_column(String(40), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    plan: Mapped[dict] = mapped_column(JSON)


class FactoryMasterChange(Base):
    __tablename__ = "factory_master_changes"
    __table_args__ = (Index("ix_factory_master_change_subject", "kind", "subject_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[str] = mapped_column(String(80))
    actor_id: Mapped[str] = mapped_column(String(64))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    change: Mapped[dict] = mapped_column(JSON)


class WorkOrderTransferChange(Base):
    __tablename__ = "work_order_transfer_changes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    plan: Mapped[dict] = mapped_column(JSON)


class QualityRelease(Base):
    __tablename__ = "quality_releases"
    __table_args__ = (Index("ix_quality_releases_order_time", "order_id", "released_at"),)

    order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"), primary_key=True)
    import_batch_id: Mapped[str] = mapped_column(ForeignKey("import_batches.id", ondelete="RESTRICT"), primary_key=True)
    code: Mapped[str] = mapped_column(String(64))
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resulting_status: Mapped[str] = mapped_column(String(24))
    transfer: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    receipt_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QualityInspection(Base):
    __tablename__ = "quality_inspections"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"), index=True)
    hold_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    inspected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[str] = mapped_column(String(64))
    passed: Mapped[bool] = mapped_column(Boolean)
    reference: Mapped[str] = mapped_column(String(120))
    release_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="RESTRICT"), nullable=True,
    )


class StageQueueVisit(Base):
    __tablename__ = "stage_queue_visits"
    __table_args__ = (
        UniqueConstraint("source", "visit_id", name="uq_stage_queue_visit_source_id"),
        Index("ix_stage_queue_visit_order_time", "work_order_id", "entered_at", "id"),
        CheckConstraint("entered_at <= exited_at", name="ck_stage_queue_visit_time_order"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(80))
    visit_id: Mapped[str] = mapped_column(String(120))
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="RESTRICT"))
    stage: Mapped[str] = mapped_column(String(32))
    entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    exited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FactorySnapshot(Base):
    __tablename__ = "factory_snapshots"

    id: Mapped[str] = mapped_column(String(71), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON)


class ScheduleVersion(Base):
    __tablename__ = "schedule_versions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    # Solver hours are offsets from this instant; null for schedules saved before migration 0005.
    planning_origin_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mode: Mapped[str] = mapped_column(String(32), index=True)
    total_late_orders: Mapped[int] = mapped_column(Integer, default=0)
    avg_wip_age_hours: Mapped[float] = mapped_column(Float, default=0)
    bottleneck_resource_id: Mapped[str | None] = mapped_column(ForeignKey("resources.id", ondelete="SET NULL"), nullable=True)
    summary_metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    provenance: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ScheduleLifecycleEvent(Base):
    __tablename__ = "schedule_lifecycle_events"
    __table_args__ = (
        Index("ix_schedule_lifecycle_events_version_id", "schedule_version_id", "id"),
        CheckConstraint(
            "(source = 'manual' AND action IN ('archive', 'restore') AND retention_cutoff IS NULL)"
            " OR (source = 'retention' AND action = 'archive' AND retention_cutoff IS NOT NULL)"
            " OR (source = 'expiration' AND action = 'expire' AND retention_cutoff IS NOT NULL AND actor_id IS NOT NULL)",
            name="ck_schedule_lifecycle_events_action_source",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_version_id: Mapped[str] = mapped_column(String(80))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    action: Mapped[str] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[str | None] = mapped_column(String(64))
    retention_cutoff: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RuntimeArchive(Base):
    """The backend code and versions behind one runtime fingerprint, kept for verified replay."""
    __tablename__ = "runtime_archives"

    runtime: Mapped[str] = mapped_column(String(80), primary_key=True)
    archive_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    python: Mapped[str] = mapped_column(String(32))
    ortools: Mapped[str] = mapped_column(String(32))
    system: Mapped[str] = mapped_column(String(32))
    machine: Mapped[str] = mapped_column(String(32))
    # File name to SHA-256 of its content in runtime_source_files.
    files: Mapped[dict] = mapped_column(JSON)


class RuntimeSourceFile(Base):
    """One source file's content, stored once however many runtimes share it."""
    __tablename__ = "runtime_source_files"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[str] = mapped_column(Text)


class PlanDecision(Base):
    """A planner's recorded decision about a proposed plan, with the reason."""
    __tablename__ = "plan_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('accepted', 'rejected', 'needs_changes')", name="ck_plan_decision_kind"),
        Index("ix_plan_decision_schedule", "schedule_version_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_version_id: Mapped[str] = mapped_column(ForeignKey("schedule_versions.id", ondelete="RESTRICT"))
    decision: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(500))
    actor: Mapped[str] = mapped_column(String(64))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ScheduledOperation(Base):
    __tablename__ = "scheduled_operations"
    __table_args__ = (
        Index("ix_scheduled_operations_version", "schedule_version_id"),
        Index("ix_scheduled_operations_work_order", "work_order_id"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    schedule_version_id: Mapped[str] = mapped_column(ForeignKey("schedule_versions.id", ondelete="CASCADE"), index=True)
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="CASCADE"), index=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey("resources.id", ondelete="RESTRICT"), index=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    start_hour: Mapped[float] = mapped_column(Float)
    end_hour: Mapped[float] = mapped_column(Float)
    batch_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    is_late: Mapped[bool] = mapped_column(Boolean, default=False)
    delay_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScheduleDispatch(Base):
    __tablename__ = "schedule_dispatches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    schedule_version_id: Mapped[str] = mapped_column(
        ForeignKey("schedule_versions.id", ondelete="RESTRICT"), unique=True,
    )
    source: Mapped[str] = mapped_column(String(80))
    actor_id: Mapped[str] = mapped_column(String(64))
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planning_origin: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    manifest: Mapped[dict] = mapped_column(JSON)
    # len(manifest["operations"]), kept apart so a list need not read the files. NULL: not stored, count the file.
    operation_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ScheduleExecutionEvent(Base):
    __tablename__ = "schedule_execution_events"
    __table_args__ = (
        UniqueConstraint("dispatch_id", "event_id", name="uq_schedule_execution_dispatch_event"),
        Index("ix_schedule_execution_operation", "dispatch_id", "operation_id", "id"),
        CheckConstraint(
            "status IN ('IN_PROGRESS', 'COMPLETED', 'CANCELED')", name="ck_schedule_execution_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dispatch_id: Mapped[int] = mapped_column(ForeignKey("schedule_dispatches.id", ondelete="RESTRICT"))
    event_id: Mapped[str] = mapped_column(String(120))
    operation_id: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PublishedSchedule(Base):
    __tablename__ = "published_schedules"
    __table_args__ = (
        UniqueConstraint("input_snapshot_id", "source_system", "source_revision",
                         name="uq_published_schedules_source"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    input_snapshot_id: Mapped[str] = mapped_column(String(71), index=True)
    source_system: Mapped[str] = mapped_column(String(100))
    source_revision: Mapped[str] = mapped_column(String(160))
    planning_origin: Mapped[str] = mapped_column(String(40))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    operations: Mapped[list[dict]] = mapped_column(JSON)


class SolveRequest(Base):
    """Retry receipt committed in the same transaction as both schedule versions."""

    __tablename__ = "solve_requests"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
class ProductionEvent(Base):
    """Append-only normalized execution evidence received from an ERP/MES adapter."""

    __tablename__ = "production_events"
    __table_args__ = (
        UniqueConstraint("source", "external_event_id", name="uq_production_event_source_external_id"),
        Index("ix_production_events_work_order_time", "work_order_id", "event_at"),
    )

    id: Mapped[str] = mapped_column(String(80), primary_key=True, default=new_id)
    source: Mapped[str] = mapped_column(String(80))
    external_event_id: Mapped[str] = mapped_column(String(128))
    payload_hash: Mapped[str] = mapped_column(String(64))
    work_order_id: Mapped[str] = mapped_column(ForeignKey("work_orders.id", ondelete="CASCADE"), index=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    resource_id: Mapped[str | None] = mapped_column(ForeignKey("resources.id", ondelete="SET NULL"), nullable=True)
    lot_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    batch_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    readings: Mapped[list[dict]] = mapped_column(JSON, default=list)
