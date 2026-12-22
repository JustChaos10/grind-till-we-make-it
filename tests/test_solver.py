from __future__ import annotations

import copy
import random
from dataclasses import replace

import pytest

from baseline import schedule as schedule_fifo
from domain import OrderSpec, PlanningGrid, eligible_resources
from seed import make_parts, make_resources, make_work_orders
from solver import OBJECTIVE_WEIGHTS, SchedulingError, _solve_scale_fallback, schedule_objective_value, solve
from validator import ScheduleValidationError, validate_schedule_rows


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
@pytest.mark.parametrize("step, expected", [(1, (21 / 60, 31 / 60)), (5, (5 / 12, 7 / 12)), (15, (0.5, 0.75))])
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


@pytest.mark.parametrize("profile", OBJECTIVE_WEIGHTS)
def test_dispatch_bound_is_below_exact_optimum_with_shared_capacity(profile, monkeypatch):
    resources, parts, specs, index = _small_factory()
    first = replace(specs[index], current_stage="Finishing", quantity=1, due_date_hours=0.25)
    second = replace(first, id="second", wo_number="SECOND")
    orders = [first, second]
    part = parts[first.part_id]
    part.cycle_times_mins["Finishing"] = 10
    resource = eligible_resources(resources, part, "Finishing", plant=first.plant)[0]
    resource.blackout_windows = []
    resource.setup_changeover_mins = 0

    exact = solve(orders, [resource], parts, time_limit_seconds=1, objective_profile=profile)
    assert exact.metrics["solver_status"] == "OPTIMAL"
    monkeypatch.setattr("solver.CP_SAT_MODEL_UNIT_BUDGET", 0)
    dispatch = solve(orders, [resource], parts, time_limit_seconds=1, objective_profile=profile)
    validate_schedule_rows(dispatch.operations, orders, list(parts.values()), [resource])

    weights = OBJECTIVE_WEIGHTS[profile]
    bound = dispatch.metrics["objective_lower_bound"]
    score = dispatch.metrics["objective_value"]
    if profile == "on_time_delivery":
        assert bound == 0 < exact.metrics["objective_value"] <= score
        assert dispatch.metrics["optimality_gap_pct"] == pytest.approx(100 * (score - bound) / score)
        return
    assert bound == 2 * weights["total_completion"] + weights["makespan"]
    assert 0 < bound < exact.metrics["objective_value"] <= score
    assert dispatch.metrics["optimality_gap_pct"] == pytest.approx(100 * (score - bound) / score)


@pytest.mark.parametrize("scheduler", [schedule_fifo, solve])
def test_continuous_furnace_enforces_spacing_capacity_and_residence(scheduler):
    resources, parts, specs, index = _small_factory()
    template = replace(specs[index], current_stage="Sintering", quantity=4, due_date_hours=10, priority=1)
    part = parts[template.part_id]
    part.process_route = ["Sintering"]
    part.cycle_times_mins["Sintering"] = 60
    resource = eligible_resources(resources, part, "Sintering", plant=template.plant)[0]
    resource.capacity_units = 10
    resource.continuous_feed_mins = 20
    resource.recipe_compatibility = [part.sintering_recipe_id]
    resource.setup_changeover_mins = 0
    resource.blackout_windows = []
    grid = PlanningGrid(5)
    orders = [replace(template, id=f"lot-{i}", wo_number=f"lot-{i}") for i in range(3)]

    result = scheduler(orders, [resource], parts, grid=grid)
    # The three lots are identical, so label them in start order before tampering below.
    first, second, third = operations = [
        replace(op, work_order_id=order.id)
        for op, order in zip(sorted(result.operations, key=lambda op: op.start_hour), orders, strict=True)
    ]
    assert [op.start_hour for op in operations] == pytest.approx([0, 1 / 3, 1])
    assert all(op.batch_id is None for op in operations)
    assert result.metrics["furnace_batch_efficiency_pct"] == 0
    assert result.metrics["resource_busy_hours"][resource.id] == 2
    if scheduler is solve:
        # CP-SAT models the lane directly and proves this small plan optimal.
        assert result.metrics["solver_status"] == "OPTIMAL"
        assert result.metrics["continuous_lanes_modeled"] == 1
        assert 0 < result.metrics["objective_lower_bound"] <= result.metrics["objective_value"]

    def validate(rows):
        validate_schedule_rows(rows, orders, list(parts.values()), [resource], grid=grid)

    validate(operations)
    with pytest.raises(ScheduleValidationError, match="lacks feed spacing"):
        validate([first, replace(second, start_hour=1 / 12, end_hour=13 / 12), third])
    with pytest.raises(ScheduleValidationError, match="exceeds capacity"):
        validate([first, second, replace(third, start_hour=2 / 3, end_hour=5 / 3)])

    shorter_part = next(candidate for candidate in parts.values() if candidate.id != part.id)
    shorter_part.process_route = ["Sintering"]
    shorter_part.cycle_times_mins["Sintering"] = 40
    shorter_part.alloy_family = part.alloy_family
    shorter_part.sintering_recipe_id = part.sintering_recipe_id
    orders[1] = replace(orders[1], part_id=shorter_part.id)
    with pytest.raises(ScheduleValidationError, match="must drain"):
        validate([first, replace(second, end_hour=1), third])
    changed = scheduler(orders, [resource], parts, grid=grid)
    validate(changed.operations)
    short = next(op for op in changed.operations if op.work_order_id == orders[1].id)
    assert all(
        op.end_hour <= short.start_hour or op.start_hour >= short.end_hour
        for op in changed.operations if op != short
    )


@pytest.mark.parametrize("scheduler", [schedule_fifo, solve])
def test_continuous_recipe_change_drains_lane_and_fits_the_calendar(scheduler):
    resources, parts, specs, index = _small_factory()
    template = replace(specs[index], current_stage="Sintering", quantity=4, due_date_hours=10, priority=1)
    first_part = parts[template.part_id]
    second_part = next(part for part in parts.values() if part.id != first_part.id)
    second_part.alloy_family = first_part.alloy_family
    second_part.sintering_recipe_id = "COBALT-B"
    for part in (first_part, second_part):
        part.process_route = ["Sintering"]
        part.cycle_times_mins["Sintering"] = 60
    resource = eligible_resources(resources, first_part, "Sintering", plant=template.plant)[0]
    resource.capacity_units = 10
    resource.continuous_feed_mins = 20
    resource.recipe_compatibility = [first_part.sintering_recipe_id, second_part.sintering_recipe_id]
    resource.setup_changeover_mins = 30
    resource.blackout_windows = [[1.5, 2]]
    grid = PlanningGrid(5)
    orders = [
        replace(template, id="a1", wo_number="a1"),
        replace(template, id="a2", wo_number="a2"),
        replace(template, id="b1", wo_number="b1", part_id=second_part.id, due_date_hours=20),
    ]

    def validate(operations):
        validate_schedule_rows(operations, orders, list(parts.values()), [resource], grid=grid)

    result = scheduler(orders, [resource], parts, grid=grid)
    first, second, third = operations = sorted(result.operations, key=lambda op: op.start_hour)
    assert [op.start_hour for op in operations] == pytest.approx([0, 1 / 3, 2.5])
    validate(operations)
    with pytest.raises(ScheduleValidationError, match="drain and change recipes outside blackouts"):
        validate([first, second, replace(third, start_hour=2.25, end_hour=3.25)])


def test_continuous_dispatch_scores_a_recipe_grouped_candidate(monkeypatch):
    # The dispatch lane path, which large plants use; CP-SAT now covers small lanes directly.
    monkeypatch.setattr("solver.CP_SAT_MODEL_UNIT_BUDGET", 0)
    resources, parts, specs, index = _small_factory()
    template = replace(specs[index], current_stage="Sintering", quantity=4, due_date_hours=20, priority=1)
    first_part = parts[template.part_id]
    second_part = next(part for part in parts.values() if part.id != first_part.id)
    second_part.alloy_family = first_part.alloy_family
    second_part.sintering_recipe_id = "ALTERNATE-RECIPE"
    for part in (first_part, second_part):
        part.process_route = ["Sintering"]
        part.cycle_times_mins["Sintering"] = 60
    lane = eligible_resources(resources, first_part, "Sintering", plant=template.plant)[0]
    lane.capacity_units = 10
    lane.continuous_feed_mins = 15
    lane.recipe_compatibility = [first_part.sintering_recipe_id, second_part.sintering_recipe_id]
    lane.setup_changeover_mins = 120
    lane.blackout_windows = []
    orders = [
        replace(template, id=str(index), wo_number=str(index), part_id=part.id, due_date_hours=20 + index)
        for index, part in enumerate((first_part, second_part, first_part, second_part))
    ]

    existing = _solve_scale_fallback(orders, [lane], parts, time_limit_seconds=1, objective_profile="balanced")
    result = solve(orders, [lane], parts, time_limit_seconds=1)
    repeated = solve(list(reversed(orders)), [lane], parts, time_limit_seconds=1)
    operations = sorted(result.operations, key=lambda operation: operation.start_hour)
    validate_schedule_rows(operations, orders, list(parts.values()), [lane])

    assert result.metrics["dispatch_policy"] == "continuous_recipe_groups"
    assert result.metrics["dispatch_candidates"] == existing.metrics["dispatch_candidates"] + 1
    assert result.metrics["objective_value"] < existing.metrics["objective_value"]
    assert [operation.work_order_id for operation in operations] == ["0", "2", "1", "3"]
    assert repeated.metrics["objective_value"] == result.metrics["objective_value"]


@pytest.mark.parametrize("profile", OBJECTIVE_WEIGHTS)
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
    assert result.metrics["optimality_gap_pct"] == pytest.approx(100 * (value - bound) / max(1, value))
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


@pytest.mark.parametrize("profile", OBJECTIVE_WEIGHTS)
@pytest.mark.parametrize("method", ["cp_sat", "dispatch"])
def test_objective_score_matches_the_solver_objective(profile, method, monkeypatch):
    resources, parts, specs, _ = _small_factory()
    orders = specs[:8] if method == "cp_sat" else specs
    if method == "dispatch":
        monkeypatch.setattr("solver.CP_SAT_MODEL_UNIT_BUDGET", 0)
    result = solve(orders, resources, parts, time_limit_seconds=1, objective_profile=profile)
    assert (result.metrics["cp_sat_status"] == "NOT_RUN_SCALE_FALLBACK") == (method == "dispatch")

    # The reference comparison scores plans with this function, so it must
    # agree with the value the solver itself minimized.
    assert schedule_objective_value(orders, result.operations, objective_profile=profile) == pytest.approx(
        result.metrics["objective_value"]
    )
    reference = schedule_fifo(orders, resources, parts)
    reference_score = schedule_objective_value(orders, reference.operations, objective_profile=profile)
    if profile == "on_time_delivery":
        assert reference_score == reference.metrics["late_orders"]
    else:
        assert reference_score > 0


def test_reported_cp_sat_objective_describes_the_returned_plan(monkeypatch):
    from ortools.sat.python import cp_model

    from tests.test_seed_profiles import _compact_specs

    captured = {}
    solve_model = cp_model.CpSolver.Solve

    def spy(cp_solver, model, *args, **kwargs):
        captured["solver"], captured["model"] = cp_solver, model
        return solve_model(cp_solver, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "Solve", spy)
    specs, resources, parts = _compact_specs()
    result = solve(specs, resources, parts, time_limit_seconds=1)
    assert result.metrics["cp_sat_status"] in ("OPTIMAL", "FEASIBLE")

    # Evaluate the model's own objective on the solution it returned.
    cp_solver, model = captured["solver"], captured["model"]
    objective = model.Proto().objective
    achieved = objective.offset + sum(
        coefficient * cp_solver.Value(model.GetIntVarFromProtoIndex(index))
        for index, coefficient in zip(objective.vars, objective.coeffs, strict=True)
    )
    assert result.metrics["objective_value"] == achieved
    assert result.metrics["objective_lower_bound"] <= achieved



def _hold_scenario():
    """One furnace, two same-recipe lots that reach sintering an hour apart."""
    resources, parts, specs, index = _small_factory()
    first_part = parts[specs[index].part_id]
    second_part = copy.copy(first_part)
    second_part.id = "hold-late-part"
    second_part.cycle_times_mins = dict(first_part.cycle_times_mins)
    parts[second_part.id] = second_part
    first_part.cycle_times_mins.update({"Debinding": 60, "Sintering": 360})
    second_part.cycle_times_mins.update({"Debinding": 120, "Sintering": 360})
    for part in (first_part, second_part):
        part.process_route = ["Debinding", "Sintering"]
    furnace = eligible_resources(resources, first_part, "Sintering", plant=specs[index].plant)[0]
    furnace.blackout_windows = []
    vessels = [
        resource for resource in resources
        if resource.stage == "Debinding" and resource.plant == furnace.plant and resource.capacity_units >= 20
    ]
    for resource in [*vessels, furnace]:
        resource.blackout_windows = []
    template = replace(
        specs[index], current_stage="Debinding", quantity=20, due_date_hours=40, priority=3,
        plant=furnace.plant, stage_transfers={},
    )
    orders = [
        # Every ranking dispatches the earlier lot first, so only a held run can
        # also take the lot that reaches the furnace an hour later.
        replace(template, id="hold-a", wo_number="HOLD-A", part_id=first_part.id, due_date_hours=30),
        replace(template, id="hold-b", wo_number="HOLD-B", part_id=second_part.id, due_date_hours=40),
    ]
    return [*vessels, furnace], parts, orders


def test_dispatch_holds_a_furnace_to_fill_a_batch_with_a_lot_that_arrives_soon(monkeypatch):
    resources, parts, orders = _hold_scenario()

    def run(**patches):
        for name, value in patches.items():
            monkeypatch.setattr(f"solver.{name}", value)
        return _solve_scale_fallback(orders, resources, parts, time_limit_seconds=1, objective_profile="balanced")

    # The step that combines finished runs reaches the same plan; switch it off to test the hold itself.
    monkeypatch.setattr("solver._share_furnace_runs", lambda plan, *args: plan)
    without = run(FURNACE_HOLD_HOURS=())
    held = run(FURNACE_HOLD_HOURS=(2,))

    def runs(result):
        grouped = {}
        for op in result.operations:
            if op.stage == "Sintering":
                grouped.setdefault(op.batch_id, []).append(op)
        return grouped

    assert len(runs(without)) == 2
    assert len(runs(held)) == 1 and len(next(iter(runs(held).values()))) == 2
    assert held.metrics["dispatch_policy"].endswith("+hold2h")
    assert held.metrics["objective_value"] < without.metrics["objective_value"]
    assert held.metrics["furnace_batch_efficiency_pct"] > without.metrics["furnace_batch_efficiency_pct"]
    assert held.metrics["dispatch_candidates"] > without.metrics["dispatch_candidates"]
    # The held run starts when the later lot is ready, never before either lot.
    sintering = [op for op in held.operations if op.stage == "Sintering"]
    debinding_end = {op.work_order_id: op.end_hour for op in held.operations if op.stage == "Debinding"}
    assert {op.start_hour for op in sintering} == {max(debinding_end.values())}


@pytest.mark.parametrize("blackouts", [[], [[3.0, 4.0]], [[1.5, 2.5]]])
def test_held_furnace_plan_passes_the_independent_validator(blackouts):
    resources, parts, orders = _hold_scenario()
    resources[-1].blackout_windows = blackouts
    result = _solve_scale_fallback(orders, resources, parts, time_limit_seconds=1, objective_profile="balanced")
    validate_schedule_rows(result.operations, orders, list(parts.values()), resources)
    if not blackouts:
        assert "+hold" in result.metrics["dispatch_policy"]
    for start, end in blackouts:
        assert all(
            op.end_hour <= start or op.start_hour >= end
            for op in result.operations if op.stage == "Sintering"
        )


@pytest.mark.parametrize("seed", [0, 3, 8, 11, 17, 23, 31, 42])
def test_cp_sat_lane_plans_validate_and_never_score_worse_than_dispatch(seed):
    import random

    rng = random.Random(seed)
    resources, parts, specs, index = _small_factory()
    template = replace(specs[index], current_stage="Sintering", priority=1)
    base = parts[template.part_id]
    lane = eligible_resources(resources, base, "Sintering", plant=template.plant)[0]
    recipes = ["R-A", "R-B", "R-C"][: rng.choice([1, 2, 3])]
    pool = [base, *[part for part in parts.values() if part.id != base.id][:2]]
    for position, part in enumerate(pool):
        part.process_route = ["Sintering"]
        part.cycle_times_mins["Sintering"] = rng.choice([30, 60, 60, 90])
        part.alloy_family = base.alloy_family
        part.sintering_recipe_id = recipes[position % len(recipes)]
    lane.capacity_units = rng.choice([6, 10, 20])
    lane.continuous_feed_mins = rng.choice([10, 20, 30])
    lane.recipe_compatibility = sorted(set(recipes))
    lane.setup_changeover_mins = 0 if len(recipes) == 1 else rng.choice([15, 30, 60])
    lane.blackout_windows = [
        [start, start + rng.choice([0.5, 1])] for start in sorted(rng.sample([1, 2, 3, 4, 5], rng.choice([0, 1, 2])))
    ]
    grid = PlanningGrid(5)
    orders = [
        replace(template, id=f"o{i}", wo_number=f"o{i}", part_id=rng.choice(pool).id,
                quantity=rng.choice([2, 4, 5]), due_date_hours=rng.choice([2, 4, 6, 10]), priority=rng.choice([1, 3, 5]))
        for i in range(rng.choice([3, 5, 8]))
    ]

    result = solve(orders, [lane], parts, time_limit_seconds=1, grid=grid)
    dispatch = _solve_scale_fallback(orders, [lane], parts, time_limit_seconds=1, objective_profile="balanced",
                                     grid=grid, continuous=True)
    validate_schedule_rows(result.operations, orders, list(parts.values()), [lane], grid=grid)
    assert ("continuous_lanes_modeled" in result.metrics) != ("continuous_note" in result.metrics)
    assert result.metrics["objective_value"] <= dispatch.metrics["objective_value"]


def _mixed_furnace_factory(seed):
    import random

    rng = random.Random(seed)
    resources, parts, specs, index = _small_factory()
    template = replace(specs[index], current_stage="Sintering", priority=1)
    base = parts[template.part_id]
    lane, batch = eligible_resources(resources, base, "Sintering", plant=template.plant)[:2]
    base.process_route = ["Sintering"]
    base.cycle_times_mins["Sintering"] = rng.choice([60, 90, 120])
    lane.capacity_units = rng.choice([6, 10])
    lane.continuous_feed_mins = rng.choice([15, 30])
    lane.recipe_compatibility = [base.sintering_recipe_id]
    lane.setup_changeover_mins = 0
    lane.blackout_windows = []
    batch.capacity_units = rng.choice([10, 20])
    batch.blackout_windows = [[start, start + 1] for start in rng.sample([2, 4, 6], rng.choice([0, 1]))]
    orders = [
        replace(template, id=f"o{i}", wo_number=f"o{i}", quantity=rng.choice([2, 3, 4]),
                due_date_hours=rng.choice([2, 3, 5, 8]), priority=rng.choice([1, 3, 5]))
        for i in range(rng.choice([4, 6, 8]))
    ]
    return orders, [lane, batch], parts


@pytest.mark.parametrize("seed", [0, 1, 2, 5, 9, 13, 21, 34])
def test_cp_sat_chooses_between_batch_furnaces_and_lanes(seed):
    orders, pool, parts = _mixed_furnace_factory(seed)
    grid = PlanningGrid(5)
    result = solve(orders, pool, parts, time_limit_seconds=1, grid=grid)
    dispatch = _solve_scale_fallback(orders, pool, parts, time_limit_seconds=1, objective_profile="balanced",
                                     grid=grid, continuous=True)
    validate_schedule_rows(result.operations, orders, list(parts.values()), pool, grid=grid)
    assert result.metrics["objective_value"] <= dispatch.metrics["objective_value"]
    # The mixed choice no longer forces the whole run onto dispatch.
    assert result.metrics["solver_status"] != "HEURISTIC_CONTINUOUS_FURNACE" or "continuous_note" in result.metrics


def test_lots_left_out_of_a_batch_run_on_the_lane_and_empty_batches_do_not_run():
    orders, (lane, batch), parts = _mixed_furnace_factory(3)
    # A single small batch furnace forces some lots onto the lane.
    batch.capacity_units = 4
    orders = [replace(order, quantity=4, due_date_hours=2, priority=5) for order in orders]
    result = solve(orders, [lane, batch], parts, time_limit_seconds=1, grid=PlanningGrid(5))
    assert "continuous_lanes_modeled" in result.metrics
    on_lane = [op for op in result.operations if op.resource_id == lane.id]
    in_batch = [op for op in result.operations if op.resource_id == batch.id]
    assert on_lane and in_batch
    assert all(op.batch_id is None for op in on_lane) and all(op.batch_id for op in in_batch)
    # Every batch that runs holds at least one lot, and its lots share its times.
    by_batch = {}
    for op in in_batch:
        by_batch.setdefault(op.batch_id, set()).add((op.start_hour, op.end_hour))
    assert all(len(times) == 1 for times in by_batch.values())
    validate_schedule_rows(result.operations, orders, list(parts.values()), [lane, batch], grid=PlanningGrid(5))
