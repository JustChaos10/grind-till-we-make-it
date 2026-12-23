"""Read-only explanations and drill-down for persisted factory data."""
from collections import defaultdict
import csv
from datetime import datetime, timezone
import hashlib
from io import StringIO
import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from database import get_session
from domain import default_route
from models import FactorySnapshot, Part, QualityRelease, Resource, ScheduleVersion, ScheduledOperation, WorkOrder

router = APIRouter()


REPLAY_SNAPSHOT_VERSION = 1


def _jsonable(value):
    # Replaced split lots keep the time they were superseded; None stays None so existing fingerprints hold.
    return value.isoformat() if isinstance(value, datetime) else value


def factory_snapshot_payload(resources, parts, orders):
    def records(items):
        return [
            {column.key: _jsonable(getattr(item, column.key)) for column in item.__table__.columns
             if column.key not in {'queue_entered_at', 'quality_hold_since'}
             and (column.key not in {'calendar_coverage', 'source_order_number', 'stage_transfers',
                                     'continuous_feed_mins', 'debinding_recipe_id'}
                  or getattr(item, column.key) is not None)}
            for item in items
        ]

    return {'resources': records(resources), 'parts': records(parts), 'orders': records(orders)}


def snapshot_fingerprint(snapshot):
    payload = {key: sorted(rows, key=lambda row: row['id']) for key, rows in snapshot.items()}
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return 'sha256:' + hashlib.sha256(encoded).hexdigest()


def factory_fingerprint(resources, parts, orders):
    """Hash the loaded scheduling inputs, including IDs."""
    return snapshot_fingerprint(factory_snapshot_payload(resources, parts, orders))


async def save_replay_snapshot(session, snapshot_id, payload):
    insert = postgres_insert if session.get_bind().dialect.name == 'postgresql' else sqlite_insert
    statement = insert(FactorySnapshot).values(
        id=snapshot_id, schema_version=REPLAY_SNAPSHOT_VERSION, payload=payload,
    ).on_conflict_do_nothing(index_elements=[FactorySnapshot.id])
    await session.execute(statement)


async def load_replay_snapshot(session, snapshot_id, version):
    snapshot = await session.get(FactorySnapshot, snapshot_id)
    if snapshot is None or snapshot.schema_version != version or version != REPLAY_SNAPSHOT_VERSION:
        raise HTTPException(409, 'The original factory snapshot is missing or uses an unsupported version')
    try:
        payload = snapshot.payload
        if snapshot_fingerprint(payload) != snapshot_id:
            raise ValueError('Snapshot fingerprint mismatch')
        return (
            [Resource(**row) for row in payload['resources']],
            [Part(**row) for row in payload['parts']],
            [WorkOrder(**row) for row in payload['orders']],
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, 'The original factory snapshot failed its integrity check') from exc


@router.get('/api/provenance/metrics')
async def metric_definitions():
    return {
        'metric_definition_version': 'schedule-metrics-v1',
        'time_origin': 'All hours count from the start of the plan, hour 0. Plans that use recurring machine calendars also record that start as a UTC time.',
        'population': 'Orders with at least one planned step. An order is complete when its last planned step ends.',
        'definitions': {
            'late_orders': 'Number of planned orders whose last step ends after the order is due.',
            'avg_wip_age_hours': 'Average over planned orders of the recorded work-in-progress age plus the planned completion hour, in hours. Zero when no orders are planned.',
            'throughput': 'Number of planned orders whose last step ends by hour 168 (seven days).',
            'furnace_batch_efficiency_pct': 'Quantity in batch sintering runs as a percentage of the total rated capacity of those runs. Zero when there are no batch runs.',
            'furnace_runs': 'Number of batch sintering runs. Lots that share a run count once.',
            'weighted_tardiness_hours': 'For each late order, the hours past due multiplied by its priority (1 to 5), then added up.',
            'makespan_hours': 'Hour at which the last planned step ends.',
            'resource_busy_hours': 'Total planned running time for each machine, in hours. A shared sintering run counts once. This is not utilization.',
        },
        'comparison': 'The optimizer compares a calculated starting plan with an optimized plan built from the same factory records. A scenario is compared with a reference plan calculated at the same time.',
    }


@router.get('/api/work-orders')
async def work_order_list(
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    query: str = Query('', max_length=128), session: AsyncSession = Depends(get_session),
):
    selection = select(WorkOrder, Part).join(Part, WorkOrder.part_id == Part.id)
    term = query.strip()
    if term:
        selection = selection.where(or_(
            WorkOrder.wo_number.icontains(term, autoescape=True),
            WorkOrder.source_order_number.icontains(term, autoescape=True),
            Part.sku_code.icontains(term, autoescape=True),
        ))
    total = await session.scalar(select(func.count()).select_from(selection.subquery()))
    events = aliased(QualityRelease)
    latest_batch = (
        select(events.import_batch_id).where(events.order_id == WorkOrder.id)
        .order_by(events.released_at.desc(), events.import_batch_id.desc()).limit(1)
        .correlate(WorkOrder).scalar_subquery()
    )
    selection = selection.add_columns(QualityRelease).outerjoin(
        QualityRelease,
        (QualityRelease.order_id == WorkOrder.id) & (QualityRelease.import_batch_id == latest_batch),
    )
    rows = (await session.execute(
        selection.order_by(WorkOrder.wo_number, WorkOrder.id).offset(offset).limit(limit),
    )).all()
    items = []
    for order, part, release in rows:
        route = part.process_route if part.process_route is not None else list(default_route(part.requires_machining))
        items.append({
            'id': order.id, 'wo_number': order.wo_number, 'part_id': order.part_id,
            'source_order_number': order.source_order_number,
            'sku_code': part.sku_code, 'plant': order.plant, 'quantity': order.quantity,
            'status': order.status, 'current_stage': order.current_stage, 'route_stages': route,
            'stage_transfers': order.stage_transfers,
            'due_date_hours': order.due_date_hours, 'wip_age_hours': order.wip_age_hours,
            'queue_entered_at': utc_timestamp(order.queue_entered_at) if order.queue_entered_at else None,
            'latest_quality_release': {
                'code': release.code, 'released_at': utc_timestamp(release.released_at),
                'resulting_status': release.resulting_status, 'import_batch_id': release.import_batch_id,
            } if release else None,
        })
    return {'items': items, 'total': total, 'offset': offset, 'limit': limit,
            'included_statuses': 'all', 'time_origin': 'Due hours are relative to the model planning origin. Observed queue-entry timestamps use UTC.'}


def utc_timestamp(value: datetime) -> str:
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)).isoformat()


def _version(version):
    provenance = version.provenance
    if provenance and provenance.get('replay_snapshot_version'):
        note = 'Original scheduling inputs are retained for this scenario.'
    elif provenance:
        note = 'This run records an input fingerprint.'
    else:
        note = 'Input fingerprint and solver configuration were not persisted for this run.'
    return {'id': version.id, 'created_at': utc_timestamp(version.created_at), 'mode': version.mode,
            'archived_at': utc_timestamp(version.archived_at) if version.archived_at else None,
            'metrics': version.summary_metrics, 'input_snapshot_id': provenance.get('input_snapshot_id') if provenance else None,
            'provenance': provenance,
            'provenance_note': note}


@router.get('/api/schedules')
async def schedule_history(
    offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200),
    status: Literal['active', 'archived', 'all'] = 'all',
    session: AsyncSession = Depends(get_session),
):
    selection = select(ScheduleVersion)
    if status == 'active':
        selection = selection.where(ScheduleVersion.archived_at.is_(None))
    elif status == 'archived':
        selection = selection.where(ScheduleVersion.archived_at.is_not(None))
    total = await session.scalar(select(func.count()).select_from(selection.subquery()))
    ordered = selection.order_by(ScheduleVersion.created_at.desc(), ScheduleVersion.id.desc())
    versions = (await session.scalars(ordered.offset(offset).limit(limit))).all()
    return {'items': [_version(v) for v in versions], 'total': total, 'offset': offset, 'limit': limit,
            'status': status,
            'retention': 'No automatic retention policy; deleting or reseeding factory records may remove schedule data.'}


@router.get('/api/schedules/{schedule_id}')
async def schedule_detail(schedule_id: str, session: AsyncSession = Depends(get_session)):
    version = await _get_schedule(session, schedule_id)
    rows = (await session.scalars(_schedule_operations(schedule_id))).all()
    numbers = await _order_numbers(session, select(ScheduledOperation.work_order_id).where(
        ScheduledOperation.schedule_version_id == schedule_id,
    ))
    previous = {}
    return {**_version(version),
            'operations': [{**_operation(op, previous), 'wo_number': numbers.get(op.work_order_id)} for op in rows],
            'time_origin': 'Model planning origin, hour 0; waits are modeled gaps from hour 0 or the previous operation, not observed queue times.'}


async def _order_numbers(session, order_ids):
    """Name the orders of a saved plan, including those that have since closed. A removed order has no name."""
    rows = await session.execute(select(WorkOrder.id, WorkOrder.wo_number).where(WorkOrder.id.in_(order_ids)))
    return {order_id: number for order_id, number in rows}


async def _get_schedule(session, schedule_id):
    version = await session.get(ScheduleVersion, schedule_id)
    if version is None:
        raise HTTPException(status_code=404, detail='Schedule not found')
    return version


def _schedule_operations(schedule_id):
    op = ScheduledOperation
    return select(op).where(op.schedule_version_id == schedule_id).order_by(
        op.work_order_id, op.start_hour, op.end_hour, op.id,
    )


def _operation(op, previous):
    prior = previous.get(op.work_order_id, 0.0)
    previous[op.work_order_id] = max(prior, op.end_hour)
    return {'id': op.id, 'work_order_id': op.work_order_id, 'resource_id': op.resource_id,
            'stage': op.stage, 'start_hour': op.start_hour, 'end_hour': op.end_hour,
            'batch_id': op.batch_id, 'is_late': op.is_late, 'delay_reason': op.delay_reason,
            'modeled_wait_hours': round(max(0.0, op.start_hour - prior), 2)}


@router.get('/api/schedules/{schedule_id}/compare')
async def compare_saved_schedules(
    schedule_id: str,
    reference_id: str = Query(min_length=1, max_length=128),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
):
    if schedule_id == reference_id:
        raise HTTPException(status_code=422, detail='Choose two different saved schedules.')
    selected = _version(await _get_schedule(session, schedule_id))
    reference = _version(await _get_schedule(session, reference_id))
    fingerprint = selected['input_snapshot_id'] or ''
    time_origin = (selected['provenance'] or {}).get('time_origin')
    comparable = (
        isinstance(fingerprint, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', fingerprint) is not None
        and fingerprint == reference['input_snapshot_id']
        and time_origin == 'planning_snapshot_relative_hours'
        and time_origin == (reference['provenance'] or {}).get('time_origin')
    )
    stages = {schedule_id: defaultdict(dict), reference_id: defaultdict(dict)}
    op = ScheduledOperation
    rows = await session.execute(
        select(op.schedule_version_id, op.work_order_id, op.stage, func.count(), func.max(op.end_hour))
        .where(op.schedule_version_id.in_(stages))
        .group_by(op.schedule_version_id, op.work_order_id, op.stage)
    )
    for version_id, order_id, stage, count, end in rows:
        stages[version_id][order_id][stage] = (count, end)
    selected_orders, reference_orders = stages[schedule_id], stages[reference_id]
    counts = dict(selected_only=0, reference_only=0, stages_differ=0, matched_stages=0)
    orders = sorted(selected_orders.keys() | reference_orders.keys())
    numbers = await _order_numbers(session, orders[offset:offset + limit])
    items = []
    for index, order_id in enumerate(orders):
        selected_stages = selected_orders.get(order_id, {})
        reference_stages = reference_orders.get(order_id, {})
        if not reference_stages:
            coverage = 'selected_only'
        elif not selected_stages:
            coverage = 'reference_only'
        elif ({stage: count for stage, (count, _) in selected_stages.items()}
              != {stage: count for stage, (count, _) in reference_stages.items()}):
            coverage = 'stages_differ'
        else:
            coverage = 'matched_stages'
        counts[coverage] += 1
        if offset <= index < offset + limit:
            selected_end = max((end for _, end in selected_stages.values()), default=None)
            reference_end = max((end for _, end in reference_stages.values()), default=None)
            items.append({'work_order_id': order_id, 'wo_number': numbers.get(order_id), 'coverage': coverage,
                          'selected_end_hour': selected_end, 'reference_end_hour': reference_end,
                          'completion_delta_hours': round(selected_end - reference_end, 4)
                          if comparable and coverage == 'matched_stages' else None})
    return {'selected': selected, 'reference': reference, 'comparable': comparable,
            'coverage': counts, 'items': items, 'total': len(orders), 'offset': offset, 'limit': limit}


def _spreadsheet_cell(value):
    if isinstance(value, str) and (value.startswith(('\t', '\r', '\n'))
                                  or value.lstrip().startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠'))):
        return "'" + value
    return value


@router.get('/api/schedules/{schedule_id}/operations.csv')
async def export_schedule_operations(schedule_id: str, session: AsyncSession = Depends(get_session)):
    version = _version(await _get_schedule(session, schedule_id))
    prefix = ['schedule_id', 'created_at', 'mode', 'input_snapshot_id', 'time_origin']
    time_origin = (version['provenance'] or {}).get('time_origin')
    metadata = [version['id'], version['created_at'], version['mode'], version['input_snapshot_id'], time_origin]
    fields = ['id', 'work_order_id', 'resource_id', 'stage', 'start_hour', 'end_hour',
              'batch_id', 'is_late', 'delay_reason', 'modeled_wait_hours']

    async def lines():
        output = StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(prefix + fields)
        yield output.getvalue()
        previous = {}
        operations = await session.stream_scalars(_schedule_operations(schedule_id))
        async for batch in operations.partitions(500):
            output.seek(0)
            output.truncate()
            for operation in batch:
                row = _operation(operation, previous)
                values = metadata + [row[field] for field in fields]
                writer.writerow(_spreadsheet_cell(value) for value in values)
            yield output.getvalue()

    safe_id = re.sub(r'[^a-zA-Z0-9_-]', '_', schedule_id)[:128]
    return StreamingResponse(lines(), media_type='text/csv', headers={
        'Content-Disposition': f'attachment; filename="indoflow-schedule-{safe_id}.csv"',
        'Cache-Control': 'no-store',
    })
