import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from domain import PlanningGrid
from transport_capacity import Trip, configured_transport_capacity, plan_capacity


@pytest.fixture
def capacity(monkeypatch):
    def configure(slots=1, vehicles=1):
        monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps({
            'docks': [{'plant': 'A', 'slots': slots}, {'plant': 'B', 'slots': slots}],
            'lanes': [
                {'origin': origin, 'destination': destination, 'vehicles': vehicles,
                 'loading_minutes': 15, 'unloading_minutes': 15}
                for origin, destination in [('A', 'B'), ('B', 'A')]
            ],
        }))
        return configured_transport_capacity()

    return configure


def test_transport_preserves_model_time_and_rejects_too_short_a_window(capacity):
    grid = PlanningGrid(15)
    trip = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 4, 12, 6)
    result = plan_capacity([trip], capacity(), grid)
    assert result['status'] == 'feasible'
    assert result['trips'] == [{
        'work_order_id': 'o-1', 'work_order_number': 'LOT-1', 'stage': 'Sintering',
        'origin': 'A', 'destination': 'B', 'load_start_hour': 1, 'depart_hour': 1.25,
        'arrive_hour': 2.75, 'unload_end_hour': 3,
    }]
    assert plan_capacity([replace(trip, due=11)], capacity(), grid)['status'] == 'infeasible'
    with pytest.raises(ValueError, match='Configure transport capacity for A to C'):
        plan_capacity([replace(trip, destination='C')], capacity(), grid)


def test_directional_fleet_caps_overlapping_trips(capacity):
    grid = PlanningGrid(15)
    first = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, 10, 6)
    second = replace(first, order_id='o-2', order_number='LOT-2')
    assert plan_capacity([first, second], capacity(slots=2), grid)['status'] == 'infeasible'
    assert plan_capacity([first, second], capacity(slots=2, vehicles=2), grid)['status'] == 'feasible'


def test_same_dock_cannot_load_and_unload_on_distinct_lanes(capacity):
    grid = PlanningGrid(15)
    arriving = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, 7, 5)
    departing = Trip('o-2', 'LOT-2', 'Sintering', 'B', 'A', 6, 13, 5)
    assert plan_capacity([arriving, departing], capacity(), grid)['status'] == 'infeasible'
    assert plan_capacity([arriving, departing], capacity(slots=2), grid)['status'] == 'feasible'


@pytest.fixture
def depot_config():
    return {
        'docks': [{'plant': 'A', 'slots': 2}, {'plant': 'B', 'slots': 2}],
        'fleets': [{'name': 'Depot', 'home_plant': 'A', 'vehicles': 1}],
        'lanes': [
            {'origin': 'A', 'destination': 'B', 'fleet': 'depot', 'positioning_minutes': 0,
             'return_minutes': 16, 'loading_minutes': 15, 'unloading_minutes': 15},
            {'origin': 'B', 'destination': 'A', 'fleet': 'Depot', 'positioning_minutes': 16,
             'return_minutes': 0, 'loading_minutes': 15, 'unloading_minutes': 15},
        ],
    }


def test_depot_fleet_counts_positioning_and_return_across_lanes(monkeypatch, depot_config):
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    capacity = configured_transport_capacity()
    grid = PlanningGrid(15)
    outbound = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, 4, 2)
    inbound = Trip('o-2', 'LOT-2', 'Sintering', 'B', 'A', 8, 12, 2)
    result = plan_capacity([outbound, inbound], capacity, grid)
    assert result['status'] == 'feasible'
    first, second = result['trips']
    assert first['unload_end_hour'] == 1
    assert first['fleet'] == {'name': 'Depot', 'home_plant': 'A', 'start_hour': 0, 'return_hour': 1.5}
    assert second['load_start_hour'] == 2
    assert second['fleet'] == {'name': 'Depot', 'home_plant': 'A', 'start_hour': 1.5, 'return_hour': 3}
    earlier_trip = replace(inbound, available=7, due=11)
    assert plan_capacity([outbound, earlier_trip], capacity, grid)['status'] == 'infeasible'
    assert plan_capacity([replace(inbound, available=0, due=5)], capacity, grid)['status'] == 'infeasible'
    depot_config['fleets'][0]['vehicles'] = 2
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    assert plan_capacity([outbound, earlier_trip], configured_transport_capacity(), grid)['status'] == 'feasible'


@pytest.mark.parametrize(('change', 'message'), [
    ({'fleet': 'Missing'}, 'unknown fleet'),
    ({'vehicles': 1}, 'requires valid docks, lanes, and fleets'),
    ({'positioning_minutes': 5}, 'zero at the depot'),
    ({'return_minutes': 0}, 'positive away from the depot'),
])
def test_rejects_invalid_shared_fleet_inputs(monkeypatch, depot_config, change, message):
    depot_config['lanes'][0].update(change)
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    with pytest.raises(ValueError, match=message):
        configured_transport_capacity()


@pytest.mark.parametrize(('step', 'expected'), [(1, 0.15), (5, 0.166666667), (15, 0.25)])
def test_dock_closures_round_out_and_merge_across_offsets(monkeypatch, depot_config, step, expected):
    depot_config['docks'][0]['closures'] = [
        {'start': '2026-12-03T01:00:00+01:00', 'end': '2026-12-03T01:02:00+01:00'},
        {'start': '2026-12-02T18:03:00-06:00', 'end': '2026-12-02T18:09:00-06:00'},
        {'start': '2026-12-02T20:00:00Z', 'end': '2026-12-02T23:30:00Z'},
        {'start': '2026-12-04T00:00:00Z', 'end': '2026-12-04T01:00:00Z'},
    ]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    capacity = configured_transport_capacity()
    grid = PlanningGrid(step)
    trip = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, grid.hours_to_ticks(1.25), grid.hours_to_ticks(0.5))
    origin = datetime(2026, 12, 3, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match='time-zone-aware model hour zero'):
        plan_capacity([trip], capacity, grid)
    result = plan_capacity([trip], capacity, grid, origin)
    assert result['status'] == 'feasible'
    assert result['trips'][0]['load_start_hour'] >= expected
    assert plan_capacity([], capacity, grid)['status'] == 'feasible'


def test_shared_vehicle_closure_covers_return_after_the_manufacturing_deadline(monkeypatch, depot_config):
    depot_config['fleets'][0]['closures'] = [
        {'start': '2026-12-03T01:15:00Z', 'end': '2026-12-03T01:20:00Z'},
    ]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    grid = PlanningGrid(15)
    origin = datetime(2026, 12, 3, tzinfo=timezone.utc)
    outbound = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, 4, 2)
    assert plan_capacity([outbound], configured_transport_capacity(), grid, origin)['status'] == 'infeasible'
    assert plan_capacity([replace(outbound, due=10)], configured_transport_capacity(), grid, origin)['status'] == 'feasible'


def test_dedicated_vehicle_closure_blocks_only_its_lane(monkeypatch, depot_config):
    lane = depot_config['lanes'][0]
    for key in ('fleet', 'positioning_minutes', 'return_minutes'):
        del lane[key]
    lane['vehicles'] = 1
    lane['closures'] = [{'start': '2026-12-03T00:00:00Z', 'end': '2026-12-03T01:00:00Z'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    grid = PlanningGrid(15)
    origin = datetime(2026, 12, 3, tzinfo=timezone.utc)
    outbound = Trip('o-1', 'LOT-1', 'Sintering', 'A', 'B', 0, 4, 2)
    inbound = replace(outbound, origin='B', destination='A', available=2, due=6)
    assert plan_capacity([outbound], configured_transport_capacity(), grid, origin)['status'] == 'infeasible'
    assert plan_capacity([inbound], configured_transport_capacity(), grid, origin)['status'] == 'feasible'


@pytest.mark.parametrize('start', ['2026-12-03T00:00:00', '2026-12-03T03:00:00Z'])
def test_transport_closures_require_an_ordered_aware_window(monkeypatch, depot_config, start):
    depot_config['docks'][0]['closures'] = [{'start': start, 'end': '2026-12-03T01:00:00Z'}]
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(depot_config))
    with pytest.raises(ValueError, match='requires valid docks, lanes, and fleets'):
        configured_transport_capacity()
