"""Read-only planner exception inbox: every item that needs a human decision, in priority order.

The inbox only reads records the application already stores. It never changes data, never
decides anything for the planner and never adds numbers the stored records do not contain.

Item kinds and severity (one place, so the rules stay easy to audit):

``resource_down``
    A resource whose catalog status is DOWN. Severity: high.
``quality_hold``
    An order whose status is QUALITY_HOLD, except one with an approved cross-plant transfer
    that is still waiting for its receipt (that order is reported as
    ``transfer_awaiting_receipt``). Age is measured from ``quality_hold_since`` when recorded.
    Severity: high if the order is also past due, otherwise medium.
``late_risk``
    An open order (not COMPLETED, CANCELLED or QUALITY_HOLD) that is past due or flagged
    LATE_RISK in the work-order data. "Past due" means ``due_date_hours < 0``: due hours are
    measured from model hour zero, the planning origin where the model clock starts, so a
    negative value is already behind it. Severity: high if past due; medium if flagged
    LATE_RISK with priority 4 or 5 (the higher the number, the higher the priority);
    otherwise low. Age is the hours past due, or the recorded WIP age for a flag alone.
``stale_data``
    Resources whose recurring shift calendar ended before the current time
    (``calendar_coverage.coverage_end`` in the past). The application defines no age
    threshold for ERP imports (a receipt time does not establish the age of the source data),
    so imports are not judged. Severity: medium. Age is the hours since coverage ended.
``transfer_awaiting_receipt``
    An approved cross-plant quality transfer with no recorded receipt for an open order.
    Severity: high if the order is past due, otherwise medium. Age is the hours since approval.

Items sort by severity (high, medium, low), then by age (oldest first, items without a known
age last), then by due hour (soonest first), then by id, and the response lists at most ``MAX_ITEMS``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import factory_import
from database import get_session
from domain import INSPECTION_STAGE, TERMINAL_ORDER_STATUSES
from models import QualityRelease, Resource, WorkOrder, open_work_orders
from observed_time import in_utc

router = APIRouter()

MAX_ITEMS = 200
Kind = Literal["resource_down", "quality_hold", "late_risk", "stale_data", "transfer_awaiting_receipt"]
Severity = Literal["high", "medium", "low"]
SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2}
HIGH_PRIORITY = 4


class ExceptionAction(BaseModel):
    label: str
    # Null when the next step happens outside IndoFlow.
    target: str | None


class ExceptionItem(BaseModel):
    id: str
    kind: Kind
    severity: Severity
    title: str
    detail: str
    subject_id: str | None = None
    # Hours the condition is known to have lasted; null when the records give no start time.
    age_hours: float | None = None
    # Set for order items, so a planner can weigh them without opening each one.
    due_date_hours: float | None = None
    priority: int | None = None
    quantity: int | None = None
    action: ExceptionAction


class ExceptionsResponse(BaseModel):
    items: list[ExceptionItem]
    total: int
    counts_by_kind: dict[str, int]
    dataset_type: str
    generated_at: str


def _hours_since(start: datetime | None, now: datetime) -> float | None:
    if start is None:
        return None
    return round(max(0.0, (now - in_utc(start)).total_seconds() / 3600), 1)


def _past_due(order: WorkOrder) -> bool:
    return order.due_date_hours < 0


def _hours(value: float) -> str:
    return f"{value:,.1f}".rstrip("0").rstrip(".")


def _order_label(order: WorkOrder) -> str:
    return f"{order.wo_number} at {order.current_stage}" + (f" ({order.plant})" if order.plant else "")


def _resource_items(resources: list[Resource], now: datetime) -> list[ExceptionItem]:
    items = []
    for resource in resources:
        if resource.status == "DOWN":
            items.append(ExceptionItem(
                id=f"resource_down:{resource.id}", kind="resource_down", severity="high",
                title=f"{resource.name} is down", subject_id=resource.id,
                detail=f"{resource.name} at {resource.plant} ({resource.stage}) is marked down in the resource "
                       "catalog. The records do not say when it went down.",
                action=ExceptionAction(label="Review the flow board", target="#board"),
            ))
    ended: dict[str, list[Resource]] = {}
    for resource in resources:
        coverage_end = (resource.calendar_coverage or {}).get("coverage_end")
        if not isinstance(coverage_end, str):
            continue
        try:
            end = datetime.fromisoformat(coverage_end)
        except ValueError:
            continue
        if end.tzinfo is not None and end <= now:
            ended.setdefault(coverage_end, []).append(resource)
    for coverage_end, group in ended.items():
        count = len(group)
        items.append(ExceptionItem(
            id=f"stale_data:calendar:{coverage_end}", kind="stale_data", severity="medium",
            title="Shift calendar coverage has ended", subject_id=None,
            age_hours=_hours_since(datetime.fromisoformat(coverage_end), now),
            detail=f"The recurring shift calendar for {count} {'resource' if count == 1 else 'resources'} ended at "
                   f"{coverage_end}. Schedules that extend past it are rejected until the calendar is extended.",
            action=ExceptionAction(label="Open data intake", target="/admin#admin-intake"),
        ))
    return items


def _order_items(
    orders: list[WorkOrder], awaiting: dict[str, QualityRelease], now: datetime,
) -> list[ExceptionItem]:
    items = []
    for order in orders:
        status = order.status.upper()
        if status in TERMINAL_ORDER_STATUSES:
            continue
        overdue = _past_due(order)
        facts = {
            "due_date_hours": order.due_date_hours, "priority": order.priority, "quantity": order.quantity,
        }
        due_note = f" It is {_hours(-order.due_date_hours)} h past due." if overdue else ""
        release = awaiting.get(order.id)
        if release is not None:
            transfer = release.transfer or {}
            items.append(ExceptionItem(
                id=f"transfer_awaiting_receipt:{order.id}", kind="transfer_awaiting_receipt",
                severity="high" if overdue else "medium", subject_id=order.id,
                title=f"{order.wo_number} awaits transfer receipt",
                age_hours=_hours_since(release.released_at, now),
                detail=f"Quality approved moving {order.wo_number} from {transfer.get('origin_plant')} to "
                       f"{transfer.get('destination_plant')} ({transfer.get('destination_stage')}), and no arrival "
                       f"receipt is recorded. The order stays on hold until a named administrator records it.{due_note}",
                action=ExceptionAction(label="Open quality inspections", target="/admin#admin-floor"), **facts,
            ))
        elif status == "QUALITY_HOLD":
            since = order.quality_hold_since
            # Only a timestamped hold at Quality Inspection can be inspected here.
            action = (
                ExceptionAction(label="Open quality inspections", target="/admin#admin-floor")
                if since and order.current_stage == INSPECTION_STAGE
                else ExceptionAction(label="Resolve the hold in your quality system or ERP", target=None)
            )
            held = f"has been on quality hold since {in_utc(since).isoformat()}" if since else "is on quality hold; the hold start is not recorded"
            items.append(ExceptionItem(
                id=f"quality_hold:{order.id}", kind="quality_hold",
                severity="high" if overdue else "medium", subject_id=order.id,
                title=f"{order.wo_number} is on quality hold", age_hours=_hours_since(since, now),
                detail=f"{_order_label(order)} {held}.{due_note}",
                action=action, **facts,
            ))
        elif overdue or status == "LATE_RISK":
            if overdue:
                severity: Severity = "high"
                age = round(-order.due_date_hours, 1)
                reason = f"is {_hours(-order.due_date_hours)} h past due on the model clock"
            else:
                severity = "medium" if order.priority >= HIGH_PRIORITY else "low"
                age = round(order.wip_age_hours, 1)
                reason = "is flagged as a late risk in the order data"
            items.append(ExceptionItem(
                id=f"late_risk:{order.id}", kind="late_risk", severity=severity, subject_id=order.id,
                title=f"{order.wo_number} is late or at risk", age_hours=age,
                detail=f"{_order_label(order)} {reason}. Priority {order.priority}; order age "
                       f"{_hours(order.wip_age_hours)} h.",
                action=ExceptionAction(label="Review in the schedule optimizer", target="#optimizer"), **facts,
            ))
    return items


def _sort_key(item: ExceptionItem) -> tuple[int, float, float, str]:
    age = item.age_hours
    return SEVERITY_RANK[item.severity], -age if age is not None else float("inf"), (
        item.due_date_hours if item.due_date_hours is not None else float("inf")
    ), item.id


async def build_exceptions(
    session: AsyncSession, resources: list[Resource], orders: list[WorkOrder], now: datetime | None = None,
    *, dataset_type: str | None = None,
) -> ExceptionsResponse:
    """Build the inbox from records the caller has read; their order does not matter."""
    now = now or datetime.now(timezone.utc)
    releases = (await session.scalars(select(QualityRelease).where(
        QualityRelease.resulting_status == "AWAITING_TRANSFER",
    ))).all()
    awaiting = {
        release.order_id: release for release in releases
        if release.transfer and release.transfer.get("receipt") is None
    }
    items = sorted([*_resource_items(resources, now), *_order_items(orders, awaiting, now)], key=_sort_key)
    counts: dict[str, int] = {}
    for item in items:
        counts[item.kind] = counts.get(item.kind, 0) + 1
    if dataset_type is None:
        dataset_type = (await factory_import.dataset_metadata(session))["dataset_type"]
    return ExceptionsResponse(
        items=items[:MAX_ITEMS], total=len(items), counts_by_kind=counts, dataset_type=dataset_type,
        generated_at=now.isoformat(),
    )


@router.get("/api/exceptions", response_model=ExceptionsResponse)
async def exceptions(session: AsyncSession = Depends(get_session)) -> ExceptionsResponse:
    await factory_import.snapshot_factory(session)
    resources = list((await session.scalars(select(Resource))).all())
    orders = list((await session.scalars(open_work_orders())).all())
    return await build_exceptions(session, resources, orders)
