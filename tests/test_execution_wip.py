"""Execution receipts become work-in-progress updates only after a named administrator confirms them."""

import asyncio
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import sqlite3
from dataclasses import replace

import pytest

import baseline
import solver
from domain import DEFAULT_PLANNING_GRID
from tests.test_seed_profiles import _compact_specs
from transport_capacity import configured_transport_capacity, plan_capacity, scheduled_trips
from validator import ScheduleValidationError, validate_schedule_rows

ADMIN = {'Authorization': 'Bearer ' + 'a' * 64}
INTEGRATION = {'Authorization': 'Bearer ' + 'b' * 64}
WIP = '/api/admin/execution-wip'


def released_schedule(client, monkeypatch, tmp_path, origin='2026-12-03T08:00:00-06:00', profile='standard'):
    assert client.post('/api/seed', params={'profile': profile}).status_code == 200
    optimized = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert optimized.status_code == 200, optimized.text
    path = tmp_path / 'admins.json'
    path.write_text(json.dumps({'alice': sha256(('a' * 64).encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(path))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'legacy-token')
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'test-mes')
    monkeypatch.setenv('INDOFLOW_DISPATCH_TOKEN', 'b' * 64)
    released = client.post('/api/admin/schedule-dispatch', headers=ADMIN, json={
        'schedule_version_id': optimized.json()['comparison']['optimized']['schedule_version_id'],
        'planning_origin': origin,
    })
    assert released.status_code == 200, released.text
    dispatch_id = released.json()['id']
    manifest = client.get('/api/integration/schedule-dispatch', params={'dispatch_id': dispatch_id},
                          headers=INTEGRATION).json()
    return dispatch_id, manifest['operations']


def receipt(client, dispatch_id, operation, status, event_id):
    response = client.post('/api/integration/schedule-execution', headers=INTEGRATION, json={
        'dispatch_id': dispatch_id, 'event_id': event_id, 'operation_id': operation['id'],
        'status': status, 'occurred_at': datetime.now(timezone.utc).isoformat(),
    })
    assert response.status_code == 200, response.text


def order_state(client, order_id):
    with sqlite3.connect(client.app.state.database_path) as database:
        return database.execute(
            'SELECT status, current_stage, locked_resource_id, locked_until_hour, queue_entered_at '
            'FROM work_orders WHERE id = ?', (order_id,),
        ).fetchone()


def route_of(operations, order_id):
    return sorted((op for op in operations if op['work_order_id'] == order_id), key=lambda op: op['start_hour'])


def test_receipts_become_wip_only_after_a_confirmed_preview(client, monkeypatch, tmp_path):
    # Released now, so a factory without a calendar has no elapsed time to take off the locks.
    dispatch_id, operations = released_schedule(
        client, monkeypatch, tmp_path, origin=datetime.now(timezone.utc).isoformat(),
    )
    multi = next(order for order in {op['work_order_id'] for op in operations} if len(route_of(operations, order)) >= 2)
    first, second = route_of(operations, multi)[:2]
    before = order_state(client, multi)

    empty = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    assert empty['changes'] == [] and empty['applied'] is False
    assert client.post(WIP, json={'dispatch_id': dispatch_id, 'preview_token': empty['preview_token']},
                       headers=ADMIN).status_code == 409

    receipt(client, dispatch_id, first, 'IN_PROGRESS', 'first-started')
    started = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    change, = started['changes']
    assert change['after']['status'] == 'IN_PROGRESS' and change['after']['current_stage'] == first['stage']
    assert change['after']['locked_resource_id'] == first['resource_id']
    assert change['after']['locked_until_hour'] == first['end_hour']
    assert order_state(client, multi) == before, 'a preview never writes'

    receipt(client, dispatch_id, first, 'COMPLETED', 'first-done')
    stale = client.post(WIP, json={'dispatch_id': dispatch_id, 'preview_token': started['preview_token']},
                        headers=ADMIN)
    assert stale.status_code == 409 and 'Preview the update again' in stale.json()['detail']

    preview = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    change, = preview['changes']
    assert change['receipt_status'] == 'COMPLETED' and change['event_id'] == 'first-done'
    assert change['after']['status'] == 'QUEUED' and change['after']['current_stage'] == second['stage']
    assert change['after']['locked_resource_id'] is None and change['after']['queue_entered_at']
    request = {'dispatch_id': dispatch_id, 'preview_token': preview['preview_token']}
    assert client.post(WIP, json=request, headers={'Authorization': 'Bearer legacy-token'}).status_code == 403
    applied = client.post(WIP, json=request, headers=ADMIN)
    assert applied.status_code == 200, applied.text
    assert applied.json()['applied'] is True and applied.json()['actor_id'] == 'alice'
    status, stage, lock, until, entered = order_state(client, multi)
    assert (status, stage, lock, until) == ('QUEUED', second['stage'], None, 0.0) and entered
    assert client.post(WIP, json=request, headers=ADMIN).json()['actor_id'] == 'alice', 'repeating is idempotent'
    assert client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()['unchanged'] == [
        change['wo_number'],
    ]
    with sqlite3.connect(client.app.state.database_path) as database:
        audit = database.execute(
            "SELECT actor_id, subject_id FROM factory_master_changes WHERE kind = 'execution_wip'").fetchall()
    assert audit == [('alice', f'dispatch-{dispatch_id}')]

    # The reviewed plan still schedules and validates with the new state.
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'p' * 40)
    replanned = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1},
                            headers={'Authorization': 'Bearer ' + 'p' * 40})
    assert replanned.status_code == 200, replanned.text


def test_last_stage_completion_closes_the_order_and_unsafe_cases_are_skipped(client, monkeypatch, tmp_path):
    dispatch_id, operations = released_schedule(client, monkeypatch, tmp_path)
    orders = sorted({op['work_order_id'] for op in operations})
    single = next(order for order in orders if len(route_of(operations, order)) == 1)
    held, overrun, canceled = [order for order in orders if order != single][:3]
    receipt(client, dispatch_id, route_of(operations, single)[0], 'IN_PROGRESS', 'single-start')
    receipt(client, dispatch_id, route_of(operations, single)[0], 'COMPLETED', 'single-done')
    receipt(client, dispatch_id, route_of(operations, held)[0], 'IN_PROGRESS', 'held-start')
    receipt(client, dispatch_id, route_of(operations, overrun)[0], 'IN_PROGRESS', 'overrun-start')
    receipt(client, dispatch_id, route_of(operations, canceled)[0], 'CANCELED', 'canceled')
    with sqlite3.connect(client.app.state.database_path) as database:
        database.execute("UPDATE work_orders SET status = 'QUALITY_HOLD' WHERE id = ?", (held,))
        # Move the factory clock past the overrun operation's planned end.
        end = route_of(operations, overrun)[0]['end_hour']
        database.execute(
            "UPDATE resources SET calendar_coverage = json_object('model_hour_zero', ?, 'coverage_hours', 1000)",
            (datetime.fromtimestamp(
                datetime.fromisoformat('2026-12-03T14:00:00+00:00').timestamp() + (end + 1) * 3600, timezone.utc,
            ).isoformat(),),
        )

    preview = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    assert preview['model_offset_hours'] == end + 1
    by_order = {change['work_order_id']: change for change in preview['changes']}
    assert by_order[single]['after']['status'] == 'COMPLETED'
    reasons = ' | '.join(item['reason'] for item in preview['skipped'])
    assert 'quality hold' in reasons and 'planned end' in reasons and 'canceled in execution' in reasons
    assert {held, overrun, canceled}.isdisjoint(by_order)


def test_unknown_release_and_gateway_exposure(client, monkeypatch, tmp_path):
    released_schedule(client, monkeypatch, tmp_path)
    assert client.post(WIP, json={'dispatch_id': 999}, headers=ADMIN).status_code == 404
    assert client.post(WIP, json={'dispatch_id': 1, 'preview_token': 'short'}, headers=ADMIN).status_code == 422
    from planner_web import ADMIN_ROUTES
    assert ('POST', WIP) in ADMIN_ROUTES


def test_without_a_calendar_locks_only_cover_the_time_still_left(client, monkeypatch, tmp_path):
    origin = datetime.now(timezone.utc) - timedelta(hours=10)
    dispatch_id, operations = released_schedule(client, monkeypatch, tmp_path, origin=origin.isoformat())
    running = next(op for op in operations if op['end_hour'] > 10.5)
    receipt(client, dispatch_id, running, 'IN_PROGRESS', 'running')

    preview = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    assert preview['model_offset_hours'] == 10
    change, = preview['changes']
    assert change['after']['locked_until_hour'] == running['end_hour'] - 10
    applied = client.post(WIP, json={'dispatch_id': dispatch_id, 'preview_token': preview['preview_token']},
                          headers=ADMIN)
    assert applied.status_code == 200, applied.text

    # The comparison with the released plan uses the same clock.
    from main import _origin_offset_hours
    assert 10 <= _origin_offset_hours(None, origin) < 10.25


def test_elapsed_time_is_counted_on_the_configured_planning_step():
    from types import SimpleNamespace

    from domain import PlanningGrid
    from execution_wip import _model_offset_hours

    class NoCalendar:
        async def scalars(self, _query):
            return SimpleNamespace(all=lambda: [])

    release = SimpleNamespace(planning_origin=datetime.now(timezone.utc) - timedelta(minutes=14, seconds=30))
    assert asyncio.run(_model_offset_hours(NoCalendar(), release, PlanningGrid(15))) == 0
    assert asyncio.run(_model_offset_hours(NoCalendar(), release, PlanningGrid(1))) == pytest.approx(14 / 60)


TRANSPORT = json.dumps({
    'docks': [{'plant': plant, 'slots': 1} for plant in ('Plant-A', 'Plant-B')],
    'lanes': [{'origin': 'Plant-A', 'destination': 'Plant-B', 'vehicles': 1,
               'loading_minutes': 15, 'unloading_minutes': 15}],
})
CNC_MOVE = {'CNC Machining': {'plant': 'Plant-B', 'hours': 2.0}}


@pytest.fixture
def cross_plant_release(client, monkeypatch, tmp_path):
    """The compact demo, released now, and the operations of its order that moves to Plant-B for CNC."""
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', TRANSPORT)
    dispatch_id, operations = released_schedule(
        client, monkeypatch, tmp_path, origin=datetime.now(timezone.utc).isoformat(), profile='compact',
    )
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'p' * 40)
    with sqlite3.connect(client.app.state.database_path) as database:
        order_id, = database.execute('SELECT id FROM work_orders WHERE stage_transfers IS NOT NULL').fetchone()
    yield dispatch_id, order_id, {op['stage']: op for op in operations if op['work_order_id'] == order_id}
    monkeypatch.undo()
    assert client.post('/api/seed').status_code == 200


def apply_wip(client, dispatch_id):
    preview = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    applied = client.post(WIP, json={'dispatch_id': dispatch_id, 'preview_token': preview['preview_token']},
                          headers=ADMIN)
    assert applied.status_code == 200, applied.text
    change, = applied.json()['changes']
    return change


def location(client, order_id):
    with sqlite3.connect(client.app.state.database_path) as database:
        plant, transfers = database.execute(
            'SELECT plant, stage_transfers FROM work_orders WHERE id = ?', (order_id,)).fetchone()
    return plant, json.loads(transfers) if transfers else None


def plan_factory(client, order_id):
    """Optimize and simulate the factory; return the order's rows in every plan, and the transport check."""
    planner = {'Authorization': 'Bearer ' + 'p' * 40}
    optimized = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1}, headers=planner)
    assert optimized.status_code == 200, optimized.text
    simulated = client.post('/api/schedule/simulate', json={'time_limit_seconds': 0.1}, headers=planner)
    assert simulated.status_code == 200, simulated.text
    plans = [optimized.json()['gantt']['baseline'], optimized.json()['gantt']['optimized']]
    rows = [{row['stage']: row for row in plan if row['work_order_id'] == order_id} for plan in plans]
    return rows, optimized.json()['comparison'].get('transport')


def test_a_move_to_the_next_stage_stays_pending_and_its_travel_time_counts(client, cross_plant_release):
    dispatch_id, order_id, operations = cross_plant_release
    receipt(client, dispatch_id, operations['Sintering'], 'COMPLETED', 'sintered')
    change = apply_wip(client, dispatch_id)
    assert change['after']['current_stage'] == 'CNC Machining'
    assert (change['after']['plant'], change['after']['stage_transfers']) == ('Plant-A', CNC_MOVE)
    assert location(client, order_id) == ('Plant-A', CNC_MOVE), 'the lot has not left yet'

    (reference, optimized), transport = plan_factory(client, order_id)
    assert reference['CNC Machining']['plant'] == optimized['CNC Machining']['plant'] == 'Plant-B'
    assert reference['CNC Machining']['start_hour'] >= 2
    assert optimized['CNC Machining']['start_hour'] >= 2.5, 'the move also loads and unloads at the docks'
    assert transport == {'status': 'feasible', 'detail': None, 'trips': 1}
    assert client.get('/api/flow-board', headers={'Authorization': 'Bearer ' + 'p' * 40}).json()[
        'route_map']['transfers'] == [
        {'origin': 'Plant-A', 'destination': 'Plant-B', 'stage': 'CNC Machining', 'orders': 1},
    ]
    assert client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()['unchanged'] == [
        change['wo_number'],
    ]


def test_work_after_a_move_is_recorded_at_the_destination(client, cross_plant_release):
    dispatch_id, order_id, operations = cross_plant_release
    receipt(client, dispatch_id, operations['CNC Machining'], 'IN_PROGRESS', 'cnc-started')
    change = apply_wip(client, dispatch_id)
    assert (change['before']['plant'], change['before']['stage_transfers']) == ('Plant-A', CNC_MOVE)
    assert (change['after']['plant'], change['after']['stage_transfers']) == ('Plant-B', None)
    assert location(client, order_id) == ('Plant-B', None)
    rows, _ = plan_factory(client, order_id)
    for row in rows:
        assert row['CNC Machining']['resource_id'] == operations['CNC Machining']['resource_id']

    receipt(client, dispatch_id, operations['CNC Machining'], 'COMPLETED', 'cnc-done')
    assert apply_wip(client, dispatch_id)['after']['current_stage'] == 'Finishing'
    assert location(client, order_id) == ('Plant-B', None)
    rows, _ = plan_factory(client, order_id)
    assert [row['Finishing']['plant'] for row in rows] == ['Plant-B', 'Plant-B']


def erp_row(client, order_id, day, **cells):
    """Import the order as the ERP sees it: its recorded facts, with some cells changed."""
    with sqlite3.connect(client.app.state.database_path) as database:
        database.row_factory = sqlite3.Row
        row = dict(database.execute(
            'SELECT wo_number, sku_code, plant, segment, alloy_family, quantity, due_date_hours, current_stage '
            'FROM work_orders JOIN parts ON parts.id = part_id WHERE work_orders.id = ?', (order_id,)).fetchone())
    content = io.StringIO()
    writer = csv.DictWriter(content, list(row | cells))
    writer.writeheader()
    writer.writerow(row | cells)
    response = client.post('/api/import/erp-csv', content=content.getvalue(), headers={
        'X-Source-Timestamp': f'2036-01-{day:02}T00:00:00Z', **ADMIN})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_erp_can_report_and_hold_a_lot_that_waits_for_its_move(client, cross_plant_release):
    dispatch_id, order_id, operations = cross_plant_release
    receipt(client, dispatch_id, operations['Sintering'], 'COMPLETED', 'sintered')
    apply_wip(client, dispatch_id)

    held = erp_row(client, order_id, 1, status='QUALITY_HOLD')
    assert held['updated'] == 1, held
    assert order_state(client, order_id)[:2] == ('QUALITY_HOLD', 'CNC Machining')
    assert location(client, order_id) == ('Plant-A', CNC_MOVE), 'a hold does not move the lot'

    finishing = {'Finishing': {'plant': 'Plant-A', 'hours': 1.0}}
    changed = erp_row(client, order_id, 2, status='QUEUED', stage_transfers=json.dumps(finishing))
    assert changed['updated'] == 1, changed
    assert location(client, order_id) == ('Plant-A', CNC_MOVE | finishing), 'a plan for later stages keeps the move'
    assert erp_row(client, order_id, 3, plant='Plant-B')['updated'] == 1
    assert location(client, order_id) == ('Plant-B', finishing), 'the arrival ends the move'


def test_the_machine_in_the_release_decides_the_plant(client, cross_plant_release):
    dispatch_id, order_id, operations = cross_plant_release
    receipt(client, dispatch_id, operations['CNC Machining'], 'IN_PROGRESS', 'cnc-started')
    with sqlite3.connect(client.app.state.database_path) as database:
        # An ERP file that lags the shop floor: the lot is at the old plant, and its new route skips the move made.
        database.execute("UPDATE work_orders SET plant = 'Plant-A', stage_transfers = ? WHERE id = ?",
                         (json.dumps({'Finishing': {'plant': 'Plant-B', 'hours': 1.0}}), order_id))
    after = apply_wip(client, dispatch_id)['after']
    assert (after['plant'], after['locked_resource_id']) == ('Plant-B', operations['CNC Machining']['resource_id'])
    assert after['stage_transfers'] is None, 'the lot is already where that move would take it'
    plan_factory(client, order_id)


def test_a_late_start_after_a_move_still_records_the_arrival(client, cross_plant_release):
    dispatch_id, order_id, operations = cross_plant_release
    receipt(client, dispatch_id, operations['Sintering'], 'COMPLETED', 'sintered')
    apply_wip(client, dispatch_id)
    receipt(client, dispatch_id, operations['CNC Machining'], 'IN_PROGRESS', 'cnc-late')
    late = datetime.now(timezone.utc) + timedelta(hours=operations['CNC Machining']['end_hour'] + 1)
    with sqlite3.connect(client.app.state.database_path) as database:
        database.execute("UPDATE resources SET calendar_coverage = json_object('model_hour_zero', ?, "
                         "'coverage_hours', 1000)", (late.isoformat(),))
    preview = client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()
    assert 'planned end' in preview['skipped'][0]['reason'], 'the time left is still unknown'
    after = apply_wip(client, dispatch_id)['after']
    assert (after['status'], after['locked_resource_id']) == ('QUEUED', None)
    assert location(client, order_id) == ('Plant-B', None)
    assert client.post(WIP, json={'dispatch_id': dispatch_id}, headers=ADMIN).json()['changes'] == []


@pytest.mark.parametrize('method', ['cp_sat', 'dispatch', 'reference'])
@pytest.mark.parametrize('fleet', [False, True])
def test_every_planner_and_the_validator_count_a_pending_move(monkeypatch, method, fleet):
    specs, resources, parts = _compact_specs()
    order = replace(next(spec for spec in specs if spec.stage_transfers), current_stage='CNC Machining')
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', TRANSPORT)
    transport = configured_transport_capacity() if fleet else None
    if method == 'reference':
        plan = baseline.schedule([order], resources, parts)
    else:
        if method == 'dispatch':
            monkeypatch.setattr(solver, 'CP_SAT_MODEL_UNIT_BUDGET', 0)
        plan = solver.solve([order], resources, parts, time_limit_seconds=1, transport=transport)
        assert (plan.metrics['solver_status'] == 'HEURISTIC_SCALE_FALLBACK') == (method == 'dispatch')
        if not fleet:
            assert plan.metrics['optimality_gap_pct'] == 0, 'the bound counts the travel time too'
    first = plan.operations[0]
    assert first.stage == 'CNC Machining'
    # Two hours of travel; a configured fleet adds 15 minutes at each dock. The reference uses fixed times.
    assert first.start_hour == (2.5 if fleet and method != 'reference' else 2)
    validate_schedule_rows(plan.operations, [order], list(parts.values()), resources)
    trip, = scheduled_trips(plan.operations, resources, [order], DEFAULT_PLANNING_GRID)
    assert (trip.origin, trip.destination, trip.available) == ('Plant-A', 'Plant-B', 0)
    if fleet and method != 'reference':
        assert plan.metrics['transport_trips_modeled'] == 1
        assert plan_capacity([trip], transport, DEFAULT_PLANNING_GRID)['status'] == 'feasible'

    early = [replace(op, start_hour=op.start_hour - first.start_hour, end_hour=op.end_hour - first.start_hour)
             for op in plan.operations]
    with pytest.raises(ScheduleValidationError, match='needs 2.0 hours to transfer to CNC Machining'):
        validate_schedule_rows(early, [order], list(parts.values()), resources)
