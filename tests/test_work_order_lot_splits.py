from hashlib import sha256
import json
import sqlite3


def test_split_and_resplit_queued_orders_preserves_history_and_erp_identity(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    debinder = {
        'resource_id': 'lot-debinder', 'name': 'Lot debinder', 'plant': 'Lot plant',
        'stage': 'Debinding', 'capacity_units': 40, 'alloy_compatibility': ['MIM-316L'], 'recipe_compatibility': [],
    }
    furnace = {
        **debinder, 'resource_id': 'lot-furnace', 'name': 'Lot furnace', 'stage': 'Sintering',
        'capacity_units': 60, 'recipe_compatibility': ['LOT-RECIPE'],
    }
    assert client.post('/api/import/resources', json={'rows': [debinder, furnace]}).json()['created'] == 2
    header = (
        'wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
        'requires_machining,process_route,sintering_recipe_id,debinding_cycle_mins,sintering_cycle_mins,status\n'
    )
    row = 'LOT-SOURCE,LOT-SKU,Lot plant,Medical,MIM-316L,105,100,Debinding,false,Debinding>Sintering,LOT-RECIPE,90,135,QUEUED\n'

    def import_row(body, day, headers=None):
        response = client.post('/api/import/erp-csv', content=header + body, headers={
            'X-Source-Timestamp': f'2026-03-{day:02}T00:00:00Z', **(headers or {}),
        })
        assert response.status_code == 200, response.text
        return response.json()

    assert import_row(row, 1)['created'] == 1
    token = 'a' * 64
    file = tmp_path / 'admins.json'
    file.write_text(json.dumps({'alice': sha256(token.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(file))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'legacy-token')
    admin = {'Authorization': f'Bearer {token}'}
    path = '/api/admin/work-order-lot-split'
    request = {'wo_number': 'lot-source'}
    assert client.post(path, json=request, headers={'Authorization': 'Bearer legacy-token'}).status_code == 403

    def preview():
        response = client.post(path, json=request, headers=admin)
        assert response.status_code == 200, response.text
        return response.json()

    def apply(plan):
        return client.post(path, json={**request, 'preview_token': plan['preview_token']}, headers=admin)

    proposal = preview()
    assert [lot['quantity'] for lot in proposal['replacement_lots']] == [40, 40, 25]
    with sqlite3.connect(client.app.state.database_path) as db:
        assert db.execute("SELECT status FROM work_orders WHERE wo_number = 'LOT-SOURCE'").fetchone() == ('QUEUED',)
        db.execute("UPDATE work_orders SET due_date_hours = 101 WHERE wo_number = 'LOT-SOURCE'")
    assert apply(proposal).status_code == 409
    proposal = preview()
    response = apply(proposal)
    assert response.status_code == 200, response.text
    applied = response.json()
    assert applied['actor_id'] == 'alice'
    assert apply(proposal).json() == applied
    assert import_row(row, 2, admin)['unchanged'] == 3
    child = applied['replacement_lots'][0]['wo_number']
    assert client.post(path, json={'wo_number': child}, headers=admin).status_code == 409

    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE resources SET capacity_units = 30 WHERE id = 'lot-debinder'")
    proposal = preview()
    assert [lot['quantity'] for lot in proposal['replacement_lots']] == [30, 30, 30, 15]
    assert apply(proposal).status_code == 200
    assert import_row(row, 3, admin)['unchanged'] == 4
    result = import_row(row.replace('LOT-SOURCE', child).replace(',105,', ',40,'), 4, admin)
    assert 'replaced lot' in ' '.join(result['rejected_rows'][0]['errors'])
    with sqlite3.connect(client.app.state.database_path) as db:
        old = db.execute(
            'SELECT status, lot_split_superseded_at FROM work_orders WHERE id = ?',
            (applied['previous_lots'][0]['id'],),
        ).fetchone()
        assert old[0] == 'CANCELLED' and old[1]
        assert db.execute('SELECT COUNT(*) FROM work_order_lot_splits').fetchone() == (2,)
        assert db.execute(
            "SELECT SUM(quantity) FROM work_orders WHERE source_order_number = 'LOT-SOURCE' AND status = 'QUEUED'",
        ).fetchone() == (105,)
        db.execute("UPDATE work_orders SET status = 'IN_PROGRESS' WHERE wo_number = ?",
                   (proposal['replacement_lots'][0]['wo_number'],))
    assert client.post(path, json=request, headers=admin).status_code == 409


IN_PROCESS_HEADER = (
    'wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
    'requires_machining,process_route,sintering_recipe_id,molding_cycle_mins,debinding_cycle_mins,'
    'sintering_cycle_mins,status\n'
)
IN_PROCESS_ROW = (
    'IP-SOURCE,IP-SKU,Mold plant,Medical,MIM-316L,105,400,Molding,false,Molding>Debinding>Sintering,'
    'IP-RECIPE,1,90,135,IN_PROGRESS\n'
)


def in_process_setup(client, monkeypatch, tmp_path, *, stage='Molding', lock='ip-mold', until=6.0, row=IN_PROCESS_ROW):
    monkeypatch.delenv('INDOFLOW_ADMIN_USERS_FILE', raising=False)
    assert client.post('/api/seed').status_code == 200
    base = {
        'plant': 'Mold plant', 'capacity_units': 40, 'alloy_compatibility': ['MIM-316L'], 'recipe_compatibility': [],
    }
    resources = [
        {**base, 'resource_id': 'ip-mold', 'name': 'IP press', 'stage': 'Molding', 'capacity_units': 500},
        {**base, 'resource_id': 'ip-debinder', 'name': 'IP debinder', 'stage': 'Debinding'},
        {**base, 'resource_id': 'ip-furnace', 'name': 'IP furnace', 'stage': 'Sintering',
         'capacity_units': 60, 'recipe_compatibility': ['IP-RECIPE']},
    ]
    assert client.post('/api/import/resources', json={'rows': resources}).json()['created'] == 3
    response = client.post('/api/import/erp-csv', content=IN_PROCESS_HEADER + row.replace(',Molding,', f',{stage},'),
                           headers={'X-Source-Timestamp': '2026-03-01T00:00:00Z'})
    assert response.json()['created'] == 1, response.text
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute(
            "UPDATE work_orders SET locked_resource_id = ?, locked_until_hour = ?, queue_entered_at = NULL "
            "WHERE wo_number = 'IP-SOURCE'", (lock, until),
        )
    token = 'a' * 64
    file = tmp_path / 'admins.json'
    file.write_text(json.dumps({'alice': sha256(token.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(file))
    return {'Authorization': f'Bearer {token}'}


def sql(client, query, *args):
    with sqlite3.connect(client.app.state.database_path) as db:
        return db.execute(query, args).fetchall()


def test_in_progress_split_keeps_lock_records_genealogy_and_schedules(client, monkeypatch, tmp_path):
    admin = in_process_setup(client, monkeypatch, tmp_path)
    path = '/api/admin/work-order-lot-split'

    asked = client.post(path, json={'wo_number': 'ip-source'}, headers=admin)
    assert asked.status_code == 200, asked.text
    assert asked.json()['requires_in_process_quantity'] and 'preview_token' not in asked.json()
    assert client.post(
        path, json={'wo_number': 'IP-SOURCE', 'preview_token': 'b' * 64}, headers=admin,
    ).status_code == 422
    for bad in (0, 105, 106):
        assert client.post(path, json={'wo_number': 'IP-SOURCE', 'in_process_quantity': bad},
                           headers=admin).status_code == 422

    request = {'wo_number': 'IP-SOURCE', 'in_process_quantity': 30}
    proposal = client.post(path, json=request, headers=admin)
    assert proposal.status_code == 200, proposal.text
    plan = proposal.json()
    assert [(lot['quantity'], lot['status'], lot['keeps_lock']) for lot in plan['replacement_lots']] == [
        (30, 'IN_PROGRESS', True), (40, 'QUEUED', False), (35, 'QUEUED', False),
    ]
    assert plan['in_process_lot'] == plan['replacement_lots'][0]['wo_number']
    assert plan['retained_lock'] == {'resource_id': 'ip-mold', 'locked_until_hour': 6.0}
    assert sum(lot['quantity'] for lot in plan['replacement_lots']) == 105

    stale = client.post(path, json={**request, 'in_process_quantity': 31, 'preview_token': plan['preview_token']},
                        headers=admin)
    assert stale.status_code == 409
    sql(client, "UPDATE work_orders SET locked_until_hour = 7 WHERE wo_number = 'IP-SOURCE'")
    assert client.post(path, json={**request, 'preview_token': plan['preview_token']},
                       headers=admin).status_code == 409
    sql(client, "UPDATE work_orders SET locked_until_hour = 6 WHERE wo_number = 'IP-SOURCE'")
    applied = client.post(path, json={**request, 'preview_token': plan['preview_token']}, headers=admin)
    assert applied.status_code == 200, applied.text
    assert applied.json()['actor_id'] == 'alice'
    assert client.post(path, json={**request, 'preview_token': plan['preview_token']},
                       headers=admin).json() == applied.json()

    parent = sql(client, "SELECT status, locked_resource_id, lot_split_superseded_at FROM work_orders "
                         "WHERE wo_number = 'IP-SOURCE'")[0]
    assert parent[0] == 'CANCELLED' and parent[1] is None and parent[2]
    lots = sql(client, "SELECT wo_number, quantity, status, locked_resource_id, locked_until_hour, current_stage, "
                       "plant, due_date_hours, priority FROM work_orders WHERE source_order_number = 'IP-SOURCE' "
                       "ORDER BY wo_number")
    assert [lot[1] for lot in lots] == [30, 40, 35] and sum(lot[1] for lot in lots) == 105
    assert lots[0][:5] == (plan['in_process_lot'], 30, 'IN_PROGRESS', 'ip-mold', 6.0)
    assert all(lot[2:5] == ('QUEUED', None, 0.0) for lot in lots[1:])
    assert {lot[5:] for lot in lots} == {('Molding', 'Mold plant', 400.0, 3)}
    assert sql(client, "SELECT actor_id FROM work_order_lot_splits WHERE source_order_number = 'IP-SOURCE'") == [('alice',)]
    assert client.post(path, json={'wo_number': plan['in_process_lot'], 'in_process_quantity': 10},
                       headers=admin).status_code == 409

    erp = client.post('/api/import/erp-csv', content=IN_PROCESS_HEADER + IN_PROCESS_ROW,
                      headers={'X-Source-Timestamp': '2026-03-02T00:00:00Z', **admin})
    assert erp.json()['unchanged'] == 3 and not erp.json()['rejected_rows'], erp.text

    monkeypatch.delenv('INDOFLOW_ADMIN_USERS_FILE')
    schedule = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.5})
    assert schedule.status_code == 200, schedule.text
    body = schedule.json()
    for run in ('baseline', 'optimized'):
        assert body['comparison'][run]['provenance']['feasible'] is True
        assert body['comparison'][run]['provenance']['validation']['passed'] is True
    numbers = {lot[0] for lot in lots}
    operations = [op for op in body['gantt']['optimized'] if op['wo_number'] in numbers]
    assert {op['wo_number'] for op in operations} == numbers
    molding = [op for op in operations if op['stage'] == 'Molding']
    assert len(molding) == 3 and {op['resource_id'] for op in molding} == {'ip-mold'}
    assert all(op['start_hour'] >= 6.0 for op in molding)
    kept = next(op for op in molding if op['wo_number'] == plan['in_process_lot'])
    assert kept['start_hour'] == 6.0
    assert all(op['stage'] != 'Molding' or op['resource_id'] == 'ip-mold' for op in operations)
    completed = client.post('/api/import/erp-csv', headers={'X-Source-Timestamp': '2026-03-03T00:00:00Z', **admin},
                            content=IN_PROCESS_HEADER + IN_PROCESS_ROW.replace(',IN_PROGRESS', ',CANCELLED'))
    assert 'Use the generated lot numbers' in ' '.join(completed.json()['rejected_rows'][0]['errors'])


def preview_in_process(client, admin, quantity=30, number='IP-SOURCE'):
    return client.post('/api/admin/work-order-lot-split', headers=admin,
                       json={'wo_number': number, 'in_process_quantity': quantity})


def test_in_progress_split_refuses_batch_loads_holds_unlocked_orders_and_releases(client, monkeypatch, tmp_path):
    small = IN_PROCESS_ROW.replace(',105,', ',30,')
    for stage, resource in (('Debinding', 'ip-debinder'), ('Sintering', 'ip-furnace')):
        admin = in_process_setup(client, monkeypatch, tmp_path, stage=stage, lock=resource, until=3.0, row=small)
        refused = preview_in_process(client, admin, 10)
        assert refused.status_code == 409
        assert refused.json()['detail'] == 'A loaded furnace or debinding batch cannot be split'
        assert client.post('/api/admin/work-order-lot-split', json={'wo_number': 'IP-SOURCE'},
                           headers=admin).status_code == 409

    admin = in_process_setup(client, monkeypatch, tmp_path)
    assert preview_in_process(client, admin).status_code == 200
    assert preview_in_process(client, admin, 41).status_code == 409
    sql(client, "UPDATE work_orders SET quality_hold_since = '2026-03-01 00:00:00' WHERE wo_number = 'IP-SOURCE'")
    held = preview_in_process(client, admin)
    assert held.status_code == 409 and 'quality hold' in held.json()['detail']
    sql(client, "UPDATE work_orders SET quality_hold_since = NULL, locked_resource_id = NULL WHERE wo_number = 'IP-SOURCE'")
    unlocked = preview_in_process(client, admin)
    assert unlocked.status_code == 409 and 'locked' in unlocked.json()['detail']
    sql(client, "UPDATE work_orders SET locked_resource_id = 'ip-mold' WHERE wo_number = 'IP-SOURCE'")
    assert preview_in_process(client, admin).status_code == 200

    sql(client, "INSERT INTO schedule_versions (id, created_at, mode, total_late_orders, avg_wip_age_hours, "
                "summary_metrics) VALUES ('ip-version', '2026-03-01 00:00:00', 'optimized', 0, 0, '{}')")
    sql(client, "INSERT INTO scheduled_operations (id, schedule_version_id, work_order_id, resource_id, stage, "
                "start_hour, end_hour, is_late) SELECT 'ip-op', 'ip-version', id, 'ip-mold', 'Molding', 6, 7, 0 "
                "FROM work_orders WHERE wo_number = 'IP-SOURCE'")
    assert preview_in_process(client, admin).status_code == 200
    sql(client, "INSERT INTO schedule_dispatches (schedule_version_id, source, actor_id, released_at, "
                "planning_origin, manifest) VALUES ('ip-version', 'test', 'alice', '2026-03-01 00:00:00', "
                "'2026-03-01 00:00:00', '{}')")
    released = preview_in_process(client, admin)
    assert released.status_code == 409 and 'released schedule' in released.json()['detail']
    assert client.post('/api/admin/work-order-lot-split', json={'wo_number': 'IP-SOURCE'},
                       headers=admin).status_code == 409
    sql(client, "DELETE FROM schedule_dispatches WHERE schedule_version_id = 'ip-version'")
    sql(client, "DELETE FROM scheduled_operations WHERE id = 'ip-op'")
    sql(client, "DELETE FROM schedule_versions WHERE id = 'ip-version'")


def test_in_process_quantity_is_refused_for_queued_orders(client, monkeypatch, tmp_path):
    admin = in_process_setup(client, monkeypatch, tmp_path, row=IN_PROCESS_ROW.replace(',IN_PROGRESS', ',QUEUED'))
    sql(client, "UPDATE work_orders SET locked_resource_id = NULL, locked_until_hour = 0 WHERE wo_number = 'IP-SOURCE'")
    refused = preview_in_process(client, admin)
    assert refused.status_code == 422 and 'in-progress' in refused.json()['detail']
    single = in_process_setup(client, monkeypatch, tmp_path, row=IN_PROCESS_ROW.replace(',105,', ',1,'))
    assert preview_in_process(client, single, 1).status_code == 409


def test_reseeding_forgets_splits_transfers_and_published_plans(client, monkeypatch, tmp_path):
    tables = ('work_order_lot_splits', 'work_order_transfer_changes', 'factory_master_changes', 'published_schedules')
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        order = db.execute('SELECT id FROM work_orders LIMIT 1').fetchone()[0]
        stamp = '2026-01-01 00:00:00.000000'
        db.execute('INSERT INTO work_order_lot_splits VALUES (?, ?, ?, ?, ?)', ('f' * 64, 'RESEED', 'a', stamp, '{}'))
        db.execute('INSERT INTO work_order_transfer_changes VALUES (?, ?, ?, ?, ?)', ('f' * 64, order, 'a', stamp, '{}'))
        db.execute("INSERT INTO factory_master_changes (kind, subject_id, actor_id, applied_at, change) "
                   "VALUES ('execution_wip', 'dispatch-1', 'a', ?, '{}')", (stamp,))
        db.execute("INSERT INTO published_schedules VALUES ('reseed', 'sha256:x', 'ERP', '1', ?, ?, '[]')",
                   (stamp, stamp))
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        assert {table: db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in tables} == {
            table: 0 for table in tables
        }
