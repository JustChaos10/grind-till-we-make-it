"""How much work one plan does, counted in reads and conversions, and the checks that keep its shortcuts exact."""

from dataclasses import fields
import random
from types import SimpleNamespace

import pytest

import solver
from domain import PlanningGrid, PlanningPart, PlanningResource, planning_part, planning_resource
from models import Part, Resource
from seed import SEED, make_parts, make_resources, make_work_orders
from main import _order_specs
from validator import validate_schedule_rows

GRID = PlanningGrid(15)
NIGHTS = [[24.0 * day + 14.5, 24.0 * day + 22.5] for day in range(41)]


class CountedRow(SimpleNamespace):
    reads = 0

    def __getattribute__(self, name):
        if not name.startswith("__"):
            CountedRow.reads += 1
        return super().__getattribute__(name)


def _counted(row):
    return CountedRow(**{column.key: getattr(row, column.key) for column in row.__table__.columns})


def test_a_plan_reads_each_row_once_and_converts_each_closure_once(monkeypatch):
    rng = random.Random(SEED)
    rows = make_parts(rng)
    resources = make_resources()
    work_orders = make_work_orders(rows, rng, resources)[:40]
    for order in work_orders:
        # The database fills these defaults when it saves an order.
        order.locked_until_hour = order.locked_until_hour or 0.0
        order.wip_age_hours = order.wip_age_hours or 0.0
    orders = _order_specs(work_orders)
    for resource in resources:
        # Presses, CNC and finishing work two shifts: 41 closures each.
        resource.blackout_windows = NIGHTS if resource.stage not in ("Debinding", "Sintering") else []
    parts = {part.id: _counted(part) for part in rows}
    machines = [_counted(resource) for resource in resources]
    monkeypatch.setattr(solver, "CP_SAT_MODEL_UNIT_BUDGET", 0)  # Always plan by dispatch.
    conversions = 0
    convert = PlanningGrid.blackout_start_tick

    def counted_convert(grid, hour):
        nonlocal conversions
        conversions += 1
        return convert(grid, hour)

    monkeypatch.setattr(PlanningGrid, "blackout_start_tick", counted_convert)
    CountedRow.reads = 0
    result = solver.solve(orders, machines, parts, grid=GRID)
    assert result.metrics["dispatch_candidates"] > 20  # Every one of these trial plans reads parts, machines and closures.
    assert CountedRow.reads <= 15 * (len(machines) + len(parts))
    assert conversions == sum(len(resource.blackout_windows) for resource in resources)
    validate_schedule_rows(result.operations, orders, rows, resources, grid=GRID)


@pytest.mark.parametrize("step", [15, 5, 1])
def test_the_next_open_step_matches_a_step_by_step_search(step):
    grid = PlanningGrid(step)
    rng = random.Random(step)
    for _ in range(400):
        # What-if outages can overlap the calendar, so these windows may overlap and touch.
        windows = [[start / 4, (start + rng.randrange(1, 12)) / 4]
                   for start in (rng.randrange(0, 60) for _ in range(rng.randrange(0, 6)))]
        machine = SimpleNamespace(**{column.key: None for column in Resource.__table__.columns})
        machine.blackout_windows = windows
        start, duration = rng.randrange(0, 80 * 15 // step), rng.randrange(1, 12 * 15 // step)
        closed = [(grid.blackout_start_tick(begin), grid.hours_to_ticks(end)) for begin, end in windows]
        expected = start
        while any(expected < end and expected + duration > begin for begin, end in closed):
            expected += 1
        assert grid.next_open_tick(start, duration, machine) == expected
        assert grid.next_open_tick(start, duration, planning_resource(machine, grid)) == expected
        # A copy made for another grid is still answered on the grid that asks.
        assert grid.next_open_tick(start, duration, planning_resource(machine, PlanningGrid(step))) == expected


def test_planning_copies_cover_the_rows_and_refuse_anything_else():
    """A new column must be copied or listed here, so the planner cannot quietly miss it."""
    part_columns = {column.key for column in Part.__table__.columns}
    resource_columns = {column.key for column in Resource.__table__.columns}
    assert part_columns - {field.name for field in fields(PlanningPart)} == {"sku_code", "name", "segment"}
    assert resource_columns - {field.name for field in fields(PlanningResource)} == {"calendar_coverage"}

    machine = make_resources()[0]
    part = make_parts(random.Random(SEED))[0]
    for copy, row in ((planning_part(part), part), (planning_resource(machine, GRID), machine)):
        for field in fields(copy):
            if field.name not in ("grid", "closed_ticks"):
                assert getattr(copy, field.name) == getattr(row, field.name)
    with pytest.raises(TypeError, match="calendar_coverage"):
        getattr(planning_resource(machine, GRID), "calendar_coverage", None)
    with pytest.raises(TypeError, match="sku_code"):
        planning_part(part).sku_code
