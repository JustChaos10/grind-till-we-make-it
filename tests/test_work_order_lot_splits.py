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
