from datetime import datetime, timezone
from hashlib import sha256
import json
import sqlite3


def test_expiration_protects_references_and_preserves_named_audit(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    request = {'save_name': 'Expiration test', 'demand_spike_pct': 5, 'time_limit_seconds': 0.1}
    solve = '/api/schedule/simulate'
    solve_headers = {'Idempotency-Key': 'expiration-test'}
    response = client.post(solve, json=request, headers=solve_headers)
    assert response.status_code == 200, response.text
    saved = response.json()['saved_scenario']

    endpoint = '/api/admin/schedule-expiration'
    cutoff = {'archived_through': '2021-01-01T00:00:00Z'}
    token = 'a' * 64
    admins = tmp_path / 'admins.json'
    admins.write_text(json.dumps({'alice': sha256(token.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(admins))
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner-test')
    planner_headers = {'Authorization': 'Bearer planner-test'}
    admin = {'Authorization': f'Bearer {token}'}
    assert client.post(endpoint, json=cutoff, headers=planner_headers).status_code == 403
    assert client.post(endpoint, json=cutoff, headers=admin).status_code == 409
    monkeypatch.setenv('INDOFLOW_SCHEDULE_EXPIRATION_DAYS', '30')
    assert client.post(endpoint, headers=admin, json={
        'archived_through': datetime.now(timezone.utc).isoformat(),
    }).status_code == 422

    for schedule_id in (saved['id'], saved['reference_id']):
        result = client.put(f'/api/schedules/{schedule_id}/archive', json={'archived': True}, headers=admin)
        assert result.status_code == 200, result.text
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            'UPDATE schedule_versions SET archived_at = ? WHERE id IN (?, ?)',
            ('2020-01-01 00:00:00', saved['id'], saved['reference_id']),
        )

    preview = client.post(endpoint, json=cutoff, headers=admin)
    assert preview.status_code == 200, preview.text
    assert [item['id'] for item in preview.json()['items']] == [saved['id']]
    apply = {**cutoff, 'preview_token': preview.json()['preview_token']}
    assert client.post(endpoint, json={**apply, 'preview_token': '0' * 64}, headers=admin).status_code == 409
    expired = client.post(endpoint, json=apply, headers=admin)
    assert expired.status_code == 200, expired.text
    assert expired.json()['applied'] is True
    assert client.post(endpoint, json=apply, headers=admin).status_code == 409

    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute('SELECT COUNT(*) FROM scheduled_operations WHERE schedule_version_id = ?',
                                  (saved['id'],)).fetchone()[0] == 0
    assert client.get(f"/api/schedules/{saved['id']}", headers=planner_headers).status_code == 404
    events = client.get('/api/admin/schedule-lifecycle', params={'schedule_id': saved['id']}, headers=admin)
    assert [(event['action'], event['source'], event['actor_id']) for event in events.json()['items']] == [
        ('archive', 'manual', 'alice'), ('expire', 'expiration', 'alice'),
    ]
    assert client.post(solve, json=request, headers={**solve_headers, **planner_headers}).status_code == 410
    preview = client.post(endpoint, json=cutoff, headers=admin)
    assert [item['id'] for item in preview.json()['items']] == [saved['reference_id']]
