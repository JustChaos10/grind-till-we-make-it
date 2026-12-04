"""With capacity configured, CP-SAT plans cross-plant trips together with manufacturing."""

import json
import sqlite3

from tests.test_transport_at_solve import capacity_config, cross_plant_factory  # noqa: F401 - fixture


def only_the_route_order(client):
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET status = 'COMPLETED' WHERE wo_number != 'ROUTE-WO'")


def optimized(client):
    response = client.post('/api/schedule/optimize', json={'time_limit_seconds': 1})
    assert response.status_code == 200, response.text
    return response.json()


def test_cp_sat_delays_the_next_stage_until_the_trip_fits(cross_plant_factory, monkeypatch):  # noqa: F811
    client = cross_plant_factory
    only_the_route_order(client)
    config = capacity_config()
    config['lanes'][0].update(loading_minutes=720, unloading_minutes=720)
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    result = optimized(client)
    metrics = result['comparison']['optimized']
    assert metrics['provenance']['method'] == 'CP_SAT'
    assert metrics['transport_constrained'] is True and metrics['transport_trips_modeled'] == 1
    # The independent release-time check now passes on the plan the solver returned.
    assert result['comparison']['transport'] == {'status': 'feasible', 'detail': None, 'trips': 1}
    operations = {op['stage']: op for op in result['gantt']['optimized'] if op['wo_number'] == 'ROUTE-WO'}
    # 720 minutes loading + 2 h transit + 720 minutes unloading.
    assert operations['Sintering']['start_hour'] - operations['Debinding']['end_hour'] >= 26


def test_unplannable_transport_is_reported_and_left_to_the_check(cross_plant_factory, monkeypatch):  # noqa: F811
    client = cross_plant_factory
    only_the_route_order(client)
    config = capacity_config()
    config['docks'][0]['closures'] = [{'start': '2026-03-03T00:00:00Z', 'end': '2026-03-10T00:00:00Z'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    result = optimized(client)
    metrics = result['comparison']['optimized']
    assert metrics['transport_constrained'] is False
    assert 'model hour zero' in metrics['transport_note']
    assert result['comparison']['transport']['status'] == 'not_checked'


def test_without_capacity_nothing_is_modeled(cross_plant_factory):  # noqa: F811
    client = cross_plant_factory
    only_the_route_order(client)
    metrics = optimized(client)['comparison']['optimized']
    assert metrics['transport_constrained'] is False and 'transport_note' not in metrics
