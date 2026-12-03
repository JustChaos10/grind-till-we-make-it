import json
from dataclasses import replace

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
