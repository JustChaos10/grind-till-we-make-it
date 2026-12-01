import re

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
    assert client.get('/api/schedules/missing').status_code == 404
    assert client.get('/api/provenance/metrics').json()['metric_definition_version'] == 'schedule-metrics-v1'


def test_drill_down_requires_normal_api_token(client, monkeypatch):
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'secret')
    for path in ('/api/work-orders', '/api/schedules', '/api/provenance/metrics', '/api/factory/metadata'):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={'Authorization': 'Bearer secret'}).status_code == 200
