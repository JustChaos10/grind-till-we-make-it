from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.event import listen, remove

import main
from models import WorkOrder
import seed
from verify_replay_bundle import verify_bundle


def test_scenario_changes_an_order_without_changing_the_reference_or_database(client, monkeypatch):
    assert client.post('/api/seed').status_code == 200
    order_id = next(iter(client.get('/api/catalog').json()['work_orders']))['id']
    runs = []
    original_solver = main.run_solver

    def capture_orders(orders, *args, **kwargs):
        runs.append({order.id: order for order in orders})
        return original_solver(orders, *args, **kwargs)

    monkeypatch.setattr(main, 'run_solver', capture_orders)
    override = {'work_order_id': order_id, 'quantity': 1, 'priority': 4, 'due_date_hours': -0.25}
    payload = {'order_overrides': [override], 'demand_spike_pct': 10, 'time_limit_seconds': 0.1}
    response = client.post('/api/schedule/simulate', json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    reference, scenario = runs
    assert (scenario[order_id].quantity, scenario[order_id].priority, scenario[order_id].due_date_hours) == (1, 4, -0.25)
    assert result['scenario_inputs']['order_overrides'] == [override]
    due_impact = next(entry for entry in result['due_date_impact'] if entry['work_order_id'] == order_id)
    assert due_impact['due_date_before_hours'] == reference[order_id].due_date_hours
    assert due_impact['due_date_scenario_hours'] == -0.25
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute(
            'SELECT quantity, priority, due_date_hours FROM work_orders WHERE id = ?', (order_id,)
        ).fetchone() == (reference[order_id].quantity, reference[order_id].priority, reference[order_id].due_date_hours)
        assert connection.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0] == 0

    invalid_requests = [
        {'order_overrides': [{**override, 'work_order_id': 'missing'}]},
        {'order_overrides': [override, override]},
        {'order_overrides': [override], 'rush_order_ids': [order_id]},
        {'order_overrides': [{'work_order_id': order_id}]},
        {'order_overrides': [{**override, 'due_date_hours': -0.1}]},
        {'order_overrides': [{**override, 'priority': 6}]},
        {'order_overrides': [{**override, 'quantity': 0}]},
    ]
    for invalid in invalid_requests:
        rejected = client.post('/api/schedule/simulate', json=invalid)
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()['detail'][0]['loc'][:2] == ['body', 'order_overrides']


def test_named_scenario_saves_both_runs_and_reopens_after_retry(client):
    assert client.post('/api/seed').status_code == 200
    payload = {'save_name': '  Shift outage review  ', 'demand_spike_pct': 5, 'time_limit_seconds': 0.1}
    headers = {'Idempotency-Key': 'save-scenario-test'}
    endpoint = '/api/schedule/simulate'
    assert client.post(endpoint, json=payload).status_code == 422
    assert client.post(endpoint, json={**payload, 'save_name': ' '}, headers=headers).status_code == 422

    response = client.post(endpoint, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['provenance']['persisted'] is True
    assert client.post(endpoint, json=payload, headers=headers).json() == result
    assert client.post(endpoint, json={**payload, 'demand_spike_pct': 10}, headers=headers).status_code == 409

    saved = result['saved_scenario']
    assert saved['name'] == 'Shift outage review'
    detail = client.get(f"/api/schedules/{saved['id']}").json()
    reference = client.get(f"/api/schedules/{saved['reference_id']}").json()
    assert detail['mode'] == 'SCENARIO'
    assert detail['provenance']['scenario_name'] == saved['name']
    assert detail['provenance']['scenario_inputs'] == result['scenario_inputs']
    assert detail['provenance']['reference_schedule_version_id'] == reference['id']
    assert detail['operations']
    assert reference['mode'] == 'SCENARIO_REFERENCE'
    compare = client.get(f"/api/schedules/{saved['id']}/compare", params={'reference_id': reference['id']})
    assert compare.status_code == 200, compare.text
    assert compare.json()['comparable'] is True
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0] == 2


def test_replay_saved_scenario_with_original_factory_inputs(client):
    assert client.post('/api/seed').status_code == 200
    payload = {'save_name': 'Shift review', 'demand_spike_pct': 5,
               'objective_profile': 'due_dates', 'time_limit_seconds': 0.1}
    saved_response = client.post('/api/schedule/simulate', json=payload,
                                 headers={'Idempotency-Key': 'replay-source'})
    assert saved_response.status_code == 200, saved_response.text
    original = saved_response.json()
    saved = original['saved_scenario']
    endpoint = '/api/schedule/replay'
    replay = {'schedule_id': saved['id'], 'time_limit_seconds': 0.1}
    assert client.post(endpoint, json={**replay, 'demand_spike_pct': 10}).status_code == 422
    assert client.post(endpoint, json={**replay, 'schedule_id': saved['reference_id']}).status_code == 404

    response = client.post(endpoint, json={'schedule_id': saved['id']})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['replayed_scenario'] == {
        'id': saved['id'], 'name': saved['name'], 'source': 'saved', 'same_snapshot': True,
    }
    assert result['provenance']['captured_at'] == original['provenance']['captured_at']
    assert result['provenance']['scenario']['objective_profile'] == 'due_dates'
    assert result['provenance']['persisted'] is False
    assert result['scenario_inputs'] == original['scenario_inputs']
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            'UPDATE work_orders SET due_date_hours = due_date_hours + 1 '
            'WHERE id = (SELECT MIN(id) FROM work_orders)'
        )

    response = client.post(endpoint, json=replay)
    assert response.status_code == 200, response.text
    assert response.json()['replayed_scenario']['same_snapshot'] is True
    assert response.json()['scenario_inputs'] == original['scenario_inputs']

    response = client.post(endpoint, json={**replay, 'source': 'current'})
    assert response.status_code == 200, response.text
    assert response.json()['replayed_scenario']['source'] == 'current'
    assert response.json()['replayed_scenario']['same_snapshot'] is False
    assert response.json()['scenario_inputs'] == original['scenario_inputs']
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0] == 2
        assert connection.execute('SELECT COUNT(*) FROM factory_snapshots').fetchone()[0] == 1
        connection.execute("UPDATE factory_snapshots SET payload = '{}'")

    assert client.post(endpoint, json=replay).status_code == 409
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            "UPDATE schedule_versions SET provenance = json_remove(provenance, '$.replay_snapshot_version') "
            "WHERE id = ?", (saved['id'],),
        )
    assert client.post(endpoint, json={**replay, 'source': 'saved'}).status_code == 409
    legacy = client.post(endpoint, json=replay)
    assert legacy.status_code == 200, legacy.text
    assert legacy.json()['replayed_scenario']['source'] == 'current'


def test_named_admin_can_download_and_verify_archived_replay(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    saved = client.post(
        '/api/schedule/simulate', json={'save_name': 'Portable replay'},
        headers={'Idempotency-Key': 'portable-replay'},
    )
    assert saved.status_code == 200, saved.text
    scenario = saved.json()['saved_scenario']
    secret = 'a' * 64
    accounts = tmp_path / 'admins.json'
    accounts.write_text(json.dumps({'alice': sha256(secret.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(accounts))
    monkeypatch.setenv('INDOFLOW_ADMIN_TOKEN', 'shared')
    admin = {'Authorization': f'Bearer {secret}'}
    endpoint = '/api/admin/schedule-replay-bundle'
    query = {'schedule_id': scenario['id']}
    assert client.get(endpoint, params=query).status_code == 403
    assert client.get(endpoint, params=query, headers={'Authorization': 'Bearer shared'}).status_code == 403
    assert client.get(endpoint, params={'schedule_id': scenario['reference_id']}, headers=admin).status_code == 404
    archived = client.put(f"/api/schedules/{scenario['id']}/archive", headers=admin, json={'archived': True})
    assert archived.status_code == 200, archived.text
    response = client.get(endpoint, params=query, headers=admin)
    assert response.status_code == 200, response.text
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.headers['Content-Disposition'] == f'attachment; filename="indoflow-replay-{scenario["id"]}.json"'
    bundle = response.json()
    asyncio.run(verify_bundle(bundle))
    with pytest.raises(ValueError, match='integrity check'):
        asyncio.run(verify_bundle({**bundle, 'snapshot_id': 'wrong'}))
    with pytest.raises(ValueError, match='original scheduling runtime'):
        asyncio.run(verify_bundle({**bundle, 'verification': {
            **bundle['verification'], 'runtime': f'sha256:{"0" * 64}',
        }}))


def test_verified_replay_requires_matching_runtime_and_results(client, monkeypatch):
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute('DELETE FROM work_orders WHERE id != (SELECT MIN(id) FROM work_orders)')
    saved = client.post('/api/schedule/simulate', json={'save_name': 'Verified replay'},
                        headers={'Idempotency-Key': 'verified-replay'})
    assert saved.status_code == 200, saved.text
    scenario_id = saved.json()['saved_scenario']['id']
    endpoint = '/api/schedule/replay'
    request = {'schedule_id': scenario_id, 'source': 'verified'}
    assert client.post(endpoint, json={**request, 'time_limit_seconds': 1}).status_code == 422
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute('UPDATE work_orders SET due_date_hours = due_date_hours + 1')

    replay = client.post(endpoint, json=request)
    assert replay.status_code == 200, replay.text
    assert replay.json()['replayed_scenario'] == {
        'id': scenario_id, 'name': 'Verified replay', 'source': 'verified',
        'same_snapshot': True, 'verified_result': True,
    }
    with monkeypatch.context() as patch:
        patch.setattr(main, 'solver_runtime', lambda: 'changed-runtime')
        incompatible = client.post(endpoint, json=request)
        assert incompatible.status_code == 409
        assert 'original scheduling runtime' in incompatible.json()['detail']
    with monkeypatch.context() as patch:
        solve = main.run_solver

        def stopped_on_clock(*args, **kwargs):
            result = solve(*args, **kwargs)
            result.metrics['reproducible'] = False
            return result

        patch.setattr(main, 'run_solver', stopped_on_clock)
        unfinished = client.post(endpoint, json=request)
        assert unfinished.status_code == 409
        assert 'ran out of time' in unfinished.json()['detail']
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            "UPDATE schedule_versions SET provenance = json_set(provenance, '$.replay_verification.reference', 'bad') "
            "WHERE id = ?", (scenario_id,),
        )
    mismatch = client.post(endpoint, json=request)
    assert mismatch.status_code == 409
    assert 'different result' in mismatch.json()['detail']
    assert client.post(endpoint, json={**request, 'source': 'saved'}).status_code == 200


def test_health_and_seed_are_repeatable(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health/live").json()["status"] == "alive"
    first = client.post("/api/seed")
    second = client.post("/api/seed")
    assert first.status_code == second.status_code == 200
    assert second.json()["resources"] == 18
    assert second.json()["parts"] == 50
    assert second.json()["work_orders"] == 150
    board = client.get("/api/flow-board")
    assert board.status_code == 200
    assert board.json()["total_wip_orders"] == 150
    assert [item["stage"] for item in board.json()["queues"]] == [
        "Molding", "Debinding", "Sintering", "CNC Machining", "Finishing"
    ]



def test_flow_board_returns_typed_alerts_alongside_legacy_text(client):
    assert client.post("/api/seed").status_code == 200
    assert client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1}).status_code == 200
    board = client.get("/api/flow-board").json()
    kinds = [alert["kind"] for alert in board["alerts"]]
    assert len(board["alerts"]) == len(board["active_bottleneck_alerts"])
    assert "stage_queue" in kinds and "modeled_busy_hours" in kinds
    busy = next(alert for alert in board["alerts"] if alert["kind"] == "modeled_busy_hours")
    assert busy["subject_id"] and "not measured utilization or a proven bottleneck" in busy["message"]
    assert any("active bottleneck" in text for text in board["active_bottleneck_alerts"])

def test_configured_api_token_and_seed_admin_token(client, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    assert client.get("/api/flow-board").status_code == 401
    assert client.get("/api/flow-board", headers={"Authorization": "Bearer test-api-token"}).status_code == 200
    assert client.get("/api/flow-board", headers={"Authorization": "Bearer test-admin-token"}).status_code == 401
    assert client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1},
                       headers={"Authorization": "Bearer test-admin-token"}).status_code == 401
    assert client.post("/api/seed", headers={"Authorization": "Bearer test-api-token"}).status_code == 403
    assert client.post(
        "/api/import/production-events", json={"events": []},
        headers={"Authorization": "Bearer test-api-token"},
    ).status_code == 403
    assert client.post("/api/seed", headers={"Authorization": "Bearer test-admin-token"}).status_code == 200
    monkeypatch.delenv("INDOFLOW_API_TOKEN")
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")



def test_reviewer_token_reads_but_cannot_run_or_save_schedules(client, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_REVIEWER_TOKEN", "test-reviewer-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    reviewer = {"Authorization": "Bearer test-reviewer-token"}
    planner = {"Authorization": "Bearer test-api-token"}
    assert client.get("/api/flow-board", headers=reviewer).status_code == 200
    assert client.get("/api/schedules", headers=reviewer).status_code == 200
    for path, body in (("/api/schedule/optimize", {"time_limit_seconds": 0.1}),
                       ("/api/schedule/simulate", {"time_limit_seconds": 0.1}),
                       ("/api/schedule/replay", {"schedule_id": "missing"})):
        response = client.post(path, json=body, headers=reviewer)
        assert response.status_code == 403, path
        assert response.json()["detail"] == "Reviewer credentials are read-only"
    assert client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1},
                       headers=planner).status_code not in {401, 403}
    assert client.post("/api/seed", headers=reviewer).status_code == 403
    monkeypatch.delenv("INDOFLOW_API_TOKEN")
    monkeypatch.delenv("INDOFLOW_REVIEWER_TOKEN")
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")


def test_admin_token_does_not_open_or_authorize_normal_api(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    assert client.get("/api/flow-board").status_code == 401
    assert client.get(
        "/api/flow-board", headers={"Authorization": "Bearer test-admin-token"}
    ).status_code == 401
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")


@pytest.mark.parametrize("legacy_override", [False, True])
def test_seed_api_is_disabled_in_production(client, monkeypatch, legacy_override):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    if legacy_override:
        monkeypatch.setenv("ENABLE_PRODUCTION_SEED", "true")
    else:
        monkeypatch.delenv("ENABLE_PRODUCTION_SEED", raising=False)
    seed_database = AsyncMock()
    monkeypatch.setattr(main, "seed_database", seed_database)
    response = client.post("/api/seed", headers={"Authorization": "Bearer test-admin-token"})
    assert response.status_code == 404
    seed_database.assert_not_called()


@pytest.mark.asyncio
async def test_seed_command_refuses_production_before_database_access(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("ENABLE_PRODUCTION_SEED", "true")
    init_db = AsyncMock()
    session_factory = Mock()
    monkeypatch.setattr(seed, "init_db", init_db)
    monkeypatch.setattr(seed, "SessionLocal", session_factory)

    with pytest.raises(RuntimeError, match="Demo seeding is disabled in production"):
        await seed.seed_database()

    init_db.assert_not_called()
    session_factory.assert_not_called()


def test_optimize_persists_comparable_schedules_without_mutating_work_orders(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    invalid = client.post("/api/schedule/optimize", json={"objective_profile": "custom"})
    assert invalid.status_code == 422
    before = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT current_stage, status, quantity, due_date_hours, wip_age_hours FROM work_orders ORDER BY id"
    ).fetchall()
    response = client.post("/api/schedule/optimize", json={
        "time_limit_seconds": 0.1,
        "objective_profile": "earlier_completion",
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["gantt"]["baseline"]) > 0
    assert len(data["gantt"]["optimized"]) > 0
    operation_keys = [
        {(op["work_order_id"], op["stage"]): op["operation_key"] for op in operations}
        for operations in data["gantt"].values()
    ]
    assert operation_keys[0] == operation_keys[1]
    assert all(operation_keys[0].values())
    assert len(set(operation_keys[0].values())) == len(operation_keys[0])
    assert data["comparison"]["baseline"]["schedule_version_id"]
    assert data["comparison"]["optimized"]["schedule_version_id"]
    optimized = data["comparison"]["optimized"]
    assert optimized["provenance"]["objective_profile"] == "earlier_completion"
    for run, operations in (("baseline", data["gantt"]["baseline"]), ("optimized", data["gantt"]["optimized"])):
        provenance = data["comparison"][run]["provenance"]
        receipt = provenance["validation"]
        checked = {family["id"]: family["checked"] for family in receipt["rule_families"]}
        assert provenance["feasible"] is True and receipt["passed"] is True
        assert receipt["operations_checked"] == len(operations)
        assert checked["planning_grid"] == len(operations)
        assert checked["routes_precedence"] == receipt["orders_checked"] > 0
        assert checked["machine_conflicts"] > 0 and checked["debinding_vessels"] > 0
        assert "validation" not in data["comparison"][run]
    detail = client.get(f"/api/schedules/{optimized['schedule_version_id']}")
    assert detail.status_code == 200
    assert detail.json()["provenance"] == optimized["provenance"]
    assert len(data["why_late"]["optimized"]) == data["comparison"]["optimized"]["late_orders"]
    after = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT current_stage, status, quantity, due_date_hours, wip_age_hours FROM work_orders ORDER BY id"
    ).fetchall()
    assert after == before


def test_continuous_furnace_import_schedule_pin_outage_and_replay(client, monkeypatch):
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute("UPDATE work_orders SET status = 'COMPLETED'")

    furnace = {
        'resource_id': 'continuous-lane', 'name': 'Continuous furnace', 'plant': 'Lane plant',
        'stage': 'Sintering', 'capacity_units': 10, 'continuous_feed_mins': 20,
        'alloy_compatibility': ['CoCrMo'], 'recipe_compatibility': ['vacuum.cobalt-1'],
    }
    import_resources = '/api/import/resources'
    response = client.post(import_resources, json={'rows': [
        furnace,
        {**furnace, 'resource_id': 'invalid-feed', 'name': 'Invalid feed', 'continuous_feed_mins': True},
        {**furnace, 'resource_id': 'invalid-recipe', 'name': 'Invalid recipe', 'recipe_compatibility': ['A', 'B']},
        {**furnace, 'resource_id': 'invalid-setup', 'name': 'Invalid setup', 'setup_changeover_mins': 10},
    ]})
    assert response.status_code == 200, response.text
    assert (response.json()['created'], response.json()['rejected']) == (1, 3)
    existing_fields = {key: value for key, value in furnace.items() if key != 'continuous_feed_mins'}
    assert client.post(import_resources, json={'rows': [{**existing_fields, 'name': 'Lane 1'}]}).json()['updated'] == 1

    columns = ('wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
               'process_route,sintering_recipe_id,sintering_cycle_mins\n')
    body = columns + ''.join(
        f'LANE-{i},LANE-SKU,Lane plant,Medical,CoCrMo,4,100,Sintering,Sintering,vacuum.cobalt-1,60\n'
        for i in range(3)
    )
    response = client.post('/api/import/erp-csv', content=body)
    assert response.status_code == 200, response.text
    assert response.json()['created'] == 3, response.text

    monkeypatch.setenv('INDOFLOW_PLANNING_STEP_MINUTES', '5')
    optimize = '/api/schedule/optimize'
    response = client.post(optimize, json={'time_limit_seconds': 1})
    assert response.status_code == 200, response.text
    run = response.json()['comparison']['optimized']
    # CP-SAT models the lane directly; the dispatch lane path is covered in test_solver.py.
    assert run['solver_status'] == 'OPTIMAL' and run['continuous_lanes_modeled'] == 1
    assert run['provenance']['continuous_furnace_resource_ids'] == ['continuous-lane']
    schedule = client.get(f"/api/schedules/{run['schedule_version_id']}").json()
    operations = sorted(schedule['operations'], key=lambda op: op['start_hour'])
    assert [op['start_hour'] for op in operations] == pytest.approx([0, 1 / 3, 1])
    assert all(op['batch_id'] is None for op in operations)

    first = operations[0]
    response = client.post(optimize, json={'time_limit_seconds': 1, 'pin_operation_ids': [first['id']]})
    assert response.status_code == 200, response.text
    pinned_run = response.json()['comparison']['optimized']
    assert pinned_run['provenance']['operation_pins']['source_operation_ids'] == [first['id']]
    pinned_id = pinned_run['schedule_version_id']
    pinned_ops = client.get(f'/api/schedules/{pinned_id}').json()['operations']
    pinned = next(op for op in pinned_ops if op['work_order_id'] == first['work_order_id'])
    assert (pinned['start_hour'], pinned['end_hour']) == (first['start_hour'], first['end_hour'])
    assert all(op['batch_id'] is None for op in pinned_ops)

    outage = {'resource_id': 'continuous-lane', 'start_hour': 0.5, 'end_hour': 1.5}
    response = client.post('/api/schedule/simulate', json={
        'save_name': 'Lane outage', 'resource_outages': [outage], 'time_limit_seconds': 1,
    }, headers={'Idempotency-Key': 'continuous-furnace-outage'})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert len(saved['gantt']) == 3
    assert all(op['start_hour'] >= outage['end_hour'] for op in saved['gantt'])

    assert client.post(import_resources, json={'rows': [{**furnace, 'continuous_feed_mins': None}]}).json()['updated'] == 1
    replay = client.post('/api/schedule/replay', json={'schedule_id': saved['saved_scenario']['id']})
    assert replay.status_code == 200, replay.text
    assert replay.json()['replayed_scenario']['same_snapshot'] is True
    assert replay.json()['provenance']['continuous_furnace_resource_ids'] == ['continuous-lane']
    assert all(op['batch_id'] is None for op in replay.json()['gantt'])


def test_continuous_debinding_requires_stage_recipe_and_replays(client, monkeypatch):
    monkeypatch.setenv('INDOFLOW_PLANNING_STEP_MINUTES', '5')
    line = {
        'resource_id': 'continuous-debinding', 'name': 'Debinding line', 'plant': 'Lane plant',
        'stage': 'Debinding', 'capacity_units': 10, 'continuous_feed_mins': 20,
        'alloy_compatibility': ['CoCrMo'], 'recipe_compatibility': ['DEB-A'],
    }
    import_resources = '/api/import/resources'
    response = client.post(import_resources, json={'rows': [
        line,
        {**line, 'resource_id': 'batch-debinding', 'name': 'Batch debinder', 'continuous_feed_mins': None},
        {**line, 'resource_id': 'bad-continuous-stage', 'stage': 'Finishing'},
    ]})
    assert response.status_code == 200, response.text
    assert (response.json()['created'], response.json()['rejected']) == (2, 1)
    response = client.post('/api/import/calendar', json={'rows': [
        {'resource_id': 'batch-debinding', 'blackout_windows': [[0, 10]]},
    ]})
    assert response.status_code == 200, response.text

    columns = ('wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,'
               'process_route,debinding_recipe_id,debinding_cycle_mins\n')
    body = columns + ''.join(
        f'DEB-{i},DEB-SKU,Lane plant,Medical,CoCrMo,4,100,Debinding,Debinding,DEB-A,60\n'
        for i in range(3)
    )
    body += 'DEB-LEGACY,LEGACY,Lane plant,Medical,CoCrMo,4,100,Debinding,Debinding,,60\n'
    body += 'DEB-BAD,BAD,Lane plant,Medical,CoCrMo,4,100,Debinding,Debinding,DEB-B,60\n'
    response = client.post('/api/import/erp-csv', content=body)
    assert response.status_code == 200, response.text
    assert (response.json()['created'], response.json()['rejected']) == (4, 1), response.text

    response = client.post('/api/schedule/simulate', json={
        'save_name': 'Debinding lane replay', 'time_limit_seconds': 1,
    }, headers={'Idempotency-Key': 'debinding-replay'})
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved['provenance']['continuous_furnace_resource_ids'] == ['continuous-debinding']
    lane_ops = [op for op in saved['gantt'] if op['resource_id'] == 'continuous-debinding']
    assert len(lane_ops) == 3
    assert all(op['stage'] == 'Debinding' and op['batch_id'] is None for op in lane_ops)
    assert sorted(op['start_hour'] for op in lane_ops) == pytest.approx([0, 1 / 3, 1])
    batch_op, = [op for op in saved['gantt'] if op['resource_id'] == 'batch-debinding']
    assert batch_op['wo_number'] == 'DEB-LEGACY'

    assert client.post(import_resources, json={'rows': [{**line, 'continuous_feed_mins': None}]}).json()['updated'] == 1
    replay = client.post('/api/schedule/replay', json={'schedule_id': saved['saved_scenario']['id']})
    assert replay.status_code == 200, replay.text
    assert replay.json()['replayed_scenario']['same_snapshot'] is True
    assert replay.json()['provenance']['continuous_furnace_resource_ids'] == ['continuous-debinding']


def test_import_multi_recipe_continuous_furnace(client):
    response = client.post('/api/import/resources', json={'rows': [{
        'resource_id': 'continuous-multiple', 'name': 'Two-recipe lane', 'plant': 'Lane plant',
        'stage': 'Sintering', 'capacity_units': 10, 'continuous_feed_mins': 20,
        'alloy_compatibility': ['CoCrMo'], 'recipe_compatibility': ['A', 'B'],
        'setup_changeover_mins': 30,
    }]})
    assert response.status_code == 200, response.text
    assert (response.json()['created'], response.json()['rejected']) == (1, 0)
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute(
            "SELECT setup_changeover_mins FROM resources WHERE id = 'continuous-multiple'"
        ).fetchone() == (30,)


@pytest.mark.parametrize('step', [1, 5])
def test_minute_schedule_pin_and_replay_keep_their_grid(client, monkeypatch, step):
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        order_id, part_id = connection.execute(
            "SELECT id, part_id FROM work_orders WHERE current_stage = 'Finishing' "
            "AND status NOT IN ('COMPLETED', 'CANCELLED', 'QUALITY_HOLD') ORDER BY id LIMIT 1"
        ).fetchone()
        connection.execute("UPDATE work_orders SET status = 'COMPLETED' WHERE id != ?", (order_id,))
        connection.execute("UPDATE work_orders SET quantity = 1 WHERE id = ?", (order_id,))
        connection.execute("UPDATE parts SET cycle_times_mins = json_set(cycle_times_mins, '$.Finishing', 10) "
                           "WHERE id = ?", (part_id,))

    monkeypatch.setenv('INDOFLOW_PLANNING_STEP_MINUTES', str(step))
    optimize = '/api/schedule/optimize'
    response = client.post(optimize, json={'time_limit_seconds': 1})
    assert response.status_code == 200, response.text
    selected = response.json()['comparison']['optimized']
    assert selected['provenance']['planning_step_minutes'] == step
    schedule = client.get(f"/api/schedules/{selected['schedule_version_id']}").json()
    operation, = schedule['operations']
    assert operation['end_hour'] - operation['start_hour'] == pytest.approx(1 / 6)
    pin = {'pin_operation_ids': [operation['id']], 'time_limit_seconds': 1}
    response = client.post(optimize, json=pin)
    assert response.status_code == 200, response.text
    pin_id = response.json()['comparison']['optimized']['schedule_version_id']
    pinned, = client.get(f'/api/schedules/{pin_id}').json()['operations']
    assert (pinned['start_hour'], pinned['end_hour']) == (operation['start_hour'], operation['end_hour'])

    tick_hours = step / 60
    freeze = {'source_schedule_id': selected['schedule_version_id'], 'before_hour': 0.5 / 60}
    rejected = client.post(optimize, json={'freeze_window': freeze})
    assert rejected.status_code == 422 and f'{step}-minute' in rejected.json()['detail']
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute('UPDATE scheduled_operations SET start_hour = ? WHERE id = ?',
                           (round(tick_hours, 9), operation['id']))
    freeze['before_hour'] = tick_hours
    boundary = client.post(optimize, json={'freeze_window': freeze})
    assert boundary.status_code == 422 and 'No operations start before' in boundary.json()['detail']
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute('UPDATE scheduled_operations SET start_hour = ? WHERE id = ?', (operation['start_hour'], operation['id']))
    freeze['before_hour'] = (round(operation['start_hour'] / tick_hours) + 1) * tick_hours
    response = client.post(optimize, json={'freeze_window': freeze, 'time_limit_seconds': 1})
    assert response.status_code == 200, response.text
    assert response.json()['comparison']['optimized']['provenance']['operation_pins'] == {
        'source_schedule_id': selected['schedule_version_id'], 'source_operation_ids': [operation['id']],
        'freeze_before_hour': round(freeze['before_hour'], 9),
    }

    simulate = '/api/schedule/simulate'
    assert client.get('/api/catalog').json()['planning_step_minutes'] == step
    outage = {'resource_id': operation['resource_id'], 'start_hour': tick_hours, 'end_hour': 2 * tick_hours}
    override = {'work_order_id': order_id, 'due_date_hours': -tick_hours}
    for collection, values, field in (
        ('resource_outages', outage, 'start_hour'), ('order_overrides', override, 'due_date_hours'),
    ):
        rejected = client.post(simulate, json={collection: [{**values, field: 0.5 / 60}]})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()['detail'] == [{
            'loc': ['body', collection, 0, field], 'msg': f'Use {step}-minute steps',
        }]
    scenario = {'resource_outages': [outage], 'order_overrides': [override], 'time_limit_seconds': 1}
    response = client.post(simulate, json={**scenario, 'save_name': 'Fine-grid replay'},
                           headers={'Idempotency-Key': 'fine-grid-replay'})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['provenance']['planning_step_minutes'] == step
    assert result['scenario_inputs']['resource_outages'] == [{
        **outage, 'start_hour': round(tick_hours, 9), 'end_hour': round(2 * tick_hours, 9),
    }]
    assert result['scenario_inputs']['order_overrides'] == [{**override, 'due_date_hours': round(-tick_hours, 9)}]
    scenario_operation, = result['gantt']
    if scenario_operation['resource_id'] == outage['resource_id']:
        assert scenario_operation['start_hour'] >= round(2 * tick_hours, 9)
    saved_id = result['saved_scenario']['id']
    monkeypatch.setenv('INDOFLOW_PLANNING_STEP_MINUTES', '15')
    assert client.get('/api/catalog').json()['planning_step_minutes'] == 15
    rejected = client.post(simulate, json=scenario)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()['detail'][0]['msg'] == 'Use 15-minute steps'
    rejected = client.post(optimize, json=pin)
    assert rejected.status_code == 409, rejected.text
    assert 'planning resolution' in rejected.json()['detail']
    assert client.post(optimize, json={'time_limit_seconds': 1}).json()[
        'comparison']['optimized']['provenance']['planning_step_minutes'] == 15

    replay = client.post('/api/schedule/replay', json={'schedule_id': saved_id})
    assert replay.status_code == 200, replay.text
    assert replay.json()['scenario_inputs'] == result['scenario_inputs']
    assert replay.json()['provenance']['planning_step_minutes'] == step
    assert replay.json()['provenance']['reference']['planning_step_minutes'] == step
    assert replay.json()['provenance']['scenario']['planning_step_minutes'] == step


def test_optimize_preserves_a_pinned_operation_and_rejects_a_changed_snapshot(client):
    assert client.post('/api/seed').status_code == 200
    database = client.app.state.database_path
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE work_orders SET status = 'COMPLETED' WHERE id NOT IN ("
            "SELECT id FROM work_orders WHERE current_stage = 'Finishing' AND status != 'COMPLETED' "
            "ORDER BY id LIMIT 3)"
        )
    endpoint = '/api/schedule/optimize'
    initial = client.post(endpoint, json={'time_limit_seconds': 3})
    assert initial.status_code == 200, initial.text
    source_id = initial.json()['comparison']['optimized']['schedule_version_id']
    source = client.get(f'/api/schedules/{source_id}').json()
    operation = next(op for op in source['operations'] if op['stage'] == 'Finishing')
    delay = max(op['end_hour'] for op in source['operations']) + 10 - operation['start_hour']
    with sqlite3.connect(database) as connection:
        connection.execute(
            'UPDATE scheduled_operations SET start_hour = start_hour + ?, end_hour = end_hour + ? WHERE id = ?',
            (delay, delay, operation['id']),
        )
    payload = {'time_limit_seconds': 3, 'pin_operation_ids': [operation['id']]}
    headers = {'Idempotency-Key': 'pin-operations-test'}
    response = client.post(endpoint, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    comparison = response.json()['comparison']
    assert 'operation_pins' not in comparison['baseline']['provenance']
    optimized = comparison['optimized']
    assert optimized['provenance']['operation_pins'] == {
        'source_schedule_id': source_id, 'source_operation_ids': [operation['id']],
    }
    result = client.get(f"/api/schedules/{optimized['schedule_version_id']}").json()
    actual = next(op for op in result['operations'] if op['work_order_id'] == operation['work_order_id'])
    assert (actual['stage'], actual['resource_id'], actual['start_hour'], actual['end_hour']) == (
        operation['stage'], operation['resource_id'], operation['start_hour'] + delay, operation['end_hour'] + delay,
    )
    assert client.post(endpoint, json=payload, headers=headers).json() == response.json()
    rejected = client.post(endpoint, json={'freeze_window': {'source_schedule_id': source_id, 'before_hour': 1 / 12}})
    assert rejected.status_code == 422 and '15-minute' in rejected.json()['detail']
    assert client.post(endpoint, json={'pin_operation_ids': [operation['id']] * 2}).status_code == 422
    with sqlite3.connect(database) as connection:
        connection.execute('UPDATE work_orders SET due_date_hours = due_date_hours + 1 WHERE id = ?',
                           (operation['work_order_id'],))
    stale = client.post(endpoint, json=payload)
    assert stale.status_code == 409, stale.text
    with sqlite3.connect(database) as connection:
        assert connection.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0] == 4


def test_optimize_freezes_complete_cutoff_and_rejects_invalid_windows(client):
    assert client.post('/api/seed').status_code == 200
    database = client.app.state.database_path
    with sqlite3.connect(database) as connection:
        connection.execute(
            "UPDATE work_orders SET status = 'COMPLETED' WHERE id NOT IN ("
            "SELECT id FROM work_orders WHERE current_stage = 'Finishing' AND status != 'COMPLETED' "
            "ORDER BY id LIMIT 3)"
        )
    endpoint = '/api/schedule/optimize'
    source_run = client.post(endpoint, json={'time_limit_seconds': 3})
    assert source_run.status_code == 200, source_run.text
    source_id = source_run.json()['comparison']['optimized']['schedule_version_id']
    operations = client.get(f'/api/schedules/{source_id}').json()['operations']
    operations.sort(key=lambda op: (op['start_hour'], op['id']))
    assert len(operations) == 3
    before_hour = max(op['end_hour'] for op in operations) + 1
    boundary_op = operations.pop()
    duration = boundary_op['end_hour'] - boundary_op['start_hour']
    with sqlite3.connect(database) as connection:
        connection.execute(
            'UPDATE scheduled_operations SET start_hour = ?, end_hour = ? WHERE id = ?',
            (before_hour, before_hour + duration, boundary_op['id']),
        )
    payload = {'freeze_window': {'source_schedule_id': source_id, 'before_hour': before_hour}}
    headers = {'Idempotency-Key': 'freeze-window-test'}
    response = client.post(endpoint, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    optimized = response.json()['comparison']['optimized']
    assert optimized['provenance']['operation_pins'] == {
        'source_schedule_id': source_id,
        'source_operation_ids': [op['id'] for op in operations],
        'freeze_before_hour': before_hour,
    }
    result = client.get(f"/api/schedules/{optimized['schedule_version_id']}").json()
    actual = {op['work_order_id']: op for op in result['operations']}
    for operation in operations:
        for field in ('resource_id', 'start_hour', 'end_hour'):
            assert actual[operation['work_order_id']][field] == operation[field]
    assert client.post(endpoint, json=payload, headers=headers).json() == response.json()
    assert client.post(endpoint, json={**payload, 'pin_operation_ids': [operations[0]['id']]}).status_code == 422
    with sqlite3.connect(database) as connection:
        connection.execute('UPDATE scheduled_operations SET batch_id = ? WHERE id = ?', ('batch', operations[0]['id']))
    batch = client.post(endpoint, json=payload)
    assert batch.status_code == 422 and 'batch' in batch.json()['detail']
    with sqlite3.connect(database) as connection:
        connection.execute('UPDATE scheduled_operations SET batch_id = NULL WHERE id = ?', (operations[0]['id'],))
        connection.executemany(
            'INSERT INTO scheduled_operations (id, schedule_version_id, work_order_id, resource_id, '
            'stage, start_hour, end_hour, is_late) SELECT ?, schedule_version_id, work_order_id, '
            'resource_id, stage, start_hour, end_hour, is_late FROM scheduled_operations WHERE id = ?',
            [(f'overflow-{index}', operations[0]['id']) for index in range(2999)],
        )
    overflow = client.post(endpoint, json=payload)
    assert overflow.status_code == 422 and 'more than 3000' in overflow.json()['detail']
    with sqlite3.connect(database) as connection:
        connection.execute('UPDATE work_orders SET due_date_hours = due_date_hours + 1 WHERE id = ?',
                           (operations[0]['work_order_id'],))
    assert client.post(endpoint, json=payload).status_code == 409
    with sqlite3.connect(database) as connection:
        assert connection.execute('SELECT COUNT(*) FROM schedule_versions').fetchone()[0] == 4


def test_optimize_preserves_a_saved_furnace_cohort_and_enforces_its_limit(client):
    assert client.post('/api/seed').status_code == 200
    database = client.app.state.database_path
    with sqlite3.connect(database) as connection:
        orders = connection.execute(
            "SELECT w.id FROM work_orders w JOIN parts p ON p.id = w.part_id "
            "WHERE w.status != 'COMPLETED' AND w.current_stage IN ('Molding', 'Debinding', 'Sintering') "
            "AND (w.plant, p.sintering_recipe_id) = ("
            "SELECT w2.plant, p2.sintering_recipe_id FROM work_orders w2 JOIN parts p2 ON p2.id = w2.part_id "
            "WHERE w2.status != 'COMPLETED' AND w2.current_stage IN ('Molding', 'Debinding', 'Sintering') "
            "GROUP BY w2.plant, p2.sintering_recipe_id HAVING COUNT(*) >= 2 "
            "ORDER BY w2.plant, p2.sintering_recipe_id LIMIT 1) ORDER BY w.id LIMIT 2"
        ).fetchall()
        assert len(orders) == 2
        ids = tuple(row[0] for row in orders)
        connection.execute("UPDATE work_orders SET status = 'COMPLETED' WHERE id NOT IN (?, ?)", ids)
        connection.execute(
            "UPDATE work_orders SET current_stage = 'Sintering', locked_resource_id = NULL, locked_until_hour = 0 "
            "WHERE id IN (?, ?)", ids,
        )
    endpoint = '/api/schedule/optimize'
    result = client.post(endpoint, json={'time_limit_seconds': 3})
    assert result.status_code == 200, result.text
    comparison = result.json()['comparison']

    def sintering(schedule_id):
        return [
            row for row in client.get(f'/api/schedules/{schedule_id}').json()['operations']
            if row['stage'] == 'Sintering'
        ]

    def placement(row):
        return row['resource_id'], row['start_hour'], row['end_hour']

    # Too much for one furnace together, so this plan needs two runs.
    with sqlite3.connect(database) as connection:
        capacities = connection.execute("SELECT capacity_units, id FROM resources WHERE stage = 'Sintering'").fetchall()
        capacity = max(row[0] for row in capacities)
        quantities = connection.execute('SELECT quantity, id FROM work_orders WHERE id IN (?, ?)', ids).fetchall()
        connection.execute('UPDATE work_orders SET quantity = ? WHERE id = ?', (capacity, ids[0]))
        connection.execute("UPDATE resources SET capacity_units = ? WHERE stage = 'Sintering'", (capacity,))
    separate = client.post(endpoint, json={'time_limit_seconds': 3})
    assert separate.status_code == 200, separate.text

    for name, plans in (('optimized', separate.json()['comparison']), ('baseline', comparison), ('optimized', comparison)):
        if plans is comparison:
            with sqlite3.connect(database) as connection:
                connection.executemany('UPDATE work_orders SET quantity = ? WHERE id = ?', quantities)
                connection.executemany('UPDATE resources SET capacity_units = ? WHERE id = ?', capacities)
        source_id = plans[name]['schedule_version_id']
        first, second = sintering(source_id)
        same_cycle = plans is comparison
        assert (placement(first) == placement(second)) == same_cycle
        response = client.post(endpoint, json={'pin_operation_ids': [first['id']], 'time_limit_seconds': 3})
        assert response.status_code == 200, response.text
        run = response.json()['comparison']['optimized']
        assert run['provenance']['operation_pins']['source_operation_ids'] == (
            [first['id'], second['id']] if same_cycle else [first['id']]
        )
        actual = {row['work_order_id']: row for row in sintering(run['schedule_version_id'])}
        assert placement(actual[first['work_order_id']]) == placement(first)
        assert (actual[first['work_order_id']]['batch_id'] == actual[second['work_order_id']]['batch_id']) == same_cycle
        if same_cycle:
            assert placement(actual[second['work_order_id']]) == placement(second)

    source_id = comparison['optimized']['schedule_version_id']
    first, second = sintering(source_id)
    cutoff = first['start_hour'] + 0.25
    frozen = client.post(endpoint, json={
        'freeze_window': {'source_schedule_id': source_id, 'before_hour': cutoff},
        'time_limit_seconds': 3,
    })
    assert frozen.status_code == 200, frozen.text
    run = frozen.json()['comparison']['optimized']
    assert set(run['provenance']['operation_pins']['source_operation_ids']) >= {first['id'], second['id']}
    assert {placement(row) for row in sintering(run['schedule_version_id'])} == {placement(first)}

    with sqlite3.connect(database) as connection:
        connection.executemany(
            'INSERT INTO scheduled_operations (id, schedule_version_id, work_order_id, resource_id, '
            'stage, start_hour, end_hour, batch_id, is_late) '
            'SELECT ?, schedule_version_id, work_order_id, resource_id, stage, start_hour, end_hour, batch_id, is_late '
            'FROM scheduled_operations WHERE id = ?',
            [(f'cycle-overflow-{index}', first['id']) for index in range(99)],
        )
    overflow = client.post(endpoint, json={'pin_operation_ids': [first['id']]})
    assert overflow.status_code == 422 and 'more than 100' in overflow.json()['detail']


def test_large_schedule_keeps_pins_and_expanded_freeze_windows(client):
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            "INSERT INTO work_orders (id, wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, locked_until_hour, stage_transfers) "
            "SELECT 'extra-' || id, 'extra-' || wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, locked_until_hour, stage_transfers FROM work_orders"
        )
    endpoint = '/api/schedule/optimize'
    initial = client.post(endpoint, json={})
    assert initial.status_code == 200, initial.text
    baseline = initial.json()['comparison']['baseline']
    source_id = baseline['schedule_version_id']
    source = client.get(f'/api/schedules/{source_id}').json()['operations']
    molding_orders = {row['work_order_id'] for row in source if row['stage'] == 'Molding'}
    kiln = next(row for row in source if row['stage'] == 'Sintering' and row['work_order_id'] in molding_orders)
    cycle = [row for row in source if row['batch_id'] == kiln['batch_id']]
    predecessors = [row for row in source if row['work_order_id'] == kiln['work_order_id']
                    and row['end_hour'] <= kiln['start_hour']]
    cutoff = sorted(row['start_hour'] for row in source)[30] + 0.25
    frozen = [row for row in source if row['start_hour'] < cutoff]
    assert len(frozen) > 20
    explicit = [row for row in source if row['stage'] == 'Molding'][:100]
    assert len(explicit) == 100
    assert client.post(endpoint, json={'pin_operation_ids': [row['id'] for row in explicit] + ['overflow']}).status_code == 422

    for payload, requested, retained in (
        ({'pin_operation_ids': [kiln['id']]}, cycle, cycle + predecessors),
        ({'pin_operation_ids': [row['id'] for row in explicit]}, explicit, explicit),
        ({'freeze_window': {'source_schedule_id': source_id, 'before_hour': cutoff}}, frozen, frozen),
    ):
        response = client.post(endpoint, json=payload)
        assert response.status_code == 200, response.text
        run = response.json()['comparison']['optimized']
        assert run['solver_status'] == 'HEURISTIC_SCALE_FALLBACK'
        assert run['dispatch_candidates'] >= 2
        assert run['dispatch_retained_operations'] >= len(retained)
        assert 0 < run['provenance']['objective_lower_bound'] <= run['provenance']['objective_value']
        assert 0 <= run['provenance']['optimality_gap_pct'] <= 100
        assert set(run['provenance']['operation_pins']['source_operation_ids']) == {row['id'] for row in requested}
        operations = client.get(f"/api/schedules/{run['schedule_version_id']}").json()['operations']
        actual = {(row['work_order_id'], row['stage']): row for row in operations}
        assert len(operations) == len(source)
        for row in retained:
            placement = actual[row['work_order_id'], row['stage']]
            for field in ('resource_id', 'start_hour', 'end_hour', 'batch_id'):
                assert placement[field] == row[field]

    with sqlite3.connect(client.app.state.database_path) as connection:
        unrelated = next(row for row in reversed(source) if row['work_order_id'] != kiln['work_order_id'])
        connection.execute('DELETE FROM scheduled_operations WHERE id = ?', (unrelated['id'],))
    invalid = client.post(endpoint, json={'pin_operation_ids': [kiln['id']]})
    assert invalid.status_code == 422
    assert invalid.json()['detail'] == 'The saved pin source failed schedule validation'


def test_optimize_can_freeze_three_thousand_operations(client, monkeypatch):
    import solver

    monkeypatch.setattr(solver, 'CP_SAT_MODEL_UNIT_BUDGET', 0)
    assert client.post('/api/seed').status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        order_id = connection.execute(
            "SELECT id FROM work_orders WHERE current_stage = 'Finishing' AND plant = 'Plant-A' LIMIT 1"
        ).fetchone()[0]
        connection.execute("UPDATE work_orders SET status = 'COMPLETED' WHERE id != ?", (order_id,))
        connection.execute(
            "UPDATE work_orders SET quantity = 1, status = 'QUEUED', locked_until_hour = 0, "
            "locked_resource_id = NULL WHERE id = ?", (order_id,),
        )
        connection.executemany(
            "INSERT INTO work_orders (id, wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, locked_until_hour, stage_transfers) "
            "SELECT ?, ?, part_id, plant, quantity, due_date_hours, priority, current_stage, status, "
            "wip_age_hours, locked_until_hour, stage_transfers FROM work_orders WHERE id = ?",
            [(f'finishing-{index}', f'finishing-{index}', order_id) for index in range(2999)],
        )

    endpoint = '/api/schedule/optimize'
    first = client.post(endpoint, json={})
    assert first.status_code == 200, first.text
    source_id = first.json()['comparison']['optimized']['schedule_version_id']
    source = client.get(f'/api/schedules/{source_id}').json()['operations']
    assert len(source) == 3000
    cutoff = max(row['start_hour'] for row in source) + 0.25
    frozen = client.post(endpoint, json={'freeze_window': {'source_schedule_id': source_id, 'before_hour': cutoff}})
    assert frozen.status_code == 200, frozen.text
    run = frozen.json()['comparison']['optimized']
    assert run['dispatch_retained_operations'] == 3000
    result = client.get(f"/api/schedules/{run['schedule_version_id']}").json()['operations']
    fields = ('work_order_id', 'resource_id', 'start_hour', 'end_hour')
    assert {tuple(row[field] for field in fields) for row in result} == {
        tuple(row[field] for field in fields) for row in source
    }


def test_scenario_validates_overrides_and_does_not_persist(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200
    before_versions = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT COUNT(*) FROM schedule_versions"
    ).fetchone()[0]
    response = client.post("/api/schedule/simulate", json={
        "down_resource_ids": ["CNC-3"],
        "rush_order_ids": ["wo-0001"],
        "demand_spike_pct": 10,
        "time_limit_seconds": 0.1,
        "objective_profile": "due_dates",
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["gantt"]) > 0
    assert result["scenario_inputs"]["rush_order_ids"] == ["wo-0001"]
    for provenance in (result["provenance"]["reference"], result["provenance"]["scenario"]):
        assert provenance["objective_profile"] == "due_dates"
        assert provenance["feasible"] is True and provenance["validation"]["passed"] is True
        if provenance["solver_status"] == "HEURISTIC_FALLBACK":
            assert provenance["objective_lower_bound"] is None
            assert provenance["optimality_gap_pct"] is None
    outages = {family["id"]: family["checked"] for family in result["provenance"]["scenario"]["validation"]["rule_families"]}
    assert outages["resource_outages"] == result["provenance"]["scenario"]["validation"]["operations_checked"] > 0
    assert client.post("/api/schedule/simulate", json={"down_resource_ids": ["missing"]}).status_code == 422
    assert client.post("/api/schedule/simulate", json={"demand_spike_pct": 400}).status_code == 422
    after_versions = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT COUNT(*) FROM schedule_versions"
    ).fetchone()[0]
    assert after_versions == before_versions


def test_prospective_order_promise_checks_capacity_without_persisting(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        work_order_count = connection.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
        schedule_version_count = connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0]
        candidates = connection.execute(
            "SELECT DISTINCT p.sku_code, w.plant FROM work_orders w JOIN parts p ON p.id = w.part_id "
            "ORDER BY p.sku_code, w.plant"
        ).fetchall()

    # Quotes stay at one plant that can run the whole route; use the first registered pair that can.
    for sku, plant in candidates:
        response = client.post("/api/schedule/promise", json={
            "sku_code": sku.lower(),
            "plant": plant,
            "quantity": 10,
            "requested_due_hours": 120,
            "priority": 3,
            "time_limit_seconds": 0.1,
        })
        if response.status_code == 200:
            break
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["estimate_only"] is True
    assert result["not_a_customer_quote"] is True
    assert result["planned_completion_hours"] > 0
    assert result["on_time"] == (result["planned_completion_hours"] <= 120)
    assert result["operations"]
    assert "price" in result["limitations"][0]
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == work_order_count
        assert connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0] == schedule_version_count


def test_prospective_order_promise_rejects_unknown_part_and_plant(client):
    assert client.post("/api/seed").status_code == 200
    base_request = {
        "sku_code": "UNKNOWN-SKU",
        "plant": "Plant-A",
        "quantity": 10,
        "requested_due_hours": 120,
        "priority": 3,
    }
    assert client.post("/api/schedule/promise", json=base_request).status_code == 422
    base_request["sku_code"] = client.get("/api/catalog").json()["work_orders"][0]["sku_code"]
    base_request["plant"] = "UNREGISTERED"
    assert client.post("/api/schedule/promise", json=base_request).status_code == 422


def test_production_event_ledger_is_idempotent_and_traceable(client):
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        wo_number, plant, quantity, stage, status = connection.execute(
            """SELECT wo_number, plant, quantity, current_stage, status FROM work_orders
               WHERE status NOT IN ('COMPLETED', 'QUALITY_HOLD') LIMIT 1"""
        ).fetchone()
        resource_id = connection.execute(
            "SELECT id FROM resources WHERE stage = ? AND plant = ? AND status = 'ACTIVE' LIMIT 1",
            (stage, plant),
        ).fetchone()[0]

    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200, optimized.text
    events = {
        "events": [
            {
                "source": "sample-mes",
                "external_event_id": "evt-start-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "STARTED",
                "event_at": "2026-12-07T01:00:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
            },
            {
                "source": "sample-mes",
                "external_event_id": "evt-inspect-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "INSPECTION_RECORDED",
                "event_at": "2026-12-07T01:30:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
                "readings": [{
                    "characteristic": "sample dimension A",
                    "measured_value": 10.02,
                    "unit": "mm",
                    "nominal_value": 10.0,
                    "lower_limit": 9.9,
                    "upper_limit": 10.1,
                }],
            },
            {
                "source": "sample-mes",
                "external_event_id": "evt-complete-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "COMPLETED",
                "event_at": "2026-12-07T02:00:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
            },
        ]
    }
    imported = client.post("/api/import/production-events", json=events)
    assert imported.status_code == 200, imported.text
    assert imported.json()["accepted_count"] == 3
    assert imported.json()["duplicate_count"] == 0
    assert imported.json()["work_order_state_changed"] is False

    replay = client.post("/api/import/production-events", json=events)
    assert replay.status_code == 200, replay.text
    assert replay.json()["accepted_count"] == 0
    assert replay.json()["duplicate_count"] == 3

    trace = client.get(f"/api/work-orders/{wo_number}/traceability")
    assert trace.status_code == 200, trace.text
    data = trace.json()
    assert data["schedule"]["schedule_version_id"]
    assert data["schedule"]["planning_origin_at"]
    assert data["schedule"]["operations"]
    stage_plan = next(item for item in data["schedule"]["operations"] if item["stage"] == stage)
    assert stage_plan["actual_start_at"] == "2026-12-07T01:00:00Z"
    assert stage_plan["actual_completion_at"] == "2026-12-07T02:00:00Z"
    assert stage_plan["start_variance_hours"] is not None
    assert len(data["events"]) == 3
    assert data["events"][1]["readings"][0]["measured_value"] == 10.02
    assert data["automatic_release"] is False
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT status, current_stage FROM work_orders WHERE wo_number = ?", (wo_number,)
        ).fetchone() == (status, stage)

    conflicting = {"events": [{**events["events"][0], "quantity": min(quantity, 10) - 1}]}
    conflict = client.post("/api/import/production-events", json=conflicting)
    assert conflict.status_code == 409
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM production_events").fetchone()[0] == 0


def test_production_event_import_validates_references_and_timezone(client):
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        wo_number, stage = connection.execute(
            "SELECT wo_number, current_stage FROM work_orders WHERE status = 'QUEUED' LIMIT 1"
        ).fetchone()
    event = {
        "source": "sample-mes",
        "external_event_id": "evt-invalid-001",
        "wo_number": wo_number,
        "stage": stage,
        "event_type": "STARTED",
        "event_at": "2026-12-07T01:00:00",
    }
    assert client.post("/api/import/production-events", json={"events": [event]}).status_code == 422
    event["event_at"] = "2026-12-07T01:00:00Z"
    valid_first = {**event, "external_event_id": "evt-valid-before-invalid"}
    invalid_second = {**event, "external_event_id": "evt-invalid-stage", "stage": "Unregistered Stage"}
    invalid_stage = client.post("/api/import/production-events", json={"events": [valid_first, invalid_second]})
    assert invalid_stage.status_code == 422
    # The part has no route of its own, and the default route has no inspection stage.
    inspected = {**event, "external_event_id": "evt-inspection", "stage": "Quality Inspection"}
    unplanned = client.post("/api/import/production-events", json={"events": [inspected]})
    assert unplanned.status_code == 422, unplanned.text
    assert "not in the registered route" in unplanned.json()["detail"]
    assert client.get("/api/work-orders/NOT-A-WO/traceability").status_code == 404
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM production_events").fetchone()[0] == 0
    event["event_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    future_timestamp = client.post("/api/import/production-events", json={"events": [event]})
    assert future_timestamp.status_code == 422


def test_simulation_keeps_locked_wip_and_excludes_quality_hold(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        locked_order_id, locked_plant = connection.execute(
            """SELECT w.id, w.plant FROM work_orders w JOIN parts p ON p.id = w.part_id
               WHERE p.requires_machining = 1 LIMIT 1"""
        ).fetchone()
        locked_resource_id = connection.execute(
            "SELECT id FROM resources WHERE stage = 'CNC Machining' AND plant = ? ORDER BY id LIMIT 1",
            (locked_plant,),
        ).fetchone()[0]
        held_order_id = connection.execute(
            "SELECT id FROM work_orders WHERE id != ? LIMIT 1", (locked_order_id,)
        ).fetchone()[0]
        connection.execute(
            "UPDATE work_orders SET current_stage = 'CNC Machining', locked_resource_id = ?, locked_until_hour = 12 WHERE id = ?",
            (locked_resource_id, locked_order_id),
        )
        connection.execute(
            "UPDATE work_orders SET status = 'QUALITY_HOLD' WHERE id = ?", (held_order_id,)
        )

    response = client.post("/api/schedule/simulate", json={"time_limit_seconds": 0.1})
    assert response.status_code == 200, response.text
    operations = response.json()["gantt"]
    assert held_order_id not in {operation["work_order_id"] for operation in operations}
    cnc = next(
        operation for operation in operations
        if operation["work_order_id"] == locked_order_id and operation["stage"] == "CNC Machining"
    )
    assert cnc["resource_id"] == locked_resource_id
    assert cnc["start_hour"] >= 12

    outage = {
        "resource_id": locked_resource_id,
        "start_hour": cnc["start_hour"] - 0.25,
        "end_hour": cnc["end_hour"] + 1,
    }
    with sqlite3.connect(database_path) as connection:
        calendar = connection.execute(
            "SELECT blackout_windows FROM resources WHERE id = ?", (locked_resource_id,)
        ).fetchone()
    changed = client.post(
        "/api/schedule/simulate", json={"resource_outages": [outage], "time_limit_seconds": 0.1}
    )
    assert changed.status_code == 200, changed.text
    result = changed.json()
    assert result["scenario_inputs"]["resource_outages"] == [outage]
    assert result["provenance"]["input_snapshot_id"] == response.json()["provenance"]["input_snapshot_id"]
    assert all(
        operation["end_hour"] <= outage["start_hour"] or operation["start_hour"] >= outage["end_hour"]
        for operation in result["gantt"]
        if operation["resource_id"] == locked_resource_id
    )
    assert any(
        operation["work_order_id"] == locked_order_id
        and operation["resource_id"] == locked_resource_id
        and operation["start_hour"] >= outage["end_hour"]
        for operation in result["gantt"]
    )
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT blackout_windows FROM resources WHERE id = ?", (locked_resource_id,)
        ).fetchone() == calendar
    for inputs in (
        {"resource_outages": [{**outage, "end_hour": outage["start_hour"]}]},
        {"resource_outages": [{**outage, "start_hour": outage["start_hour"] + 0.1}]},
        {"resource_outages": [{**outage, "resource_id": "missing-machine"}]},
        {"resource_outages": [outage], "down_resource_ids": [locked_resource_id]},
    ):
        assert client.post("/api/schedule/simulate", json=inputs).status_code == 422


def test_incomplete_part_master_is_rejected_before_solver_runs(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        part_id = connection.execute(
            """SELECT w.part_id FROM work_orders w
               WHERE w.status NOT IN ('COMPLETED', 'QUALITY_HOLD') LIMIT 1"""
        ).fetchone()[0]
        connection.execute("UPDATE parts SET cycle_times_mins = '{}' WHERE id = ?", (part_id,))

    response = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert response.status_code == 409
    assert "cycle time" in response.json()["detail"]
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0] == 0


def test_production_events_follow_planned_transfers_and_reject_extreme_times(client):
    assert client.post("/api/seed?profile=compact").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        number, plant = db.execute(
            "SELECT wo_number, plant FROM work_orders WHERE stage_transfers IS NOT NULL LIMIT 1").fetchone()
        destination, origin = (db.execute(
            f"SELECT id FROM resources WHERE stage = 'CNC Machining' AND plant {operator} ? LIMIT 1", (plant,),
        ).fetchone()[0] for operator in ("!=", "="))
    event = {
        "source": "mes-transfer", "external_event_id": "cnc-1", "wo_number": number, "stage": "CNC Machining",
        "event_type": "STARTED", "event_at": "2026-01-01T00:00:00Z", "resource_id": destination,
    }
    path = "/api/import/production-events"
    accepted = client.post(path, json={"events": [event]})
    assert accepted.status_code == 200, accepted.text
    elsewhere = client.post(path, json={"events": [{**event, "external_event_id": "cnc-2", "resource_id": origin}]})
    assert elsewhere.status_code == 422 and "another plant" in elsewhere.json()["detail"]

    # The move is done and its transfer is dropped. Events from before it may still arrive or be sent again.
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET current_stage = 'CNC Machining', plant = 'Plant-B', stage_transfers = NULL "
                   "WHERE wo_number = ?", (number,))
        furnace, = db.execute("SELECT id FROM resources WHERE stage = 'Sintering' AND plant = ?", (plant,)).fetchone()
    late = {**event, "external_event_id": "sintering-1", "stage": "Sintering", "resource_id": furnace}
    batch = client.post(path, json={"events": [late, {**event, "external_event_id": "cnc-3"}, event]})
    assert batch.status_code == 200, batch.text
    assert (batch.json()["accepted_count"], batch.json()["duplicate_count"]) == (2, 1)
    elsewhere = client.post(path, json={"events": [{**event, "external_event_id": "cnc-4", "resource_id": origin}]})
    assert elsewhere.status_code == 422 and "another plant" in elsewhere.json()["detail"]

    for event_at in ("0001-01-01T00:00:00+05:00", "9999-12-31T23:00:00-05:00", "2026-01-01T00:00:00"):
        response = client.post(path, json={"events": [{**event, "external_event_id": "bad", "event_at": event_at}]})
        assert response.status_code == 422, (event_at, response.text)
    assert client.post("/api/seed").status_code == 200


def test_production_events_match_orders_in_any_letter_case_and_read_only_those_orders(client):
    path = "/api/import/production-events"
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        rows = db.execute("SELECT id, wo_number, current_stage FROM work_orders ORDER BY id LIMIT 7").fetchall()
        # Letters where Python casefold() and SQL lower() disagree; the third has an ASCII-only spelling.
        renamed = {"Stra\u00dfe-1": "STRASSE-1", "\u00c9CLAIR-2": " \u00e9clair-2 ", "\u212aILN-3": "kiln-3"}
        for (order_id, _, _), number in zip(rows, renamed):
            db.execute("UPDATE work_orders SET wo_number = ? WHERE id = ?", (number, order_id))
        # Two orders that differ only by letter case: the one stored last is used.
        for (order_id, _, _), number in zip(rows[3:5], ("Twin-4", "TWIN-4")):
            db.execute("UPDATE work_orders SET wo_number = ? WHERE id = ?", (number, order_id))
        twin = db.execute("SELECT id FROM work_orders WHERE wo_number IN ('Twin-4', 'TWIN-4') ORDER BY rowid").fetchall()[-1][0]
        order_count = db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
    stage_of = {order_id: stage for order_id, _, stage in rows}
    plain = rows[5]

    def event(key, number, order_id):
        return {
            "source": "case-mes", "external_event_id": key, "wo_number": number, "stage": stage_of[order_id],
            "event_type": "STARTED", "event_at": "2026-01-01T00:00:00Z",
        }

    loaded = []

    def remember(order, _context):
        loaded.append(order.id)

    listen(WorkOrder, "load", remember)
    try:
        # A full batch about one order, in two spellings, with one event repeated inside the batch.
        batch = [event(f"plain-{index}", (plain[1].lower(), f"  {plain[1]} ")[index % 2], plain[0]) for index in range(199)]
        accepted = client.post(path, json={"events": [*batch, batch[0]]})
        assert accepted.status_code == 200, accepted.text
        assert (accepted.json()["accepted_count"], accepted.json()["duplicate_count"]) == (199, 1)
        # Only the named order and the three whose numbers SQL cannot compare reliably are read.
        assert len(loaded) == 4 < order_count
    finally:
        remove(WorkOrder, "load", remember)

    expected = {number: order_id for number, (order_id, _, _) in zip(renamed.values(), rows)} | {"twin-4": twin}
    events = [event(f"letters-{index}", number, order_id) for index, (number, order_id) in enumerate(expected.items())]
    accepted = client.post(path, json={"events": events})
    assert accepted.status_code == 200, accepted.text
    with sqlite3.connect(client.app.state.database_path) as db:
        saved = dict(db.execute("SELECT external_event_id, work_order_id FROM production_events WHERE source = 'case-mes'"))
    assert [saved[item["external_event_id"]] for item in events] == list(expected.values())
    assert client.post(path, json={"events": events}).json()["duplicate_count"] == 4

    changed = client.post(path, json={"events": [{**events[0], "quantity": 1}]})
    assert (changed.status_code, changed.json()["detail"]) == (
        409, "Event 1: source 'case-mes' already used external_event_id 'letters-0' with different content.")
    for number in (" No-Such-Order ", "   ", "WO\x00", "\u00fcnknown"):
        unknown = client.post(path, json={"events": [batch[0], event("unknown", number, plain[0])]})
        assert (unknown.status_code, unknown.json()["detail"]) == (422, f"Event 2: unknown wo_number '{number}'.")
    assert client.post(path, json={"events": [*batch, *batch[:2]]}).status_code == 422
    assert client.post("/api/seed").status_code == 200
