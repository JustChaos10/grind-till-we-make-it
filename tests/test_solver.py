from __future__ import annotations

import random
from dataclasses import replace

import pytest

from baseline import schedule as schedule_fifo
from domain import OrderSpec, PlanningGrid, eligible_resources
from seed import make_parts, make_resources, make_work_orders
from solver import SchedulingError, solve
from validator import validate_schedule_rows


def _small_factory():
    rng = random.Random(20261118)
    resources = make_resources()
    parts = make_parts(rng)
    work_orders = make_work_orders(parts, rng)
    part_map = {part.id: part for part in parts}
    specs = [OrderSpec(
        id=order.id,
        wo_number=order.wo_number,
        part_id=order.part_id,
        quantity=order.quantity,
        due_date_hours=order.due_date_hours,
        priority=order.priority,
        current_stage=order.current_stage,
        wip_age_hours=order.wip_age_hours,
    ) for order in work_orders]
    full_route_index = next(
        index for index, order in enumerate(specs)
        if order.current_stage == "Molding" and part_map[order.part_id].requires_machining
    )
    return resources, part_map, specs, full_route_index


@pytest.mark.parametrize("method", ["fifo", "cp_sat", "dispatch"])
@pytest.mark.parametrize("step, expected", [(5, (5 / 12, 7 / 12)), (15, (0.5, 0.75))])
def test_planning_grid_covers_non_aligned_blackouts(method, step, expected, monkeypatch):
    resources, parts, specs, index = _small_factory()
    order = replace(specs[index], current_stage="Finishing", quantity=1)
    part = parts[order.part_id]
    part.cycle_times_mins["Finishing"] = 10
    resource = eligible_resources(resources, part, "Finishing", plant=order.plant)[0]
    resource.blackout_windows = [[0.15, 0.34]]
    grid = PlanningGrid(step)

    if method == "fifo":
        result = schedule_fifo([order], [resource], parts, grid=grid)
    else:
        if method == "dispatch":
            monkeypatch.setattr("solver.CP_SAT_MODEL_UNIT_BUDGET", 0)
        result = solve([order], [resource], parts, time_limit_seconds=1, grid=grid)
        assert result.metrics["solver_status"] == ("OPTIMAL" if method == "cp_sat" else "HEURISTIC_SCALE_FALLBACK")

    operation, = result.operations
    assert (operation.start_hour, operation.end_hour) == pytest.approx(expected)
    validate_schedule_rows(result.operations, [order], list(parts.values()), [resource], grid=grid)


@pytest.mark.parametrize("profile", ["balanced", "due_dates", "earlier_completion"])
def test_cp_sat_schedules_a_full_route_order(profile):
    resources, part_map, specs, index = _small_factory()
    order = specs[index]
    result = solve([order], resources, part_map, time_limit_seconds=1.0, objective_profile=profile)
    operations = sorted(result.operations, key=lambda item: item.start_hour)
    assert [operation.stage for operation in operations] == [
        "Molding", "Debinding", "Sintering", "CNC Machining", "Finishing"
    ]
    assert all(right.start_hour >= left.end_hour for left, right in zip(operations, operations[1:]))
    assert result.metrics["cp_sat_status"] in {"OPTIMAL", "FEASIBLE"}
    assert result.metrics["objective_profile"] == profile
    value = result.metrics["objective_value"]
    bound = result.metrics["objective_lower_bound"]
    assert 0 <= bound <= value
    assert result.metrics["optimality_gap_pct"] == pytest.approx(100 * (value - bound) / value)
    if result.metrics["cp_sat_status"] == "OPTIMAL":
        assert value == bound


def test_cnc_downtime_is_reported_when_no_compatible_machine_remains():
    resources, part_map, specs, _ = _small_factory()
    order = next(
        item for item in specs
        if item.current_stage == "CNC Machining" and part_map[item.part_id].requires_machining
    )
    with pytest.raises(SchedulingError, match="No active compatible resource"):
        solve(
            [order],
            resources,
            part_map,
            down_resource_ids={"CNC-1", "CNC-2", "CNC-3", "CNC-4"},
            time_limit_seconds=0.5,
        )
