"""Which lots share a furnace run is a solver decision, checked here against exhaustive search."""

from __future__ import annotations

import random
import subprocess
import sys
from dataclasses import replace
from itertools import permutations, product
from pathlib import Path
from types import SimpleNamespace

import pytest
from ortools.sat.python import cp_model

import baseline
import solver
from domain import ALLOYS, OperationResult, OrderSpec, PlanningGrid
from seed import make_compact_resources, make_compact_work_orders, make_parts
from solver import OBJECTIVE_WEIGHTS, _closed_windows, _solve_scale_fallback, schedule_objective_value, solve
from validator import validate_schedule_rows

GRID = PlanningGrid(15)


def _part(part_id, *, sintering_minutes, debinding_minutes=60, recipe="R1"):
    return SimpleNamespace(
        id=part_id, sku_code=part_id, tool_id=None, requires_machining=False, alloy_family=ALLOYS[0],
        process_route=["Debinding", "Sintering"], sintering_recipe_id=recipe, debinding_recipe_id=None,
        cycle_times_mins={"Debinding": debinding_minutes, "Sintering": sintering_minutes},
    )


def _resource(resource_id, stage, capacity, *, blackout_windows=(), recipes=()):
    return SimpleNamespace(
        id=resource_id, name=resource_id, stage=stage, plant="Plant-A", status="ACTIVE", capacity_units=capacity,
        alloy_compatibility=[ALLOYS[0]], recipe_compatibility=list(recipes), setup_changeover_mins=0,
        continuous_feed_mins=None, blackout_windows=[list(window) for window in blackout_windows],
    )


def _lot(lot_id, part, *, quantity, due, priority=1, stage="Sintering"):
    return OrderSpec(lot_id, lot_id, part.id, quantity, due, priority, stage, 0.0, plant="Plant-A")


def _runs(result):
    runs = {}
    for op in result.operations:
        if op.stage == "Sintering":
            runs.setdefault((op.resource_id, op.batch_id), []).append(op)
    return runs


def test_a_ready_lot_is_not_held_for_a_later_lot_of_the_same_recipe():
    part = _part("p", sintering_minutes=120, debinding_minutes=600)
    parts = {part.id: part}
    resources = [_resource("F", "Sintering", 50), _resource("D", "Debinding", 50)]
    orders = [
        _lot("ready", part, quantity=2, due=3),
        _lot("later", part, quantity=10, due=30, stage="Debinding"),
    ]
    result = solve(orders, resources, parts, objective_profile="on_time_delivery", grid=GRID)
    validate_schedule_rows(result.operations, orders, [part], resources, grid=GRID)
    # Grouping both lots up front would hold the ready lot until hour 10 and make it late.
    assert result.metrics["solver_status"] == "OPTIMAL"
    assert result.metrics["late_orders"] == 0
    assert result.completion_hours["ready"] <= 3


def test_lots_share_a_run_when_that_finishes_them_sooner():
    short, long = _part("short", sintering_minutes=120), _part("long", sintering_minutes=240)
    parts = {part.id: part for part in (short, long)}
    resources = [_resource("F", "Sintering", 20)]
    orders = [_lot("a", short, quantity=10, due=4), _lot("b", long, quantity=10, due=4)]
    result = solve(orders, resources, parts, objective_profile="on_time_delivery", grid=GRID)
    validate_schedule_rows(result.operations, orders, [short, long], resources, grid=GRID)
    # Alone, one of them would finish after hour 4. The shared run lasts as long as its longest cycle.
    (members,) = _runs(result).values()
    assert {(op.start_hour, op.end_hour) for op in members} == {(0, 4)}
    assert result.metrics["late_orders"] == 0


def _partitions(items):
    if not items:
        yield []
        return
    first, *rest = items
    for partition in _partitions(rest):
        yield [[first], *partition]
        for index, group in enumerate(partition):
            yield [*partition[:index], [first, *group], *partition[index + 1:]]


def _exhaustive_best(orders, parts, furnaces, release_ticks, objective):
    """The true optimum: every grouping, furnace choice and sequence, each started as early as possible."""
    best = None
    duration = {order.id: GRID.minutes_to_ticks(parts[order.part_id].cycle_times_mins["Sintering"]) for order in orders}
    for groups in _partitions(orders):
        if any(len({parts[order.part_id].sintering_recipe_id for order in group}) > 1 for group in groups):
            continue
        for assignment in product(furnaces, repeat=len(groups)):
            if any(
                sum(order.quantity for order in group) > furnace.capacity_units
                or (furnace.recipe_compatibility
                    and parts[group[0].part_id].sintering_recipe_id not in furnace.recipe_compatibility)
                for group, furnace in zip(groups, assignment)
            ):
                continue
            for sequence in permutations(range(len(groups))):
                free, operations = {furnace.id: 0 for furnace in furnaces}, []
                for position in sequence:
                    group, furnace = groups[position], assignment[position]
                    run = max(duration[order.id] for order in group)
                    start = max(free[furnace.id], *(release_ticks[order.id] for order in group))
                    start = GRID.next_open_tick(start, run, furnace)
                    free[furnace.id] = start + run
                    operations += [
                        OperationResult(order.id, furnace.id, "Sintering", GRID.ticks_to_hours(start),
                                        GRID.ticks_to_hours(start + run), f"run-{position}")
                        for order in group
                    ]
                score = schedule_objective_value(orders, operations, objective_profile=objective, grid=GRID)
                best = score if best is None else min(best, score)
    return best


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("objective", ["balanced", "on_time_delivery", "fewer_furnace_runs"])
def test_a_proven_plan_matches_exhaustive_search(seed, objective):
    rng = random.Random(seed)
    parts = {
        part.id: part for part in (
            _part(f"p{index}", sintering_minutes=rng.choice([60, 90, 150]),
                  debinding_minutes=rng.choice([60, 180, 300]), recipe=rng.choice(["R1", "R1", "R2"]))
            for index in range(4)
        )
    }
    furnaces = [
        _resource("F1", "Sintering", rng.choice([8, 12]), blackout_windows=rng.choice([[], [[2, 3]]])),
        _resource("F2", "Sintering", rng.choice([6, 10]), recipes=rng.choice([[], ["R1"]])),
    ][: rng.choice([1, 2])]
    orders, release_ticks = [], {}
    for index, part in enumerate(parts.values()):
        waits = rng.random() < 0.5
        orders.append(_lot(
            f"lot-{index}", part, quantity=rng.choice([2, 4, 6]), due=rng.choice([2, 3, 5, 8]),
            priority=rng.choice([1, 3, 5]), stage="Debinding" if waits else "Sintering",
        ))
        release_ticks[orders[-1].id] = GRID.minutes_to_ticks(part.cycle_times_mins["Debinding"]) if waits else 0
    # One vessel per lot, so a lot's arrival at the furnace never depends on another lot.
    vessels = [_resource(f"D{index}", "Debinding", 50) for index in range(len(orders))]
    result = solve(orders, [*furnaces, *vessels], parts, time_limit_seconds=5, objective_profile=objective, grid=GRID)
    validate_schedule_rows(result.operations, orders, list(parts.values()), [*furnaces, *vessels], grid=GRID)
    best = _exhaustive_best(orders, parts, furnaces, release_ticks, objective)
    assert result.metrics["objective_value"] >= best
    if result.metrics["solver_status"] == "OPTIMAL":
        assert result.metrics["objective_value"] == best


def _random_compact_factory(seed):
    rng = random.Random(seed)
    parts, resources = make_parts(rng), make_compact_resources()
    orders = [
        OrderSpec(
            order.id, order.wo_number, order.part_id, order.quantity, order.due_date_hours, order.priority,
            order.current_stage, order.wip_age_hours, order.status, order.locked_resource_id,
            order.locked_until_hour, order.plant, order.stage_transfers,
        )
        for order in make_compact_work_orders(parts, rng, resources)
    ]
    return orders, resources, {part.id: part for part in parts}


@pytest.mark.parametrize("seed, objective", list(enumerate(OBJECTIVE_WEIGHTS)))
def test_the_returned_plan_is_never_worse_than_the_best_dispatch_plan(seed, objective):
    orders, resources, parts = _random_compact_factory(seed)
    live = [order for order in orders if order.status != "QUALITY_HOLD"]
    dispatch = _solve_scale_fallback(live, resources, parts, time_limit_seconds=1, objective_profile=objective)
    result = solve(orders, resources, parts, time_limit_seconds=0.5, objective_profile=objective)
    validate_schedule_rows(result.operations, live, list(parts.values()), resources)
    assert result.metrics["objective_value"] <= dispatch.metrics["objective_value"]


def test_a_search_that_runs_out_of_time_returns_the_dispatch_plan(monkeypatch):
    orders, resources, parts = _random_compact_factory(3)
    live = [order for order in orders if order.status != "QUALITY_HOLD"]
    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda self, model: cp_model.UNKNOWN)
    monkeypatch.setattr(cp_model.CpSolver, "WallTime", lambda self: 0.0)
    result = solve(orders, resources, parts, objective_profile="balanced")
    dispatch = _solve_scale_fallback(live, resources, parts, time_limit_seconds=1, objective_profile="balanced")
    validate_schedule_rows(result.operations, live, list(parts.values()), resources)
    assert result.metrics["solver_status"] == "HEURISTIC_FALLBACK"
    assert result.metrics["cp_sat_status"] == "UNKNOWN"
    assert result.metrics["objective_value"] == dispatch.metrics["objective_value"]
    # No bound was proven, so none is reported.
    assert result.metrics["objective_lower_bound"] is None and result.metrics["optimality_gap_pct"] is None
    assert result.metrics["reproducible"] is False


def test_a_lock_and_a_closure_on_one_machine_can_overlap():
    furnace = _resource("F", "Sintering", 20, blackout_windows=[[2, 4], [3, 5], [9, 10]])
    assert _closed_windows(furnace, 3.0, GRID) == [(0, 20), (36, 40)]
    part = _part("p", sintering_minutes=60)
    held = replace(_lot("held", part, quantity=2, due=8), locked_resource_id="F", locked_until_hour=3.0)
    result = solve([held], [furnace], {part.id: part}, grid=GRID)
    validate_schedule_rows(result.operations, [held], [part], [furnace], grid=GRID)
    assert result.completion_hours["held"] == 6


def test_the_search_starts_from_a_complete_feasible_plan(monkeypatch):
    """The hint makes a first plan available before the search improves on it."""
    orders, resources, parts = _random_compact_factory(5)
    solve_model, checked = cp_model.CpSolver.Solve, []

    def solve_hint_only(self, model, *args, **kwargs):
        proto = model.Proto()
        hinted = set(proto.solution_hint.vars)
        unhinted = [
            variable.name for index, variable in enumerate(proto.variables)
            if list(variable.domain) != [variable.domain[0]] * 2 and index not in hinted
        ]
        # A hint with nothing missing can abort the process; see the next test.
        assert unhinted == ["makespan"]
        fixed = cp_model.CpSolver()
        fixed.parameters.cp_model_presolve = False
        fixed.parameters.fix_variables_to_their_hinted_value = True
        checked.append(solve_model(fixed, model))
        return solve_model(self, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "Solve", solve_hint_only)
    for objective in OBJECTIVE_WEIGHTS:
        solver.solve(orders, resources, parts, time_limit_seconds=0.1, objective_profile=objective)
    assert checked == [cp_model.OPTIMAL] * len(OBJECTIVE_WEIGHTS)


def test_a_repeatable_search_survives_the_safety_clock():
    """OR-Tools 9.15 aborted the whole process when a search stopped just after its first plan."""
    script = """
import solver
from tests.test_furnace_grouping import _random_compact_factory

orders, resources, parts = _random_compact_factory(1)
solver.DETERMINISTIC_MIN_WALL_SECONDS = 0
cut_short = 0
for factor in (0.05, 0.15, 0.25, 0.4, 0.6):
    solver.DETERMINISTIC_WALL_FACTOR = factor
    result = solver.solve(orders, resources, parts, time_limit_seconds=1.8, deterministic=True)
    cut_short += not result.metrics["reproducible"]  # A fast machine finishes inside the longer clocks.
    assert result.completion_hours
assert cut_short, "no search was cut short"
print("survived")
"""
    finished = subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=120,
    )
    assert (finished.returncode, finished.stdout.strip()) == (0, "survived"), finished.stderr[-2000:]


def test_each_goal_prices_a_furnace_run_as_documented():
    part = _part("p", sintering_minutes=600, debinding_minutes=120)
    parts = {part.id: part}
    resources = [_resource("F1", "Sintering", 20), _resource("F2", "Sintering", 20), _resource("D", "Debinding", 20)]
    orders = [_lot("ready", part, quantity=5, due=100), _lot("soon", part, quantity=5, due=100, stage="Debinding")]
    runs, waits = {}, {}
    for objective in ("balanced", "earlier_completion", "fewer_furnace_runs"):
        result = solve(orders, resources, parts, objective_profile=objective, grid=GRID)
        validate_schedule_rows(result.operations, orders, [part], resources, grid=GRID)
        assert result.metrics["solver_status"] == "OPTIMAL"
        runs[objective], waits[objective] = result.metrics["furnace_runs"], result.completion_hours["ready"] - 10
    # Waiting two hours to share saves a run: worth it unless runs are free.
    assert runs == {"balanced": 1, "earlier_completion": 2, "fewer_furnace_runs": 1}
    assert waits == {"balanced": 2, "earlier_completion": 0, "fewer_furnace_runs": 2}


@pytest.mark.parametrize("objective, expected_runs", [("balanced", 2), ("fewer_furnace_runs", 1)])
def test_only_the_furnace_goal_trades_lateness_for_a_run(objective, expected_runs):
    part = _part("p", sintering_minutes=600, debinding_minutes=120)
    resources = [_resource("F1", "Sintering", 20), _resource("F2", "Sintering", 20), _resource("D", "Debinding", 20)]
    orders = [_lot("ready", part, quantity=5, due=10), _lot("soon", part, quantity=5, due=100, stage="Debinding")]
    result = solve(orders, resources, {part.id: part}, objective_profile=objective, grid=GRID)
    # Sharing makes the lowest-priority ready lot two hours late: less than the day a run is worth.
    assert result.metrics["solver_status"] == "OPTIMAL"
    assert (result.metrics["furnace_runs"], result.metrics["late_orders"]) == (expected_runs, 2 - expected_runs)


@pytest.mark.parametrize("seed", range(6))
def test_combining_furnace_runs_keeps_every_rule_and_never_scores_worse(monkeypatch, seed):
    orders, resources, parts = _random_compact_factory(seed + 20)
    live = [order for order in orders if order.status != "QUALITY_HOLD"]
    for objective in ("balanced", "fewer_furnace_runs"):
        def dispatch():
            return _solve_scale_fallback(live, resources, parts, time_limit_seconds=1, objective_profile=objective)

        combined, again = dispatch(), dispatch()
        validate_schedule_rows(combined.operations, live, list(parts.values()), resources)
        assert combined.operations == again.operations
        with monkeypatch.context() as patch:
            patch.setattr(solver, "FURNACE_SHARING_ORDER_BUDGET", 0)
            patch.setattr(solver, "_share_furnace_runs", lambda plan, *args: plan)
            separate = dispatch()
        assert combined.metrics["objective_value"] < separate.metrics["objective_value"]
        assert combined.metrics["furnace_runs"] < separate.metrics["furnace_runs"]


def test_a_due_hour_between_planning_steps_is_not_rounded_up():
    part = _part("p", sintering_minutes=120)
    furnace = _resource("F", "Sintering", 20)
    order = _lot("lot", part, quantity=5, due=1.9)
    result = solve([order], [furnace], {part.id: part}, objective_profile="on_time_delivery", grid=GRID)
    # It finishes at hour 2.0. Rounding 1.9 up to the next 15-minute step would call that on time.
    assert result.metrics["late_orders"] == result.metrics["objective_value"] == 1


def test_waits_are_reported_with_their_length_and_machine():
    part = _part("p", sintering_minutes=120)
    furnace = _resource("F", "Sintering", 5)
    orders = [_lot("first", part, quantity=5, due=2, priority=5), _lot("second", part, quantity=5, due=3)]
    result = solve(orders, [furnace], {part.id: part}, grid=GRID)
    waited = {op.work_order_id: op.delay_reason for op in result.operations}
    assert waited == {"first": None, "second": "Waited 2 h for furnace F"}
    assert result.explanations == {"second": "Longest wait: 2 h for furnace F"}
    alone = solve([_lot("late", part, quantity=5, due=1)], [furnace], {part.id: part}, grid=GRID)
    assert alone.explanations == {"late": "Its remaining work alone takes 2 h, past its due hour"}


def test_the_fifo_reference_shares_a_run_only_with_lots_already_waiting():
    part, other = _part("p", sintering_minutes=120), _part("q", sintering_minutes=120, recipe="R2")
    parts = {part.id: part, other.id: other}
    furnace = _resource("F", "Sintering", 20)
    orders = [
        _lot("1", other, quantity=5, due=50), _lot("2", part, quantity=5, due=50), _lot("3", part, quantity=5, due=50),
        _lot("4", part, quantity=15, due=50),
    ]
    result = baseline.schedule(orders, [furnace], parts, grid=GRID)
    validate_schedule_rows(result.operations, orders, list(parts.values()), [furnace], grid=GRID)
    runs = sorted((op.start_hour, op.work_order_id, op.batch_id) for op in result.operations)
    # Lots 2 and 3 wait together for recipe R1. Lot 4 no longer fits, so it runs alone.
    assert runs == [(0, "1", "FIFO-0001"), (2, "2", "FIFO-0002"), (2, "3", "FIFO-0002"), (4, "4", "FIFO-0003")]
    assert result.metrics["furnace_runs"] == 3
