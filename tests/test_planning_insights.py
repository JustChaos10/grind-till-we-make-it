"""Order promising, objective comparison, plan decisions, release change and plan-versus-actual."""

import asyncio
import os
from uuid import uuid4
from datetime import datetime, timedelta, timezone
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse

from planning_insights import objective_option
from planner_web import PlannerWeb, password_hash
from tests.test_execution_wip import ADMIN, INTEGRATION, receipt, released_schedule


def schedule_count(client):
    with sqlite3.connect(client.app.state.database_path) as db:
        return db.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0]


def compact(client):
    assert client.post('/api/seed', params={'profile': 'compact'}).status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        sku, = db.execute(
            "SELECT p.sku_code FROM parts p JOIN work_orders w ON w.part_id = p.id "
            "WHERE w.plant = 'Plant-A' ORDER BY p.sku_code LIMIT 1").fetchone()
    return sku


def test_order_promise_quotes_a_finish_and_the_orders_it_delays_without_saving(client):
    sku = compact(client)
    before = schedule_count(client)
    request = {'sku_code': sku, 'quantity': 20, 'priority': 5, 'requested_due_hours': 48,
               'plant': 'Plant-A', 'time_limit_seconds': 0.5}
    quote = client.post('/api/schedule/promise', json=request)
    assert quote.status_code == 200, quote.text
    body = quote.json()
    assert body['sku_code'] == sku and body['plant'] == 'Plant-A' and body['validation_passed'] is True
    assert body['planned_completion_hours'] > 0
    assert body['on_time'] == (body['planned_completion_hours'] <= 48)
    assert body['late_by_hours'] == pytest.approx(max(0, body['planned_completion_hours'] - 48), abs=0.01)
    existing = body['existing_orders']
    late_flags = [row['becomes_late'] for row in existing['delayed']]
    assert late_flags == sorted(late_flags, reverse=True), 'newly late orders come first'
    assert all(row['delay_hours'] > 0 for row in existing['delayed'])
    assert body['dataset_type'] == 'synthetic'
    assert schedule_count(client) == before, 'a quote never saves schedules'

    unknown = client.post('/api/schedule/promise', json={**request, 'sku_code': 'NOPE'})
    assert unknown.status_code == 422 and 'Unknown sku_code' in unknown.json()['detail']
    automatic = client.post('/api/schedule/promise', json={k: v for k, v in request.items() if k != 'plant'})
    assert automatic.status_code == 200, automatic.text
    assert automatic.json()['plant'] == 'Plant-A', 'only a plant that runs the whole route is chosen'
    elsewhere = client.post('/api/schedule/promise', json={**request, 'sku_code': 'IF-AER-011'})
    assert elsewhere.status_code == 422
    assert 'cannot run its whole route at Plant-A. Plants that can: Plant-B' in elsewhere.json()['detail']
    assert client.post('/api/schedule/promise', json={**request, 'plant': 'Nowhere'}).status_code == 422
    assert client.post('/api/schedule/promise', json={**request, 'priority': 6}).status_code == 422
    assert client.post('/api/seed').status_code == 200


def test_objective_comparison_solves_each_profile_without_saving(client):
    compact(client)
    before = schedule_count(client)
    response = client.post('/api/schedule/objectives', json={'time_limit_seconds': 0.3})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [option['profile'] for option in body['options']] == [
        'balanced', 'due_dates', 'earlier_completion', 'on_time_delivery', 'fewer_furnace_runs',
    ]
    assert 1 <= body['distinct_plans'] <= 5
    assert body['distinct_plans'] == len({option['plan_fingerprint'] for option in body['options']})
    assert {'late_orders', 'weighted_tardiness_hours'} <= body['reference'].keys()
    assert all(option['metrics']['late_orders'] is not None for option in body['options'])
    assert schedule_count(client) == before
    assert client.post('/api/seed').status_code == 200


def test_the_same_plan_from_two_goals_counts_once():
    def result(late, end=2.0):
        op = SimpleNamespace(work_order_id='a', stage='Sintering', resource_id='F-1', start_hour=0.0, end_hour=end)
        return SimpleNamespace(operations=[op], metrics={'late_orders': late, 'objective_value': late, 'reproducible': True})

    same = {objective_option(goal, result(value))['plan_fingerprint'] for goal, value in (('balanced', 1), ('due_dates', 9))}
    assert len(same) == 1
    assert objective_option('balanced', result(1, end=3.0))['plan_fingerprint'] not in same


async def test_a_decision_can_be_saved_while_another_request_reads(client):
    """Compare objectives keeps its read open while it solves; saving a decision then failed with HTTP 500."""
    from sqlalchemy import text

    import main
    from database import SessionLocal

    compact(client)
    plan = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1}).json()
    schedule_id = plan['comparison']['optimized']['schedule_version_id']
    async with SessionLocal() as reader, SessionLocal() as writer:
        await main.factory_import.lock_factory(reader)
        await reader.execute(text('SELECT COUNT(*) FROM work_orders'))
        saved = await main.record_plan_decision(
            main.PlanDecisionRequest(decision='accepted', reason='While comparing'), schedule_id, writer,
        )
        assert saved['reason'] == 'While comparing'
    assert len(client.get(f'/api/schedules/{schedule_id}/decisions').json()['decisions']) == 1


def test_an_outage_lists_orders_that_move_without_becoming_late(client):
    compact(client)
    body = client.post('/api/schedule/simulate', json={'down_resource_ids': ['F-1'], 'time_limit_seconds': 0.5}).json()
    for row in body['due_date_impact']:
        assert row['plant'] in ('Plant-A', 'Plant-B') and 1 <= row['priority'] <= 5
        assert abs(row['completion_delta_hours']) >= 0.25
    assert any(not row['late_before'] and not row['late_scenario'] for row in body['due_date_impact'])
    assert client.post('/api/seed').status_code == 200


def test_plan_decisions_record_reason_and_signed_in_name(client, monkeypatch):
    assert client.post('/api/seed').status_code == 200
    comparison = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1}).json()['comparison']
    proposed = comparison['optimized']['schedule_version_id']
    path = f'/api/schedules/{proposed}/decisions'
    first = client.post(path, json={'decision': 'needs_changes', 'reason': 'Hold CNC-3 for maintenance'},
                        headers={'X-IndoFlow-User': 'alex'})
    assert first.status_code == 201, first.text
    assert first.json()['actor'] == 'alex' and first.json()['decision'] == 'needs_changes'
    second = client.post(path, json={'decision': 'accepted', 'reason': '  Approved after review  '},
                         headers={'X-IndoFlow-User': 'bad name; drop'})
    assert second.json()['actor'] == 'api-client' and second.json()['reason'] == 'Approved after review'
    listed = client.get(path).json()['decisions']
    assert [row['decision'] for row in listed] == ['needs_changes', 'accepted']

    baseline = comparison['baseline']['schedule_version_id']
    assert client.post(f'/api/schedules/{baseline}/decisions',
                       json={'decision': 'accepted', 'reason': 'n/a ok'}).status_code == 409
    assert client.post(path, json={'decision': 'maybe', 'reason': 'unsure'}).status_code == 422
    assert client.post(path, json={'decision': 'accepted', 'reason': 'no'}).status_code == 422
    assert client.post('/api/schedules/missing/decisions',
                       json={'decision': 'accepted', 'reason': 'fine'}).status_code == 404

    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'p' * 40)
    monkeypatch.setenv('INDOFLOW_REVIEWER_TOKEN', 'r' * 40)
    reviewer = {'Authorization': 'Bearer ' + 'r' * 40}
    assert client.get(path, headers=reviewer).status_code == 200
    assert client.post(path, json={'decision': 'accepted', 'reason': 'reviewer try'},
                       headers=reviewer).status_code == 403


def test_a_repeated_decision_is_saved_once(client):
    assert client.post('/api/seed').status_code == 200
    comparison = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1}).json()['comparison']
    path = f"/api/schedules/{comparison['optimized']['schedule_version_id']}/decisions"

    def decide(decision, reason, name='alex'):
        response = client.post(path, json={'decision': decision, 'reason': reason},
                               headers={'X-IndoFlow-User': name})
        assert response.status_code == 201, response.text
        return response.json()

    first = decide('accepted', 'Approved after review')
    assert decide('accepted', 'Approved after review') == first
    assert len(client.get(path).json()['decisions']) == 1
    decide('accepted', 'Checked again')
    decide('accepted', 'Checked again', 'sam')
    decide('rejected', 'Checked again', 'sam')
    decide('accepted', 'Checked again', 'sam')
    assert len(client.get(path).json()['decisions']) == 5


@pytest.mark.parametrize("backend", ["sqlite"] + (["postgres"] if os.getenv("TEST_POSTGRES_URL") else []))
def test_concurrent_decisions(client, backend, monkeypatch):
    """Set TEST_POSTGRES_URL to an asyncpg test database to also run in an isolated schema."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from database import SessionLocal, get_session
    from models import Base, ScheduleVersion

    async def exercise(sessions):
        plan_id = uuid4().hex
        async with sessions.begin() as session:
            session.add(ScheduleVersion(id=plan_id, mode="SCENARIO"))

        async def session_for_request():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(client.app.dependency_overrides, get_session, session_for_request)
        path = f"/api/schedules/{plan_id}/decisions"
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
            async def save():
                response = await api.post(path, json={"decision": "accepted", "reason": "Checked"})
                assert response.status_code == 201, response.text
                return response.json()

            first, second = await asyncio.gather(save(), save())
            assert first == second
            assert (await api.get(path)).json()["decisions"] == [first]

    async def run():
        if backend == "sqlite":
            return await exercise(SessionLocal)
        schema = "decisions_" + uuid4().hex
        engine = create_async_engine(os.environ["TEST_POSTGRES_URL"],
                                     connect_args={"server_settings": {"search_path": schema}})
        try:
            async with engine.begin() as conn:
                await conn.execute(text(f"CREATE SCHEMA {schema}"))
                await conn.run_sync(Base.metadata.create_all)
            try:
                await exercise(async_sessionmaker(engine, expire_on_commit=False))
            finally:
                async with engine.begin() as conn:
                    await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        finally:
            await engine.dispose()

    client.portal.call(run)


def test_gateway_forwards_only_its_own_signed_in_name(tmp_path):
    (tmp_path / 'index.html').write_text('<html></html>')
    seen = []

    async def backend(scope, receive, send):
        seen.append([value for key, value in scope['headers'] if key == b'x-indoflow-user'])
        await JSONResponse({'ok': True})(scope, receive, send)

    users = {'alex': password_hash('alex-secret'),
             'rita': {'role': 'reviewer', 'password_hash': password_hash('rita-secret')}}
    web = TestClient(PlannerWeb(origin='https://planner.test', users=users, token='t' * 40,
                                static_dir=tmp_path, backend=backend), base_url='https://planner.test')
    headers = {'Origin': 'https://planner.test', 'Content-Type': 'application/json', 'X-IndoFlow-User': 'mallory'}
    path = '/api/schedules/plan-1/decisions'
    body = {'decision': 'accepted', 'reason': 'fine'}
    assert web.post(path, json=body, headers=headers, auth=('alex', 'alex-secret')).status_code == 200
    assert seen[-1] == [b'alex']
    assert web.get(path, auth=('rita', 'rita-secret')).status_code == 200
    assert web.post(path, json=body, headers=headers, auth=('rita', 'rita-secret')).status_code == 403
    for route in ('/api/schedule/promise', '/api/schedule/objectives'):
        assert web.post(route, json={}, headers=headers, auth=('alex', 'alex-secret')).status_code == 200


def test_release_change_and_plan_versus_actual(client, monkeypatch, tmp_path):
    dispatch_id, operations = released_schedule(client, monkeypatch, tmp_path)
    first = sorted(operations, key=lambda op: op['start_hour'])[0]
    receipt(client, dispatch_id, first, 'IN_PROGRESS', 'start-1')
    receipt(client, dispatch_id, first, 'COMPLETED', 'done-1')
    second = sorted(operations, key=lambda op: op['start_hour'])[1]
    receipt(client, dispatch_id, second, 'IN_PROGRESS', 'start-2')

    report = client.get('/api/admin/execution-adherence', params={'dispatch_id': dispatch_id}, headers=ADMIN)
    assert report.status_code == 200, report.text
    body = report.json()
    counts = body['counts']
    assert counts['operations'] == len(operations) == body['total_operations']
    assert (counts['completed'], counts['in_progress']) == (1, 1)
    assert counts['not_started'] == len(operations) - 2
    done = next(row for row in body['operations'] if row['operation_id'] == first['id'])
    planned_start = datetime.fromisoformat('2026-12-03T14:00:00+00:00') + timedelta(hours=first['start_hour'])
    assert done['state'] == 'completed'
    expected = (datetime.now(timezone.utc) - planned_start).total_seconds() / 60
    assert done['start_delay_minutes'] == pytest.approx(expected, abs=2)
    assert client.get('/api/admin/execution-adherence', params={'dispatch_id': dispatch_id},
                      headers=INTEGRATION).status_code in (401, 403)
    assert client.get('/api/admin/execution-adherence', params={'dispatch_id': 999},
                      headers=ADMIN).status_code == 404

    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'p' * 40)
    again = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1},
                        headers={'Authorization': 'Bearer ' + 'p' * 40})
    assert again.status_code == 200, again.text
    change = again.json()['comparison']['release_change']
    assert change['dispatch_id'] == dispatch_id
    assert change['compared'] == change['unchanged'] + change['retimed'] + change['reassigned'] > 0
    assert len(change['largest_moves']) == min(10, change['retimed'] + change['reassigned'])


def test_an_order_larger_than_the_furnace_is_quoted_as_lots(client):
    sku = compact(client)
    response = client.post('/api/schedule/promise', json={
        'sku_code': sku, 'quantity': 400, 'priority': 3, 'requested_due_hours': 200, 'plant': 'Plant-A',
        'time_limit_seconds': 0.5,
    })
    assert response.status_code == 200, response.text
    lots = response.json()['lots']
    assert len(lots) > 1 and sum(lots) == 400 and max(lots) == lots[0]
    assert response.json()['validation_passed'] is True
    assert client.post('/api/seed').status_code == 200
