"""Read-only explanations and drill-down for persisted factory data."""
from datetime import timezone
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_session
from domain import STAGES
from models import Part, ScheduleVersion, ScheduledOperation, WorkOrder

router = APIRouter()


def factory_fingerprint(resources, parts, orders):
    """Hash the loaded model values, including IDs, without storing plant data."""
    def records(items):
        return sorted(({column.key: getattr(item, column.key) for column in item.__table__.columns}
                       for item in items), key=lambda item: item['id'])

    payload = {'resources': records(resources), 'parts': records(parts), 'orders': records(orders)}
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    return 'sha256:' + hashlib.sha256(encoded).hexdigest()


@router.get('/api/provenance/metrics')
async def metric_definitions():
    return {
        'metric_definition_version': 'schedule-metrics-v1',
        'time_origin': 'Model planning origin, hour 0; no calendar timestamp is stored.',
        'population': 'Orders with at least one modeled operation; completion is the last operation end.',
        'definitions': {
            'late_orders': 'Count of modeled orders whose last operation ends after their due hour.',
            'avg_wip_age_hours': 'Mean of recorded WIP age plus modeled completion hour, in hours; zero for no modeled orders.',
            'throughput': 'Count of modeled orders whose last operation ends by hour 168.',
            'furnace_batch_efficiency_pct': '100 times total order quantity in sintering runs divided by the sum of rated furnace capacity for those runs; zero with no furnace runs.',
            'resource_busy_hours': 'Sum of modeled operation durations per resource; each sintering batch is counted once. This is not utilization.',
        },
        'comparison': 'Optimization compares a modeled baseline with a modeled optimized schedule using the same loaded factory inputs; scenario comparison uses a newly modeled reference and scenario.',
    }


@router.get('/api/work-orders')
async def work_order_list(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200), session: AsyncSession = Depends(get_session)):
    total = await session.scalar(select(func.count()).select_from(WorkOrder))
    rows = (await session.execute(select(WorkOrder, Part).join(Part, WorkOrder.part_id == Part.id).order_by(WorkOrder.wo_number, WorkOrder.id).offset(offset).limit(limit))).all()
    items = []
    for order, part in rows:
        route = part.process_route if part.process_route is not None else [stage for stage in STAGES if part.requires_machining or stage != 'CNC Machining']
        items.append({
            'id': order.id, 'wo_number': order.wo_number, 'part_id': order.part_id,
            'sku_code': part.sku_code, 'plant': order.plant, 'quantity': order.quantity,
            'status': order.status, 'current_stage': order.current_stage, 'route_stages': route,
            'due_date_hours': order.due_date_hours, 'wip_age_hours': order.wip_age_hours,
            'queue_entered_at': None,
        })
    return {'items': items, 'total': total, 'offset': offset, 'limit': limit,
            'included_statuses': 'all', 'time_origin': 'Due hours are relative to the model planning origin; queue-entry timestamps are not stored.'}


def _version(version):
    created = version.created_at
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    provenance = version.provenance
    return {'id': version.id, 'created_at': created.isoformat(), 'mode': version.mode,
            'metrics': version.summary_metrics, 'input_snapshot_id': provenance.get('input_snapshot_id') if provenance else None,
            'provenance': provenance,
            'provenance_note': 'Fingerprint identifies loaded values, not a retained input snapshot.' if provenance else 'Input fingerprint and solver configuration were not persisted for this run.'}


@router.get('/api/schedules')
async def schedule_history(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200), session: AsyncSession = Depends(get_session)):
    total = await session.scalar(select(func.count()).select_from(ScheduleVersion))
    versions = (await session.scalars(select(ScheduleVersion).order_by(ScheduleVersion.created_at.desc(), ScheduleVersion.id.desc()).offset(offset).limit(limit))).all()
    return {'items': [_version(v) for v in versions], 'total': total, 'offset': offset, 'limit': limit,
            'retention': 'No automatic retention policy; deleting or reseeding factory records may remove schedule data.'}


@router.get('/api/schedules/{schedule_id}')
async def schedule_detail(schedule_id: str, session: AsyncSession = Depends(get_session)):
    version = await session.get(ScheduleVersion, schedule_id)
    if version is None:
        raise HTTPException(status_code=404, detail='Schedule not found')
    rows = (await session.scalars(select(ScheduledOperation).where(ScheduledOperation.schedule_version_id == schedule_id).order_by(ScheduledOperation.work_order_id, ScheduledOperation.start_hour, ScheduledOperation.end_hour, ScheduledOperation.id))).all()
    previous = {}
    operations = []
    for op in rows:
        prior = previous.get(op.work_order_id, 0.0)
        operations.append({'id': op.id, 'work_order_id': op.work_order_id, 'resource_id': op.resource_id,
                           'stage': op.stage, 'start_hour': op.start_hour, 'end_hour': op.end_hour,
                           'batch_id': op.batch_id, 'is_late': op.is_late, 'delay_reason': op.delay_reason,
                           'modeled_wait_hours': round(max(0.0, op.start_hour - prior), 2)})
        previous[op.work_order_id] = max(prior, op.end_hour)
    return {**_version(version), 'operations': operations,
            'time_origin': 'Model planning origin, hour 0; waits are modeled gaps from hour 0 or the previous operation, not observed queue times.'}
