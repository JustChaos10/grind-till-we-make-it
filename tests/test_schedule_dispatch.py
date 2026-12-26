from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3

from sqlalchemy import event

from database import engine


def test_named_release_and_source_bound_execution(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner-token')

    def optimize():
        response = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1},
                               headers={'Authorization': 'Bearer planner-token'})
        assert response.status_code == 200, response.text
        return response.json()['comparison']

    comparison = optimize()
    administrator = 'a' * 64
    path = tmp_path / 'admins.json'
    path.write_text(json.dumps({'alice': sha256(administrator.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(path))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'legacy-token')
    admin = {'Authorization': f'Bearer {administrator}'}
    legacy = {'Authorization': 'Bearer legacy-token'}
    integration = {'Authorization': 'Bearer ' + 'b' * 64}
    approvals = '/api/admin/schedule-dispatch'
    feed = '/api/integration/schedule-dispatch'
    receipts = '/api/integration/schedule-execution'
    schedule_id = comparison['optimized']['schedule_version_id']
    approval = {'schedule_version_id': schedule_id, 'planning_origin': '2026-12-03T08:00:00-06:00'}

    assert client.post(approvals, json=approval, headers=admin).status_code == 503
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'test-mes')
    monkeypatch.setenv('INDOFLOW_DISPATCH_TOKEN', 'b' * 64)
    assert client.post(approvals, json=approval, headers=legacy).status_code == 403
    assert client.get(feed, headers=admin).status_code == 403
    assert client.get(approvals, params={'schedule_version_id': schedule_id}, headers=integration).status_code == 403
    assert client.post(approvals, json={**approval, 'planning_origin': '2026-12-03T08:00:00'}, headers=admin).status_code == 422
    for extreme in ('0001-01-01T00:00:00+05:00', '9999-12-31T23:00:00-05:00', '9999-12-31T23:00:00Z'):
        assert client.post(approvals, json={**approval, 'planning_origin': extreme}, headers=admin).status_code == 422
        assert client.post(receipts, headers=integration, json={
            'dispatch_id': 1, 'event_id': 'x', 'operation_id': 'x', 'status': 'COMPLETED', 'occurred_at': extreme,
        }).status_code == 422
    baseline = {**approval, 'schedule_version_id': comparison['baseline']['schedule_version_id']}
    assert client.post(approvals, json=baseline, headers=admin).status_code == 409

    with sqlite3.connect(client.app.state.database_path) as database:
        database.execute('UPDATE work_orders SET due_date_hours = due_date_hours + 1')
    stale = client.post(approvals, json=approval, headers=admin)
    assert stale.status_code == 409
    schedule_id = optimize()['optimized']['schedule_version_id']
    approval['schedule_version_id'] = schedule_id
    released = client.post(approvals, json=approval, headers=admin)
    assert released.status_code == 200, released.text
    release = released.json()
    assert release['released_by'] == 'alice'
    assert release['planning_origin'].startswith('2026-12-03T14:00:00')
    assert client.post(approvals, json={**approval, 'planning_origin': '2026-12-03T14:00:00Z'}, headers=admin).json() == release
    assert client.post(approvals, json={**approval, 'planning_origin': '2026-12-03T15:00:00Z'}, headers=admin).status_code == 409

    with sqlite3.connect(client.app.state.database_path) as database:
        stored = database.execute('SELECT operation_count FROM schedule_dispatches WHERE id = ?', (release['id'],))
        assert stored.fetchone() == (release['operation_count'],)
    releases = client.get(feed, headers=integration).json()
    assert releases['items'] == [release]
    assert client.get(feed, params={'after_id': releases['next_after_id']}, headers=integration).json()['items'] == []
    manifest_params = {'dispatch_id': release['id']}
    manifest = client.get(feed, params=manifest_params, headers=integration).json()
    assert manifest['schema_version'] == 1
    assert len(manifest['operations']) == release['operation_count'] > 0
    operation = manifest['operations'][0]
    assert operation['work_order_number'] and operation['resource_id']
    assert operation['start_hour'] < operation['end_hour']

    happened = datetime.now(timezone.utc)
    event = {
        **manifest_params, 'event_id': 'started', 'operation_id': operation['id'],
        'status': 'IN_PROGRESS', 'occurred_at': happened.isoformat(),
    }
    assert client.post(receipts, json=event, headers=admin).status_code == 403
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'different-mes')
    assert client.get(feed, params=manifest_params, headers=integration).status_code == 404
    assert client.post(receipts, json=event, headers=integration).status_code == 404
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'test-mes')
    assert client.post(receipts, json={**event, 'operation_id': 'missing'}, headers=integration).status_code == 404
    premature = {**event, 'occurred_at': (happened - timedelta(hours=1)).isoformat()}
    assert client.post(receipts, json=premature, headers=integration).status_code == 409
    started = client.post(receipts, json=event, headers=integration)
    assert started.status_code == 200, started.text
    assert client.post(receipts, json=event, headers=integration).json() == started.json()
    assert client.post(receipts, json={**event, 'status': 'COMPLETED'}, headers=integration).status_code == 409
    completed = {**event, 'event_id': 'completed', 'status': 'COMPLETED'}
    assert client.post(receipts, json=completed, headers=integration).status_code == 200
    assert client.post(receipts, json={**completed, 'event_id': 'cancel', 'status': 'CANCELED'}, headers=integration).status_code == 409

    status = client.get(approvals, params={'schedule_version_id': schedule_id}, headers=admin).json()
    assert [receipt['status'] for receipt in status['events']] == ['IN_PROGRESS', 'COMPLETED']
    assert client.put(f'/api/schedules/{schedule_id}/archive', json={'archived': True}, headers=admin).status_code == 200
    assert client.get(feed, params=manifest_params, headers=integration).json() == manifest


def test_releasing_a_rejected_plan_needs_a_stated_override(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    optimized = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert optimized.status_code == 200, optimized.text
    schedule_id = optimized.json()['comparison']['optimized']['schedule_version_id']
    administrator = 'a' * 64
    path = tmp_path / 'admins.json'
    path.write_text(json.dumps({'alice': sha256(administrator.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(path))
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner-token')
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'test-mes')
    monkeypatch.setenv('INDOFLOW_DISPATCH_TOKEN', 'b' * 64)
    admin = {'Authorization': f'Bearer {administrator}'}
    integration = {'Authorization': 'Bearer ' + 'b' * 64}
    approvals = '/api/admin/schedule-dispatch'
    approval = {'schedule_version_id': schedule_id, 'planning_origin': '2026-12-03T08:00:00-06:00'}

    def decide(decision, reason):
        response = client.post(f'/api/schedules/{schedule_id}/decisions', json={'decision': decision, 'reason': reason},
                               headers={'Authorization': 'Bearer planner-token', 'X-IndoFlow-User': 'sam'})
        assert response.status_code == 201, response.text

    def preview():
        response = client.get(f'{approvals}/preview', params={'schedule_version_id': schedule_id}, headers=admin)
        assert response.status_code == 200, response.text
        return response.json()

    assert preview() == {
        'schedule_version_id': schedule_id, 'latest_decision': None, 'override_reason_required': False,
    }
    decide('rejected', 'CNC-3 is being serviced')
    decide('accepted', 'Service was moved')
    assert preview()['override_reason_required'] is False
    for decision in ('needs_changes', 'rejected'):
        decide(decision, f'Planner says {decision}')
        shown = preview()
        assert shown['override_reason_required'] is True
        assert shown['latest_decision']['decision'] == decision and shown['latest_decision']['actor'] == 'sam'
        refused = client.post(approvals, json=approval, headers=admin)
        assert refused.status_code == 409, refused.text
        assert f'Planner says {decision}' in refused.json()['detail']
    assert client.post(approvals, json={**approval, 'override_reason': '   '}, headers=admin).status_code == 422

    released = client.post(approvals, json={**approval, 'override_reason': '  Customer escalation  '}, headers=admin)
    assert released.status_code == 200, released.text
    status = client.get(approvals, params={'schedule_version_id': schedule_id}, headers=admin).json()
    assert status['decision_override'] == {
        'decision_id': preview()['latest_decision']['id'], 'decision': 'rejected', 'reason': 'Customer escalation',
    }
    # The receiving ERP or MES gets the release, not the discussion behind it.
    manifest = client.get('/api/integration/schedule-dispatch', params={'dispatch_id': released.json()['id']},
                          headers=integration).json()
    assert manifest['operations'] and 'decision_override' not in manifest
    assert client.post(approvals, json=approval, headers=admin).json() == released.json()


def test_feed_lists_releases_without_reading_their_files(client, monkeypatch):
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'count-mes')
    monkeypatch.setenv('INDOFLOW_DISPATCH_TOKEN', 'c' * 64)
    ids = [9001, 9002, 9003]
    # The last one was saved without a count, so the feed must count its file.
    releases = list(zip(ids, ([{'id': 'a'}] * 3, [], [{'id': 'a'}] * 2), (3, 0, None)))
    with sqlite3.connect(client.app.state.database_path) as database:
        database.executemany(
            'INSERT INTO schedule_dispatches (id, schedule_version_id, source, actor_id, released_at,'
            ' planning_origin, manifest, operation_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            [(key, f'count-plan-{key}', 'count-mes', 'alice', '2026-12-03 14:00:00', '2026-12-03 14:00:00',
              json.dumps({'operations': operations}), count) for key, operations, count in releases])
    statements = []

    def record(_connection, _cursor, statement, parameters, _context, _many):
        statements.append(statement)

    event.listen(engine.sync_engine, 'before_cursor_execute', record)
    try:
        listed = client.get('/api/integration/schedule-dispatch', headers={'Authorization': 'Bearer ' + 'c' * 64})
    finally:
        event.remove(engine.sync_engine, 'before_cursor_execute', record)
        with sqlite3.connect(client.app.state.database_path) as database:
            database.execute("DELETE FROM schedule_dispatches WHERE source = 'count-mes'")

    assert [item['operation_count'] for item in listed.json()['items']] == [3, 0, 2]
    assert len(statements) == 2  # the list, then the one file without a stored count
    assert 'manifest' not in statements[0].split('FROM')[0]
