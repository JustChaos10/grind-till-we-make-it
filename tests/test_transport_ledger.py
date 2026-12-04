"""Dispatch books cross-plant moves on the fleet and docks under the same rules as the capacity check."""

from dataclasses import replace
from datetime import datetime, timezone
import json
import random

import pytest

import solver
from domain import PlanningGrid, eligible_resources, route_for
from tests.test_solver import _small_factory
from tests.test_transport_capacity import depot_config  # noqa: F401 - fixture
from transport_capacity import (
    TransportLedger, Trip, configured_transport_capacity, plan_capacity, scheduled_trips,
)
from validator import validate_schedule_rows


def ledger_for(monkeypatch, config, origin=None):
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps(config))
    return TransportLedger(configured_transport_capacity(), PlanningGrid(15), origin, 4000)


def test_one_vehicle_serves_trips_one_after_another_with_positioning_and_return(monkeypatch, depot_config):  # noqa: F811
    ledger = ledger_for(monkeypatch, depot_config)
    # A to B: load 1, transit 2, unload 1 ticks; the depot vehicle needs 2 ticks to return home.
    assert ledger.reserve('A', 'B', 0, 2) == 4
    # B to A needs 2 ticks to position from the depot, so it waits for the first trip's return at tick 6.
    assert ledger.reserve('B', 'A', 0, 2) == 6 + 2 + 4
    assert ledger.trips == 2
    trips = [Trip('o-1', 'L1', 'S', 'A', 'B', 0, 4, 2), Trip('o-2', 'L2', 'S', 'B', 'A', 0, 12, 2)]
    assert plan_capacity(trips, configured_transport_capacity(), PlanningGrid(15))['status'] == 'feasible'


def test_closures_block_trips_and_need_a_model_hour_zero(monkeypatch, depot_config):  # noqa: F811
    depot_config['docks'][1]['closures'] = [
        {'start': '2026-03-01T00:00:00Z', 'end': '2026-03-01T02:00:00Z'},
    ]
    with pytest.raises(ValueError, match='model hour zero'):
        ledger_for(monkeypatch, depot_config).check('A', 'B')
    origin = datetime(2026, 3, 1, tzinfo=timezone.utc)
    ledger = ledger_for(monkeypatch, depot_config, origin)
    # Unloading at B cannot start before the closure ends at tick 8 (two hours of 15-minute steps).
    assert ledger.reserve('A', 'B', 0, 2) == 9
    with pytest.raises(ValueError, match='Configure transport capacity for A to C'):
        ledger.check('A', 'C')


@pytest.mark.parametrize('seed', [0, 1, 2, 3])
def test_dispatch_plans_pass_the_independent_capacity_check(monkeypatch, seed):
    rng = random.Random(seed)
    resources, parts, specs, _ = _small_factory()
    plants = sorted({resource.plant for resource in resources})
    moved = []
    for spec in specs:
        part = parts[spec.part_id]
        route = route_for(spec, part.requires_machining, getattr(part, 'process_route', None))
        home = next((plant for plant in plants
                     if all(eligible_resources(resources, part, stage, plant=plant) for stage in route)), None)
        if home is None:
            continue
        spec = replace(spec, plant=home)
        other = next(plant for plant in plants if plant != home)
        for index in range(1, len(route)):
            tail = route[index:]
            if all(eligible_resources(resources, part, stage, plant=other) for stage in tail) and rng.random() < 0.5:
                moved.append(replace(spec, stage_transfers={route[index]: {'plant': other, 'hours': rng.choice([1, 2])}}))
                break
        else:
            moved.append(spec)
    assert sum(bool(spec.stage_transfers) for spec in moved) >= 10
    monkeypatch.setenv('INDOFLOW_TRANSPORT_CAPACITY', json.dumps({
        'docks': [{'plant': plant, 'slots': 1} for plant in plants],
        'lanes': [{'origin': a, 'destination': b, 'vehicles': 1, 'loading_minutes': 30, 'unloading_minutes': 30}
                  for a in plants for b in plants if a != b],
    }))
    capacity = configured_transport_capacity()
    monkeypatch.setattr(solver, 'CP_SAT_MODEL_UNIT_BUDGET', 0)
    grid = PlanningGrid(15)
    result = solver.solve(moved, resources, parts, time_limit_seconds=1, grid=grid, transport=capacity)
    assert result.metrics['solver_status'] == 'HEURISTIC_SCALE_FALLBACK'
    assert result.metrics['transport_constrained'] is True
    validate_schedule_rows(result.operations, moved, list(parts.values()), resources, grid=grid)
    trips = scheduled_trips(result.operations, resources, moved, grid)
    assert len(trips) == result.metrics['transport_trips_modeled']
    assert plan_capacity(trips, capacity, grid)['status'] == 'feasible'

    # Without the ledger the same plan shape usually overloads one vehicle; the check is the referee.
    fixed = solver.solve(moved, resources, parts, time_limit_seconds=1, grid=grid)
    assert fixed.metrics['transport_constrained'] is False
