import csv
from datetime import datetime, timezone
from io import StringIO
import re

from sqlalchemy import select

from database import get_session
from models import ScheduledOperation, ScheduleVersion

def test_drill_down_and_schedule_history(client, monkeypatch):
    monkeypatch.delenv('INDOFLOW_API_TOKEN', raising=False)
    monkeypatch.delenv('INDOFLOW_ADMIN_TOKEN', raising=False)
    assert client.post('/api/seed').status_code == 200
    first = client.get('/api/work-orders?limit=2').json()
    second = client.get('/api/work-orders?offset=2&limit=2').json()
    assert first['total'] == 150 and len(first['items']) == 2
    assert {x['id'] for x in first['items']}.isdisjoint(x['id'] for x in second['items'])
    assert first['items'][0]['current_stage'] in first['items'][0]['route_stages']
    assert first['items'][0]['queue_entered_at'] is None
    result = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert result.status_code == 200, result.text
    schedule_id = result.json()['comparison']['optimized']['schedule_version_id']
    history = client.get('/api/schedules').json()
    assert any(item['id'] == schedule_id for item in history['items'])
    detail = client.get(f'/api/schedules/{schedule_id}').json()
    assert detail['input_snapshot_id'] == result.json()['comparison']['optimized']['provenance']['input_snapshot_id']
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", detail['input_snapshot_id'])
    assert detail['created_at'].endswith('+00:00')
    assert detail['provenance']['feasible'] is True
    assert detail['provenance']['solve_elapsed_ms'] >= 0
    assert detail['provenance']['time_origin'] == 'planning_snapshot_relative_hours'
    assert detail['provenance'] == result.json()['comparison']['optimized']['provenance']
    assert detail['operations'] and all(op['modeled_wait_hours'] >= 0 for op in detail['operations'])
    numbers = {item['id']: item['wo_number'] for item in client.get('/api/work-orders?limit=200').json()['items']}
    assert all(op['wo_number'] == numbers[op['work_order_id']] for op in detail['operations'])
    assert client.get('/api/schedules/missing').status_code == 404
    assert client.get('/api/provenance/metrics').json()['metric_definition_version'] == 'schedule-metrics-v1'


def test_drill_down_requires_normal_api_token(client, monkeypatch):
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'secret')
    for path in ('/api/work-orders', '/api/schedules', '/api/provenance/metrics', '/api/factory/metadata'):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={'Authorization': 'Bearer secret'}).status_code == 200


def test_work_order_lookup_filters_before_paging_and_matches_literal_text(client, monkeypatch):
    monkeypatch.delenv('INDOFLOW_ADMIN_TOKEN', raising=False)
    assert client.post('/api/seed').status_code == 200
    url = '/api/work-orders'
    full_page = client.get(url, params={'limit': 200}).json()
    order = full_page['items'][-1]
    assert client.get(url, params={'query': f" {order['wo_number'].lower()} "}).json()['items'] == [order]

    matches = [item for item in full_page['items'] if item['sku_code'] == order['sku_code']]
    assert len(matches) > 1
    page = client.get(url, params={'query': order['sku_code'].lower(), 'offset': 1, 'limit': 1}).json()
    assert page['total'] == len(matches)
    assert page['items'] == matches[1:2]
    for term in ('%', '_'):
        assert client.get(url, params={'query': term}).json()['total'] == 0
    assert client.get(url, params={'query': '   ', 'limit': 200}).json() == full_page
    assert client.get(url, params={'query': 'a' * 129}).status_code == 422


def test_saved_schedule_archive_and_restore(client, monkeypatch):
    async def save_versions():
        async for session in get_session():
            session.add_all([
                ScheduleVersion(id='archive-test-selected', mode='INDOFLOW_OPTIMIZED'),
                ScheduleVersion(id='archive-test-reference', mode='NAIVE_ERP'),
            ])
            await session.commit()

    client.portal.call(save_versions)
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner')
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'admin')
    planner = {'Authorization': 'Bearer planner'}
    admin = {'Authorization': 'Bearer admin'}
    schedule_id = 'archive-test-selected'
    detail_url = f'/api/schedules/{schedule_id}'
    archive_url = f'{detail_url}/archive'
    lifecycle_url = '/api/admin/schedule-lifecycle'
    lifecycle_query = {'schedule_id': schedule_id, 'limit': 1}
    assert client.get(lifecycle_url).status_code == 403
    assert client.get(lifecycle_url, headers=planner).status_code == 403
    assert client.get(lifecycle_url, params=lifecycle_query, headers=admin).json() == {
        'items': [], 'next_after_id': 0, 'has_more': False,
    }
    initial = client.get(detail_url, headers=planner).json()
    active_before = client.get('/api/schedules?status=active', headers=planner).json()
    count_before = client.get('/api/schedules', headers=planner).json()['total']
    assert initial['archived_at'] is None
    assert client.put(archive_url, json={'archived': True}).status_code == 403
    assert client.put(archive_url, json={'archived': True}, headers=planner).status_code == 403
    assert client.put(archive_url, json={'archived': 'true'}, headers=admin).status_code == 422
    assert client.put('/api/schedules/missing/archive', json={'archived': True}, headers=admin).status_code == 404
    archived = client.put(archive_url, json={'archived': True}, headers=admin)
    assert archived.status_code == 200, archived.text
    archived_result = archived.json()
    assert archived_result['archived_at'].endswith('+00:00')
    assert client.put(archive_url, json={'archived': True}, headers=admin).json() == archived_result
    assert client.get(detail_url, headers=planner).json() == {**initial, **archived_result}
    assert client.get(f'{detail_url}/operations.csv', headers=planner).status_code == 200
    assert client.get(
        f'{detail_url}/compare', params={'reference_id': 'archive-test-reference'}, headers=planner,
    ).status_code == 200
    assert client.get('/api/schedules', headers=planner).json()['total'] == count_before
    active = client.get('/api/schedules?status=active', headers=planner).json()
    assert active['total'] == active_before['total'] - 1
    assert schedule_id not in {item['id'] for item in active['items']}
    history = client.get('/api/schedules?status=archived&limit=1', headers=planner).json()
    assert history['total'] == 1 and history['status'] == 'archived'
    assert history['items'][0]['id'] == schedule_id
    assert client.get('/api/schedules?status=unknown', headers=planner).status_code == 422
    for _ in range(2):
        restored = client.put(archive_url, json={'archived': False}, headers=admin)
        assert restored.json() == {'id': schedule_id, 'archived_at': None}
    assert client.get('/api/schedules?status=archived', headers=planner).json()['total'] == 0
    assert client.get(detail_url, headers=planner).json() == initial
    first_page = client.get(lifecycle_url, params=lifecycle_query, headers=admin).json()
    archive_event, = first_page['items']
    assert first_page == {'items': [archive_event], 'next_after_id': archive_event['id'], 'has_more': True}
    assert archive_event == {
        'id': archive_event['id'], 'schedule_version_id': schedule_id, 'occurred_at': archived_result['archived_at'],
        'action': 'archive', 'source': 'manual', 'retention_cutoff': None, 'actor_id': None,
    }
    next_page = client.get(lifecycle_url, params={**lifecycle_query, 'after_id': archive_event['id']}, headers=admin).json()
    restore_event, = next_page['items']
    assert next_page == {'items': [restore_event], 'next_after_id': restore_event['id'], 'has_more': False}
    assert restore_event['id'] > archive_event['id']
    assert restore_event['occurred_at'] >= archive_event['occurred_at']
    assert {key: restore_event[key] for key in ('schedule_version_id', 'action', 'source', 'retention_cutoff')} == {
        'schedule_version_id': schedule_id, 'action': 'restore', 'source': 'manual', 'retention_cutoff': None,
    }


def test_schedule_retention_reports_archived_versions_through_cutoff(client, monkeypatch):
    async def save_versions():
        async for session in get_session():
            for suffix, archive_day in [('b', 2), ('a', 2), ('old', 1), ('later', 3), ('active', None)]:
                session.add(ScheduleVersion(
                    id=f'retention-{suffix}',
                    mode='NAIVE_ERP',
                    created_at=datetime(2025, 12, 31, tzinfo=timezone.utc),
                    archived_at=datetime(2026, 1, archive_day, tzinfo=timezone.utc) if archive_day else None,
                ))
            await session.commit()

    client.portal.call(save_versions)
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner')
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'admin')
    planner = {'Authorization': 'Bearer planner'}
    admin = {'Authorization': 'Bearer admin'}
    url = '/api/admin/schedule-retention'
    cutoff = {'archived_through': '2026-01-01T19:00:00-05:00'}
    assert client.get(url, params=cutoff).status_code == 403
    assert client.get(url, params=cutoff, headers=planner).status_code == 403
    for invalid in [{}, {'archived_through': '2026-01-02T00:00:00'}, {'archived_through': 'today'},
                    {**cutoff, 'limit': 201}, {**cutoff, 'offset': -1}]:
        assert client.get(url, params=invalid, headers=admin).status_code == 422

    history_before = client.get('/api/schedules', headers=planner).json()
    first = client.get(url, params={**cutoff, 'limit': 2}, headers=admin)
    assert first.status_code == 200, first.text
    assert first.json() == {
        'archived_through': '2026-01-02T00:00:00+00:00',
        'offset': 0,
        'limit': 2,
        'has_more': True,
        'items': [
            {'id': f'retention-{suffix}', 'mode': 'NAIVE_ERP', 'created_at': '2025-12-31T00:00:00+00:00',
             'archived_at': f'2026-01-0{day}T00:00:00+00:00'}
            for suffix, day in [('old', 1), ('a', 2)]
        ],
    }
    next_page = client.get(url, params={**cutoff, 'offset': 2, 'limit': 2}, headers=admin).json()
    assert next_page['has_more'] is False
    assert [item['id'] for item in next_page['items']] == ['retention-b']
    assert client.get(url, params={**cutoff, 'offset': 3}, headers=admin).json()['items'] == []
    assert client.get('/api/schedules', headers=planner).json() == history_before
    assert client.get('/api/schedules/retention-b', headers=planner).status_code == 200


def test_schedule_retention_previews_and_archives_old_versions_in_batches(client, monkeypatch):
    async def save_versions():
        async for session in get_session():
            for suffix, mode, day, archived in [
                ('old', 'RETENTION_TEST', 1, False),
                ('at-cutoff', 'RETENTION_TEST', 2, False),
                ('latest', 'RETENTION_TEST', 3, False),
                ('other-mode', 'RETENTION_OTHER', 1, False),
                ('already-archived', 'RETENTION_TEST', 1, True),
            ]:
                session.add(ScheduleVersion(
                    id=f'policy-{suffix}', mode=mode,
                    created_at=datetime(2000, 1, day, tzinfo=timezone.utc),
                    archived_at=datetime(2000, 2, 1, tzinfo=timezone.utc) if archived else None,
                ))
            await session.commit()

    client.portal.call(save_versions)
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner')
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'admin')
    planner = {'Authorization': 'Bearer planner'}
    admin = {'Authorization': 'Bearer admin'}
    url = '/api/admin/schedule-retention'
    payload = {'created_through': '2000-01-01T19:00:00-05:00', 'limit': 1}
    lifecycle_url = '/api/admin/schedule-lifecycle'

    def events_for(suffix):
        return client.get(lifecycle_url, params={'schedule_id': f'policy-{suffix}'}, headers=admin).json()['items']

    assert client.post(url, json=payload).status_code == 403
    assert client.post(url, json={**payload, 'apply': True}, headers=planner).status_code == 403
    for patch in [{'created_through': ''}, {'created_through': '2000-01-02T00:00:00'},
                  {'apply': 'true'}, {'limit': 201}]:
        assert client.post(url, json={**payload, **patch}, headers=admin).status_code == 422

    preview = client.post(url, json=payload, headers=admin)
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        'created_through': '2000-01-02T00:00:00+00:00', 'applied': False, 'limit': 1, 'has_more': True,
        'items': [{'id': 'policy-old', 'mode': 'RETENTION_TEST',
                   'created_at': '2000-01-01T00:00:00+00:00', 'archived_at': None}],
    }
    history = {item['id'] for item in client.get('/api/schedules?status=active', headers=planner).json()['items']}
    assert 'policy-old' in history
    assert events_for('old') == []

    archive_times = {}
    for suffix, has_more in [('old', True), ('at-cutoff', False)]:
        applied = client.post(url, json={**payload, 'apply': True}, headers=admin).json()
        assert applied['applied'] is True
        assert applied['has_more'] is has_more
        item, = applied['items']
        assert item['id'] == f'policy-{suffix}'
        assert item['archived_at'] is not None
        archive_times[suffix] = item['archived_at']

    assert client.post(url, json={**payload, 'apply': True}, headers=admin).json()['items'] == []
    assert client.post(url, json={**payload, 'created_through': '2000-01-04T00:00:00Z'},
                       headers=admin).json()['items'] == []
    history = {item['id'] for item in client.get('/api/schedules?status=active', headers=planner).json()['items']}
    assert {'policy-latest', 'policy-other-mode'} <= history
    assert 'policy-old' not in history
    assert client.get('/api/schedules/policy-old', headers=planner).status_code == 200
    restored = client.put('/api/schedules/policy-old/archive', json={'archived': False}, headers=admin)
    assert restored.json()['archived_at'] is None
    assert client.post(url, json=payload, headers=admin).json()['items'][0]['id'] == 'policy-old'
    for suffix in ('old', 'at-cutoff'):
        archive_event, *later_events = events_for(suffix)
        assert archive_event['action'] == 'archive'
        assert archive_event['source'] == 'retention'
        assert archive_event['occurred_at'] == archive_times[suffix]
        assert archive_event['retention_cutoff'] == '2000-01-02T00:00:00+00:00'
        assert [event['action'] for event in later_events] == (['restore'] if suffix == 'old' else [])
    for suffix in ('latest', 'other-mode', 'already-archived'):
        assert events_for(suffix) == []


def test_saved_schedule_comparison_and_csv(client, monkeypatch):
    monkeypatch.delenv('INDOFLOW_API_TOKEN', raising=False)
    monkeypatch.delenv('INDOFLOW_ADMIN_TOKEN', raising=False)
    assert client.post('/api/seed').status_code == 200
    response = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert response.status_code == 200, response.text
    versions = response.json()['comparison']
    selected = versions['optimized']['schedule_version_id']
    reference = versions['baseline']['schedule_version_id']
    compare_url = f'/api/schedules/{selected}/compare'
    csv_url = f'/api/schedules/{selected}/operations.csv'
    expected_operations = client.get(f'/api/schedules/{selected}').json()['operations']
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'secret')
    headers = {'Authorization': 'Bearer secret'}
    assert client.get(compare_url, params={'reference_id': reference}).status_code == 401
    assert client.get(csv_url).status_code == 401

    response = client.get(compare_url, params={'reference_id': reference, 'limit': 1}, headers=headers)
    assert response.status_code == 200, response.text
    comparison = response.json()
    assert comparison['comparable'] is True
    assert comparison['total'] == sum(comparison['coverage'].values()) > 1
    first, = comparison['items']
    assert first['coverage'] == 'matched_stages'
    names = {op['work_order_id']: op['wo_number'] for op in expected_operations}
    assert first['wo_number'] == names[first['work_order_id']]
    assert first['completion_delta_hours'] == round(first['selected_end_hour'] - first['reference_end_hour'], 4)
    response = client.get(compare_url, params={'reference_id': reference, 'limit': 1, 'offset': 1}, headers=headers)
    assert response.json()['items'][0]['work_order_id'] != first['work_order_id']
    assert client.get(compare_url, params={'reference_id': selected}, headers=headers).status_code == 422
    assert client.get(compare_url, params={'reference_id': 'unknown'}, headers=headers).status_code == 404
    assert client.get('/api/schedules/unknown/operations.csv', headers=headers).status_code == 404

    async def change_saved_record():
        async for session in get_session():
            baseline = await session.get(ScheduleVersion, reference)
            baseline.provenance = None
            operation = await session.scalar(select(ScheduledOperation).where(
                ScheduledOperation.id == expected_operations[0]['id'],
            ))
            operation.delay_reason = ' =1+1'
            await session.commit()

    client.portal.call(change_saved_record)
    legacy = client.get(compare_url, params={'reference_id': reference}, headers=headers).json()
    assert legacy['comparable'] is False
    assert legacy['items'][0]['coverage'] == 'matched_stages'
    assert all(item['completion_delta_hours'] is None for item in legacy['items'])
    download = client.get(csv_url, headers=headers)
    assert download.status_code == 200, download.text
    assert download.headers['content-type'].startswith('text/csv')
    assert download.headers['content-disposition'] == f'attachment; filename="indoflow-schedule-{selected}.csv"'
    rows = list(csv.DictReader(StringIO(download.text)))
    assert len(rows) == len(expected_operations)
    assert rows[0]['delay_reason'] == "' =1+1"
    assert rows[0]['schedule_id'] == selected
    assert rows[0]['time_origin'] == 'planning_snapshot_relative_hours'
    assert [row['id'] for row in rows] == [op['id'] for op in expected_operations]
