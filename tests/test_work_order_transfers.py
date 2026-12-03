from hashlib import sha256
import json
import sqlite3


def test_named_admin_previews_confirms_and_clears_queued_order_route(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    debinder = {
        'resource_id': 'route-debinder', 'name': 'Route debinder', 'plant': 'Route A',
        'stage': 'Debinding', 'capacity_units': 40, 'alloy_compatibility': ['MIM-316L'], 'recipe_compatibility': [],
    }
    furnace = {
        **debinder, 'resource_id': 'route-furnace-a', 'name': 'Route furnace A',
        'stage': 'Sintering', 'recipe_compatibility': ['ROUTE-RECIPE'],
    }
    rows = [debinder, furnace, {**furnace, 'resource_id': 'route-furnace-b', 'name': 'Route furnace B', 'plant': 'Route B'}]
    assert client.post('/api/import/resources', json={'rows': rows}).json()['created'] == 3
    data = (
        'wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
        'requires_machining,process_route,sintering_recipe_id,debinding_cycle_mins,sintering_cycle_mins,status\n'
        'ROUTE-WO,ROUTE-SKU,Route A,Medical,MIM-316L,15,100,Debinding,false,'
        'Debinding>Sintering,ROUTE-RECIPE,90,135,QUEUED\n'
    )
    source_timestamp = {'X-Source-Timestamp': '2026-03-01T00:00:00Z'}
    assert client.post('/api/import/erp-csv', content=data, headers=source_timestamp).json()['created'] == 1
    token = 'a' * 64
    file = tmp_path / 'admins.json'
    file.write_text(json.dumps({'alice': sha256(token.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(file))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'legacy-token')
    admin = {'Authorization': f'Bearer {token}'}
    path = '/api/admin/work-order-transfers'
    params = {'wo_number': 'route-wo'}
    payload = {**params, 'transfers': {'Sintering': {'plant': 'Route B', 'hours': 1.5}}}
    assert client.get(path, params=params, headers={'Authorization': 'Bearer legacy-token'}).status_code == 403
    assert client.get(path, params={'wo_number': 'missing'}, headers=admin).status_code == 404
    assert client.get(path, params=params, headers=admin).json()['current_transfers'] == {}
    invalid = {**params, 'transfers': {'Sintering': {'plant': 'Route A', 'hours': 1}}}
    assert client.post(path, json=invalid, headers=admin).status_code == 422

    def preview(payload):
        response = client.post(path, json=payload, headers=admin)
        assert response.status_code == 200, response.text
        return response.json()

    def apply(payload, plan):
        return client.post(path, json={**payload, 'preview_token': plan['preview_token']}, headers=admin)

    proposal = preview(payload)
    assert proposal['proposed_transfers'] == payload['transfers']
    with sqlite3.connect(client.app.state.database_path) as db:
        assert db.execute('SELECT COUNT(*) FROM work_order_transfer_changes').fetchone() == (0,)
        db.execute("UPDATE resources SET capacity_units = 10 WHERE id = 'route-furnace-b'")
    assert apply(payload, proposal).status_code == 409
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE resources SET capacity_units = 40 WHERE id = 'route-furnace-b'")
        db.execute("UPDATE work_orders SET quantity = 16 WHERE wo_number = 'ROUTE-WO'")
    assert apply(payload, proposal).status_code == 409

    proposal = preview(payload)
    applied = apply(payload, proposal)
    assert applied.status_code == 200, applied.text
    assert applied.json()['actor_id'] == 'alice'
    assert apply(payload, proposal).json() == applied.json()
    assert client.get(path, params=params, headers=admin).json()['current_transfers'] == payload['transfers']

    reimport = client.post('/api/import/erp-csv', content=data, headers={
        **admin, 'X-Source-Timestamp': '2026-03-02T00:00:00Z',
    })
    assert reimport.status_code == 200, reimport.text
    assert client.get(path, params=params, headers=admin).json()['current_transfers'] == payload['transfers']
    clear = {**params, 'transfers': {}}
    assert apply(clear, preview(clear)).status_code == 200
    assert client.get(path, params=params, headers=admin).json()['current_transfers'] == {}
    with sqlite3.connect(client.app.state.database_path) as db:
        assert db.execute('SELECT actor_id FROM work_order_transfer_changes').fetchall() == [('alice',), ('alice',)]

    recommended = {**params, 'recommend': True}
    assert client.post(path, json=recommended, headers=admin).status_code == 409
    monkeypatch.setenv('INDOFLOW_APPROVED_TRANSFER_LANES', 'invalid config')
    assert client.post(path, json=recommended, headers=admin).status_code == 503
    assert not client.get(path, params=params, headers=admin).json()['recommendation_available']
    assert preview(payload)['proposed_transfers'] == payload['transfers']
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE resources SET status = 'DOWN' WHERE id = 'route-furnace-a'")
    monkeypatch.setenv('INDOFLOW_APPROVED_TRANSFER_LANES', '[{"from":"Route A","to":"Route B","minutes":90}]')
    assert client.get(path, params=params, headers=admin).json()['recommendation_available']
    plan = preview(recommended)
    assert plan['recommended'] and plan['proposed_transfers'] == payload['transfers']
    assert apply(payload, plan).status_code == 409
    monkeypatch.setenv('INDOFLOW_APPROVED_TRANSFER_LANES', '[{"from":"Route A","to":"Route B","minutes":120}]')
    assert apply(recommended, plan).status_code == 409
    plan = preview(recommended)
    applied = apply(recommended, plan)
    assert applied.status_code == 200, applied.text
    assert applied.json()['proposed_transfers']['Sintering']['hours'] == 2
    assert apply(recommended, plan).json() == applied.json()

    transfer = {'plant': 'Route B', 'hours': 2, 'loading_minutes': 15, 'unloading_minutes': 15}
    for invalid_minutes in (0, 721, True, 1.5):
        invalid = {**params, 'transfers': {'Sintering': {**transfer, 'loading_minutes': invalid_minutes}}}
        assert client.post(path, json=invalid, headers=admin).status_code == 422
    handling = {**params, 'transfers': {'Sintering': transfer}}
    assert apply(handling, preview(handling)).status_code == 200
    assert client.get(path, params=params, headers=admin).json()['current_transfers'] == handling['transfers']

    capacity_path = '/api/admin/transport-preview'
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner-token')
    solve = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1},
                        headers={'Authorization': 'Bearer planner-token'})
    assert solve.status_code == 200, solve.text
    schedule = {'schedule_id': solve.json()['comparison']['optimized']['schedule_version_id']}
    assert client.post(capacity_path, params=schedule, headers={'Authorization': 'Bearer legacy-token'}).status_code == 403
    assert client.post(capacity_path, params=schedule, headers=admin).status_code == 409
    monkeypatch.setenv('INDOFLOW_DISPATCH_SOURCE', 'route-mes')
    monkeypatch.setenv('INDOFLOW_DISPATCH_TOKEN', 'b' * 64)
    release_path = '/api/admin/schedule-dispatch'
    approval = {'schedule_version_id': schedule['schedule_id'], 'planning_origin': '2026-03-03T00:00:00Z'}
    blocked = client.post(release_path, json=approval, headers=admin)
    assert blocked.status_code == 409, blocked.text
    assert 'capacity are not configured' in blocked.json()['detail']
    capacity = {
        'docks': [{'plant': plant, 'slots': 1} for plant in ('Route A', 'Route B')],
        'lanes': [{'origin': 'Route A', 'destination': 'Route B', 'vehicles': 1,
                   'loading_minutes': 15, 'unloading_minutes': 15}],
    }
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity))
    transport = client.post(capacity_path, params=schedule, headers=admin)
    assert transport.status_code == 200, transport.text
    assert transport.headers['Cache-Control'] == 'no-store'
    assert transport.json()['transfer_count'] == 1
    assert transport.json()['status'] == 'feasible', transport.text
    trip = transport.json()['trips'][0]
    assert trip['depart_hour'] - trip['load_start_hour'] == 0.25
    assert trip['unload_end_hour'] - trip['arrive_hour'] == 0.25
    assert transport.json()['model_hour_zero'] is None
    capacity['docks'][0]['closures'] = [{'start': '2026-03-03T00:00:00Z', 'end': '2026-03-10T00:00:00Z'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity))
    missing_origin = client.post(capacity_path, params=schedule, headers=admin)
    assert missing_origin.status_code == 409, missing_origin.text
    assert 'time-zone-aware model hour zero' in missing_origin.json()['detail']
    blocked = client.post(release_path, json=approval, headers=admin)
    assert blocked.status_code == 409, blocked.text
    assert 'cannot fit' in blocked.json()['detail']
    assert client.get(release_path, params={'schedule_version_id': schedule['schedule_id']}, headers=admin).status_code == 404
    del capacity['docks'][0]['closures']
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity))
    with monkeypatch.context() as pending:
        pending.setattr('main.plan_capacity', lambda *_: {
            'status': 'inconclusive', 'trips': [], 'detail': 'The capacity check reached its time limit.',
        })
        blocked = client.post(release_path, json=approval, headers=admin)
        assert blocked.status_code == 409, blocked.text
        assert 'time limit' in blocked.json()['detail']
    released = client.post(release_path, json=approval, headers=admin)
    assert released.status_code == 200, released.text
    feed = '/api/integration/schedule-dispatch'
    feed_params = {'dispatch_id': released.json()['id']}
    feed_headers = {'Authorization': 'Bearer ' + 'b' * 64}
    manifest = client.get(feed, params=feed_params, headers=feed_headers)
    assert manifest.status_code == 200, manifest.text
    assert manifest.json()['transport_trips'] == transport.json()['trips']
    monkeypatch.delenv('INDOFLOW_TRANSPORT_CAPACITY')
    assert client.post(release_path, json=approval, headers=admin).json() == released.json()
    assert client.get(feed, params=feed_params, headers=feed_headers).json() == manifest.json()
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity))
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET status = 'IN_PROGRESS' WHERE wo_number = 'ROUTE-WO'")
        db.execute("UPDATE work_orders SET stage_transfers = NULL WHERE wo_number = 'ROUTE-WO'")
    assert client.post(capacity_path, params=schedule, headers=admin).json() == transport.json()
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute('DELETE FROM scheduled_operations WHERE schedule_version_id = ?', (schedule['schedule_id'],))
    assert client.post(capacity_path, params=schedule, headers=admin).status_code == 409
    assert client.post(path, json=payload, headers=admin).status_code == 409
