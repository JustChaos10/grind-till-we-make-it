import json
import sqlite3

import pytest


def build_route_factory(client):
    """A queued two-step order at Route A and a furnace at each plant. Returns the order's CSV."""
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
    assert client.post('/api/import/erp-csv', content=data, headers={
        'X-Source-Timestamp': '2026-03-01T00:00:00Z',
    }).json()['created'] == 1
    return data


@pytest.fixture
def cross_plant_factory(client):
    assert client.post('/api/seed').status_code == 200
    build_route_factory(client)
    transfer = {'Sintering': {'plant': 'Route B', 'hours': 2, 'loading_minutes': 15, 'unloading_minutes': 15}}
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET stage_transfers = ? WHERE wo_number = 'ROUTE-WO'", (json.dumps(transfer),))
    return client


def capacity_config(slots=1, closures=None):
    return {
        'docks': [{'plant': plant, 'slots': slots} for plant in ('Route A', 'Route B')],
        'lanes': [{'origin': 'Route A', 'destination': 'Route B', 'vehicles': 1,
                   'loading_minutes': 15, 'unloading_minutes': 15, 'closures': closures or []}],
    }


def optimize(client):
    response = client.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert response.status_code == 200, response.text
    return response.json()['comparison']


def test_optimize_reports_feasible_transport_without_touching_metrics(cross_plant_factory, monkeypatch):
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity_config()))
    comparison = optimize(cross_plant_factory)
    assert comparison['transport'] == {'status': 'feasible', 'detail': None, 'trips': 1}
    assert 'transport' not in comparison['optimized']
    assert 'transport' not in comparison['baseline']


def test_dispatch_plans_around_long_handling_so_the_check_passes(cross_plant_factory, monkeypatch):
    # The 150-order seed uses dispatch. Before transport-aware dispatch this plan failed the
    # check ("too little time"); dispatch now books the trip and delays the next stage.
    config = capacity_config()
    config['lanes'][0].update(loading_minutes=720, unloading_minutes=720)
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    response = cross_plant_factory.post('/api/schedule/optimize', json={'time_limit_seconds': 0.1})
    assert response.status_code == 200, response.text
    comparison = response.json()['comparison']
    assert comparison['optimized']['solver_status'] == 'HEURISTIC_SCALE_FALLBACK'
    assert comparison['optimized']['transport_constrained'] is True
    assert comparison['optimized']['transport_trips_modeled'] == 1
    assert comparison['transport'] == {'status': 'feasible', 'detail': None, 'trips': 1}
    route = {op['stage']: op for op in response.json()['gantt']['optimized'] if op['wo_number'] == 'ROUTE-WO'}
    assert route['Sintering']['start_hour'] - route['Debinding']['end_hour'] >= 26


def test_optimize_does_not_check_closures_without_a_model_hour_zero(cross_plant_factory, monkeypatch):
    config = capacity_config()
    config['docks'][0]['closures'] = [{'start': '2026-03-03T00:00:00Z', 'end': '2026-03-10T00:00:00Z'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    transport = optimize(cross_plant_factory)['transport']
    assert transport['status'] == 'not_checked'
    assert 'model hour zero' in transport['detail']


def test_optimize_reports_over_capacity_from_the_solver(cross_plant_factory, monkeypatch):
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity_config()))
    monkeypatch.setattr('main.plan_capacity', lambda *_: {
        'status': 'infeasible', 'trips': [], 'detail': 'The transfers cannot fit the available fleet and docks.',
    })
    assert optimize(cross_plant_factory)['transport'] == {
        'status': 'over_capacity', 'detail': 'The transfers cannot fit the available fleet and docks.', 'trips': 1,
    }


def test_optimize_never_claims_feasible_when_the_check_does_not_finish(cross_plant_factory, monkeypatch):
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity_config()))
    monkeypatch.setattr('main.plan_capacity', lambda *_: {
        'status': 'inconclusive', 'trips': [], 'detail': 'The capacity check reached its time limit.',
    })
    transport = optimize(cross_plant_factory)['transport']
    assert transport['status'] == 'not_checked'
    assert 'time limit' in transport['detail']


def test_optimize_reports_not_configured_without_capacity(cross_plant_factory, monkeypatch):
    monkeypatch.delenv('INDOFLOW_TRANSPORT_CAPACITY', raising=False)
    transport = optimize(cross_plant_factory)['transport']
    assert transport['status'] == 'not_configured'
    assert transport['trips'] == 1
    assert 'not configured' in transport['detail']


def test_optimize_reports_a_missing_lane_as_not_checked(cross_plant_factory, monkeypatch):
    config = capacity_config()
    config['lanes'] = [{**config['lanes'][0], 'origin': 'Route B', 'destination': 'Route A'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    transport = optimize(cross_plant_factory)['transport']
    assert transport['status'] == 'not_checked'
    assert 'Configure transport capacity for Route A to Route B' in transport['detail']


def test_optimize_omits_transport_without_cross_plant_orders(client, monkeypatch):
    assert client.post('/api/seed').status_code == 200
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(capacity_config()))
    assert 'transport' not in optimize(client)
