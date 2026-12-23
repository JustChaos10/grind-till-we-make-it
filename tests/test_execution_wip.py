"""Execution receipts become work-in-progress updates only after a named administrator confirms them."""

import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3

import pytest

ADMIN = {'Authorization': 'Bearer ' + 'a' * 64}
INTEGRATION = {'Authorization': 'Bearer ' + 'b' * 64}
WIP = '/api/admin/execution-wip'


def released_schedule(client, monkeypatch, tmp_path, origin='2026-12-03T08:00:00-06:00'):
    assert client.post('/api/seed').status_code == 200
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
