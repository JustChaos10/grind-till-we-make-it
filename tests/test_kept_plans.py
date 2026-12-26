"""Finished plans are kept while the factory stays the same, and early planning never gets in anyone's way."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import sqlite3
import threading
from types import SimpleNamespace
import uuid

from fastapi import FastAPI
import pytest

from domain import OperationResult, PlanningGrid
from kept_plans import KeptPlans, kept_plans, plan_key
import main
from planning_insights import plan_fingerprint
from schedule_utils import ScheduleResult
from solve_controls import SearchTurns, SolvePool, search_turns
import solver

GOALS = list(solver.OBJECTIVE_WEIGHTS)
GRID = PlanningGrid(15)
OPTIMIZE, COMPARE = "/api/schedule/optimize", "/api/schedule/objectives"


def post(client, path, body=None, **options):
    response = client.post(path, json=body or {}, **options)
    assert response.status_code == 200, response.text
    return response.json()


def run_sql(client, statement):
    with sqlite3.connect(client.app.state.database_path) as connection:
        return connection.execute(statement).fetchall()


def wait_until(turns, condition):
    with turns._changed:
        assert turns._changed.wait_for(condition, timeout=60)


def finish_early_planning():
    wait_until(search_turns, lambda: search_turns._early is None)


@pytest.fixture
def searches(client, monkeypatch):
    """The goals searched so far. The search is the real one, with a short time limit."""
    goals = []
    solve = main.run_solver

    def counted(*args, **kwargs):
        goals.append(kwargs["objective_profile"])
        return solve(*args, **kwargs)

    monkeypatch.setattr(main, "run_solver", counted)
    monkeypatch.setattr(solver, "MAX_SOLVER_SECONDS", 0.1)
    monkeypatch.setattr(main, "MAX_EARLY_SEARCH_SECONDS", 60)  # A busy test computer must not switch it off.
    yield goals
    search_turns.stop_early()
    post(client, "/api/seed")


@pytest.fixture
def small(client, searches):
    """Forty orders: the exact search, stopped by the clock, so its plans are not repeatable."""
    post(client, "/api/seed?profile=compact")
    return searches


@pytest.fixture
def large(client, searches):
    """150 orders: the dispatch rules, whose plans are always repeatable."""
    post(client, "/api/seed")
    return searches


# The store on its own.

def key_for(snapshot_id="factory", goal="balanced", seconds=1.0, deterministic=False):
    return plan_key(snapshot_id, goal, seconds, GRID, deterministic)


def a_result(reproducible=False, score=10):
    operation = OperationResult("order", "machine", "Molding", 0.0, 1.0)
    return ScheduleResult(
        "INDOFLOW_OPTIMIZED", [operation],
        {"reproducible": reproducible, "objective_value": score, "resource_busy_hours": {"machine": 1.0}},
        ["order"], {"order": 1.0}, {"order": "waited"},
    )


class Solve:
    def __init__(self, reproducible=False, scores=()):
        self.runs = 0
        self.reproducible = reproducible
        self.scores = iter(scores)

    def __call__(self):
        self.runs += 1
        return a_result(self.reproducible, next(self.scores, 10)), 12.5


def store():
    plans = KeptPlans()
    plans.use_snapshot("factory")
    return plans


def test_a_plan_that_is_not_repeatable_answers_each_button_once():
    plans, solve = store(), Solve(scores=(10, 9))
    assert plans.find_or_solve(key_for(), "optimize", solve).reused is False
    reused = plans.find_or_solve(key_for(), "compare", solve)
    assert (reused.reused, reused.elapsed_ms, solve.runs) == (True, 12.5, 1)
    assert plans.find_or_solve(key_for(), "optimize", solve).reused is False
    assert solve.runs == 2


def test_a_new_try_never_gives_a_worse_plan_than_the_kept_one():
    plans, solve = store(), Solve(scores=(10, 99, 7))
    scores = [plans.find_or_solve(key_for(), button, solve).result.metrics["objective_value"]
              for button in ("optimize", "optimize", "compare", "optimize", "compare")]
    assert solve.runs == 3
    assert scores == [10, 10, 10, 7, 7]


def test_a_plan_found_beside_another_search_is_not_handed_on_later():
    plans = store()
    entered, release = threading.Event(), threading.Event()

    def slow():
        entered.set()
        assert release.wait(10)
        return a_result(), 1.0

    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(plans.find_or_solve, key_for(), "compare", slow)
        assert entered.wait(10)
        joined = threads.submit(plans.find_or_solve, key_for(), "optimize", slow)
        plans.find_or_solve(key_for(goal="due_dates"), "optimize", Solve())
        repeatable = Solve(reproducible=True)
        plans.find_or_solve(key_for(goal="throughput"), "optimize", repeatable)
        release.set()
        assert not first.result(10).reused and joined.result(10).reused, "who waited for it still gets it"
    alone = Solve()
    assert not plans.find_or_solve(key_for(), "optimize", alone).reused
    assert not plans.find_or_solve(key_for(goal="due_dates"), "compare", alone).reused
    assert plans.find_or_solve(key_for(goal="throughput"), "compare", repeatable).reused


def test_a_plan_prepared_early_answers_both_buttons_once():
    plans, solve = store(), Solve()
    plans.prepare(key_for(), solve)
    plans.prepare(key_for(), solve)
    assert solve.runs == 1
    assert plans.find_or_solve(key_for(), "compare", solve).reused
    assert plans.find_or_solve(key_for(), "optimize", solve).reused
    assert solve.runs == 1
    plans.find_or_solve(key_for(), "optimize", solve)
    assert solve.runs == 2


def test_a_repeatable_plan_is_reused_every_time():
    plans, solve = store(), Solve(reproducible=True)
    for button in ("optimize", "optimize", "compare", "compare", "optimize"):
        plans.find_or_solve(key_for(), button, solve)
    assert solve.runs == 1


def test_changing_a_returned_plan_does_not_change_the_kept_one():
    plans, solve = store(), Solve(reproducible=True)
    for _ in range(2):  # The first is the search's own result, the second a kept plan.
        result = plans.find_or_solve(key_for(), "optimize", solve).result
        result.operations[0].start_hour = 99.0
        result.operations.clear()
        result.metrics["resource_busy_hours"]["machine"] = 99.0
        result.late_order_ids.clear()
        result.completion_hours.clear()
        result.explanations.clear()
    assert plans.find_or_solve(key_for(), "optimize", solve).result == a_result(reproducible=True)
    assert solve.runs == 1


def test_three_and_five_seconds_are_the_same_search_under_the_default_cap(monkeypatch):
    monkeypatch.setattr(solver, "MAX_SOLVER_SECONDS", 1.8)
    assert key_for(seconds=3.0) == key_for(seconds=5.0)
    monkeypatch.setattr(solver, "MAX_SOLVER_SECONDS", 10.0)
    assert key_for(seconds=3.0) != key_for(seconds=5.0)


def test_every_setting_is_part_of_the_key(monkeypatch):
    monkeypatch.delenv("INDOFLOW_TRANSPORT_CAPACITY", raising=False)
    keys = {
        key_for(), key_for(snapshot_id="changed"), key_for(goal="due_dates"), key_for(seconds=0.5),
        key_for(deterministic=True), plan_key("factory", "balanced", 1.0, PlanningGrid(5), False),
    }
    monkeypatch.setenv("INDOFLOW_TRANSPORT_CAPACITY", "{}")
    assert len(keys | {key_for()}) == 7


def test_only_the_newest_factory_and_one_plan_for_each_goal_are_kept():
    plans, solve = store(), Solve(reproducible=True)
    for seconds in (0.2, 0.4, 0.6):
        for goal in GOALS:
            plans.find_or_solve(key_for(goal=goal, seconds=seconds), "optimize", solve)
    assert len(plans._plans) == len(GOALS) and not plans._searches
    plans.use_snapshot("changed")
    assert not plans._plans


def test_a_search_that_ends_after_the_factory_changed_is_not_kept():
    plans, newer = store(), Solve(reproducible=True)

    def solve():
        # Another request reads newer data and plans it while this search runs.
        plans.use_snapshot("changed")
        plans.find_or_solve(key_for("changed"), "optimize", newer)
        return a_result(reproducible=True), 1.0

    assert plans.find_or_solve(key_for(), "compare", solve).reused is False
    assert plans.find_or_solve(key_for("changed"), "optimize", newer).reused is True
    old = Solve()
    plans.prepare(key_for(), old)
    assert old.runs == 0, "early planning for the old factory stops"


def test_the_other_button_joins_a_running_search():
    plans = store()
    entered, release = threading.Event(), threading.Event()
    runs = []

    def solve():
        runs.append(1)
        entered.set()
        assert release.wait(10)
        return a_result(), 1.0

    with ThreadPoolExecutor(2) as threads:
        first = threads.submit(plans.find_or_solve, key_for(), "compare", solve)
        assert entered.wait(10)
        second = threads.submit(plans.find_or_solve, key_for(), "optimize", solve)
        release.set()
        assert not first.result(10).reused and second.result(10).reused
    assert len(runs) == 1


def test_a_failed_search_keeps_nothing_and_holds_nobody_up():
    plans, solve = store(), Solve()

    def fail():
        raise ValueError("no plan")

    with pytest.raises(ValueError, match="no plan"):
        plans.find_or_solve(key_for(), "optimize", fail)
    assert not plans._searches
    assert plans.find_or_solve(key_for(), "compare", solve).reused is False


# Turns between planners and early planning.

async def test_a_planners_search_and_an_early_search_never_overlap():
    log = []
    started, release = threading.Event(), threading.Event()

    def early(name):
        def search():
            log.append(f"{name} starts")
            started.set()
            assert release.wait(10)
            log.append(f"{name} ends")
        return search

    pool = SolvePool(1)
    try:
        search_turns.start_early([early("first"), early("second")])
        assert await asyncio.to_thread(started.wait, 10)
        person = asyncio.create_task(pool.run(lambda: log.append("planner")))
        await asyncio.sleep(0.1)
        assert log == ["first starts"], "the planner's search waits for the running one"
        release.set()
        await asyncio.wait_for(person, 10)
        await asyncio.to_thread(finish_early_planning)
        assert log == ["first starts", "first ends", "planner", "second starts", "second ends"]
    finally:
        release.set()
        pool._executor.shutdown(wait=True)


async def test_a_short_check_does_not_wait_for_an_early_search():
    started, release = threading.Event(), threading.Event()

    def early():
        started.set()
        assert release.wait(10)

    pool = SolvePool(1)
    try:
        search_turns.start_early([early])
        assert await asyncio.to_thread(started.wait, 10)
        assert await asyncio.wait_for(pool.run(lambda: "checked", wait_for_early=False), 5) == "checked"
        assert not release.is_set()
    finally:
        release.set()
        await asyncio.to_thread(finish_early_planning)
        pool._executor.shutdown(wait=True)


async def test_early_planning_waits_for_a_search_whose_request_was_cut_off():
    entered, release, planned = threading.Event(), threading.Event(), threading.Event()

    def cut_off():
        entered.set()
        assert release.wait(10)

    pool = SolvePool(1)
    try:
        request = asyncio.create_task(pool.run(cut_off))
        assert await asyncio.to_thread(entered.wait, 10)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        search_turns.start_early([planned.set])
        assert not await asyncio.to_thread(planned.wait, 0.1)
        release.set()
        assert await asyncio.to_thread(planned.wait, 10)
    finally:
        release.set()
        pool._executor.shutdown(wait=True)


def test_early_planning_starts_only_when_no_planning_request_is_open():
    turns, planned = SearchTurns(), threading.Event()
    with turns.person():
        turns.start_early([planned.set])
        assert not planned.wait(0.1)
    assert planned.wait(10)


def test_a_newer_list_and_a_shutdown_end_early_planning():
    turns, log = SearchTurns(), []
    with turns.person():
        turns.start_early([lambda: log.append("old")])
        turns.start_early([lambda: log.append("new")])
    wait_until(turns, lambda: turns._early is None)
    with turns.person():
        turns.start_early([lambda: log.append("after shutdown")])
        turns.stop_early()
        # Returns while the planning request is still open, so a shutdown never waits for one.
        turns._executor.shutdown(wait=True)
    assert log == ["new"]


# The two buttons.

@pytest.mark.parametrize("early", [False, True])
def test_optimize_compare_and_optimize_again_search_each_goal_once(client, small, monkeypatch, early):
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", str(early))
    post(client, OPTIMIZE)
    if early:
        finish_early_planning()
        assert sorted(small) == sorted(GOALS), "every goal is ready before anyone compares"
    else:
        assert small == ["balanced"]
    options = post(client, COMPARE)["options"]
    assert [option["profile"] for option in options] == GOALS
    chosen = post(client, OPTIMIZE, {"objective_profile": "due_dates"})["comparison"]["optimized"]
    assert chosen["provenance"]["reused"] is True
    if early:
        finish_early_planning()
    assert sorted(small) == sorted(GOALS)


def test_optimize_saves_exactly_the_plan_from_the_comparison(client, small):
    asked_at = datetime.now(timezone.utc)
    option = next(row for row in post(client, COMPARE)["options"] if row["profile"] == "due_dates")
    optimized = post(client, OPTIMIZE, {"objective_profile": "due_dates"})["comparison"]["optimized"]
    saved = client.get(f"/api/schedules/{optimized['schedule_version_id']}").json()
    plan = SimpleNamespace(operations=[SimpleNamespace(**operation) for operation in saved["operations"]])
    assert plan_fingerprint(plan) == option["plan_fingerprint"]

    provenance = saved["provenance"]
    assert provenance == optimized["provenance"]
    assert provenance["reused"] is True and provenance["validation"]["passed"] is True
    assert provenance["reproducible"] is False and provenance["solve_elapsed_ms"] > 0
    solved_at, captured_at, created_at = (datetime.fromisoformat(value) for value in (
        provenance["solved_at"], provenance["captured_at"], saved["created_at"]))
    assert asked_at <= solved_at <= captured_at <= created_at


def test_a_second_optimize_is_a_new_try_unless_the_plan_is_repeatable(client, small):
    first, second = (post(client, OPTIMIZE)["comparison"]["optimized"]["provenance"] for _ in range(2))
    assert small == ["balanced", "balanced"]
    assert "reused" not in first and second["objective_value"] <= first["objective_value"]


def test_a_planner_never_saves_a_worse_plan_than_the_one_compared(client, small):
    option = next(row for row in post(client, COMPARE)["options"] if row["profile"] == "due_dates")
    scores = [post(client, OPTIMIZE, {"objective_profile": "due_dates"})["comparison"]["optimized"]["provenance"]
              ["objective_value"] for _ in ("somebody else", "the planner who compared")]
    assert small.count("due_dates") == 2
    assert scores[0] == option["objective_value"] >= scores[1]


def test_a_second_optimize_reuses_a_repeatable_plan_and_saves_its_own_version(client, large):
    first, second = (post(client, OPTIMIZE, {"time_limit_seconds": seconds})["comparison"]["optimized"]
                     for seconds in (3, 5))
    assert large == ["balanced"]
    assert first["schedule_version_id"] != second["schedule_version_id"]
    assert second["provenance"]["solve_elapsed_ms"] == first["provenance"]["solve_elapsed_ms"]
    assert (first["solver_time_limit_seconds"], second["solver_time_limit_seconds"]) == (3, 5)


@pytest.mark.parametrize("change", [
    "UPDATE work_orders SET due_date_hours = due_date_hours + 1 WHERE id = (SELECT MIN(id) FROM work_orders)",
    "UPDATE resources SET setup_changeover_mins = setup_changeover_mins + 1 WHERE id = 'CNC-1'",
    "UPDATE parts SET cycle_times_mins = json_set(cycle_times_mins, '$.Finishing', 11) "
    "WHERE id = (SELECT MIN(id) FROM parts)",
    "UPDATE resources SET blackout_windows = '[[500, 501]]' WHERE id = 'CNC-1'",
    "UPDATE resources SET plant = 'Plant-Z' WHERE id = 'CNC-1'",
    """UPDATE work_orders SET stage_transfers = '{"CNC Machining": {"plant": "Plant-B", "hours": 2.0}}'
    WHERE id = (SELECT MIN(work_orders.id) FROM work_orders JOIN parts ON parts.id = part_id
                WHERE requires_machining AND current_stage = 'Molding' AND status = 'QUEUED'
                AND plant = 'Plant-A' AND locked_resource_id IS NULL)""",
    {"INDOFLOW_PLANNING_STEP_MINUTES": "5"},
    {"INDOFLOW_TRANSPORT_CAPACITY": json.dumps({
        "docks": [{"plant": plant, "slots": 1} for plant in ("Plant-A", "Plant-B")],
        "lanes": [{"origin": "Plant-A", "destination": "Plant-B", "vehicles": 1,
                   "loading_minutes": 15, "unloading_minutes": 15}],
    })},
], ids=["order", "machine", "part", "calendar", "plant", "transfer", "grid", "transport"])
def test_any_change_of_the_inputs_searches_again(client, large, monkeypatch, change):
    post(client, OPTIMIZE)
    post(client, OPTIMIZE)
    assert len(large) == 1
    if isinstance(change, dict):
        for name, value in change.items():
            monkeypatch.setenv(name, value)
    else:
        run_sql(client, change)
    changed = post(client, OPTIMIZE)["comparison"]["optimized"]
    assert len(large) == 2 and "reused" not in changed["provenance"]


def test_pins_freeze_windows_scenarios_and_replays_never_touch_the_kept_plans(client, large, monkeypatch):
    optimized = post(client, OPTIMIZE)["comparison"]["optimized"]
    version = optimized["schedule_version_id"]
    operations = client.get(f"/api/schedules/{version}").json()["operations"]
    pin = next(row["id"] for row in operations if row["batch_id"] is None)
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "true")
    for name in ("use_snapshot", "find_or_solve", "prepare"):
        monkeypatch.setattr(kept_plans, name, lambda *_args, _name=name: pytest.fail(f"{_name} was called"))

    for body in ({"pin_operation_ids": [pin]},
                 {"freeze_window": {"source_schedule_id": version, "before_hour": 4}}):
        provenance = post(client, OPTIMIZE, body)["comparison"]["optimized"]["provenance"]
        assert provenance["operation_pins"]["source_schedule_id"] == version and "reused" not in provenance
    assert search_turns._early is None
    post(client, "/api/schedule/simulate", {"demand_spike_pct": 10})
    saved = post(client, "/api/schedule/simulate", {"demand_spike_pct": 10, "save_name": "Always searched"},
                 headers={"Idempotency-Key": str(uuid.uuid4())})
    replay = {"schedule_id": saved["saved_scenario"]["id"], "source": "verified"}
    assert post(client, "/api/schedule/replay", replay)["replayed_scenario"]["verified_result"] is True


def test_the_same_retry_key_gives_the_same_answer_without_new_rows(client, large):
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    count = "SELECT COUNT(*) FROM schedule_versions"
    first = post(client, OPTIMIZE, headers=headers)
    before = run_sql(client, count)
    assert post(client, OPTIMIZE, headers=headers) == first
    assert run_sql(client, count) == before
    post(client, OPTIMIZE, headers={"Idempotency-Key": str(uuid.uuid4())})
    assert run_sql(client, count) == [(before[0][0] + 2,)]
    assert len(large) == 1


def test_goals_found_after_the_request_was_cut_off_are_kept(client, large, monkeypatch):
    solve, entered, release = main.run_solver, threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        if kwargs["objective_profile"] == GOALS[0]:
            entered.set()
            assert release.wait(30)
        return solve(*args, **kwargs)

    monkeypatch.setattr(main, "run_solver", slow)
    # Long enough to load the factory; the first goal then uses up the rest.
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "2")
    try:
        assert client.post(COMPARE, json={}).status_code == 504
        assert entered.is_set()
    finally:
        release.set()
    # The database rows of that request are gone by now, and its search goes on without them.
    wait_until(search_turns, lambda: not search_turns._people)
    assert large == GOALS
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "30")
    assert len(post(client, COMPARE)["options"]) == len(GOALS)
    assert large == GOALS


# Early planning in the application.

def in_early_planning():
    return threading.current_thread().name.startswith("indoflow-early")


def test_an_import_during_early_planning_is_not_blocked_and_old_plans_are_not_used(client, large, monkeypatch):
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "true")
    solve, entered, release = main.run_solver, threading.Event(), threading.Event()

    def held_up(*args, **kwargs):
        if in_early_planning():
            entered.set()
            assert release.wait(30)
        return solve(*args, **kwargs)

    monkeypatch.setattr(main, "run_solver", held_up)
    try:
        post(client, OPTIMIZE)
        assert entered.wait(10)
        # Needs the exclusive factory lock, while the early search is still running.
        imported = post(client, "/api/import/calendar", {"rows": [
            {"resource_id": "CNC-1", "blackout_windows": [[500, 501]]}]})
        assert imported["updated"] == 1 and not release.is_set()
    finally:
        release.set()
    finish_early_planning()
    before = len(large)
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "false")
    chosen = post(client, OPTIMIZE, {"objective_profile": "due_dates"})["comparison"]["optimized"]
    post(client, COMPARE)
    assert "reused" not in chosen["provenance"]
    assert sorted(large[before:]) == sorted(GOALS), "every goal is searched again for the new calendar"


def test_a_goal_that_fails_early_is_searched_when_somebody_asks(client, large, monkeypatch):
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "true")
    solve = main.run_solver

    def fail_early(*args, **kwargs):
        if in_early_planning() and kwargs["objective_profile"] == "due_dates":
            raise solver.SchedulingError("no plan")
        return solve(*args, **kwargs)

    monkeypatch.setattr(main, "run_solver", fail_early)
    post(client, OPTIMIZE)
    finish_early_planning()
    assert sorted(large) == sorted(set(GOALS) - {"due_dates"}), "the other goals are still planned"
    assert len(post(client, COMPARE)["options"]) == len(GOALS)
    assert sorted(large) == sorted(GOALS)


def test_early_planning_is_off_unless_it_is_switched_on(client, large, monkeypatch):
    post(client, OPTIMIZE)
    assert search_turns._early is None and large == ["balanced"]
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "maybe")
    with pytest.raises(RuntimeError, match="INDOFLOW_EARLY_PLANNING must be true or false"):
        main.early_planning_enabled()


@pytest.mark.parametrize("setting, value", [
    ("time limit", 10.0),  # Optimize asks for 3 seconds and Compare goals for 5, so they search differently.
    ("slow search", 0),
])
def test_early_planning_is_skipped_when_it_would_not_help(client, large, monkeypatch, setting, value):
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "true")
    monkeypatch.setattr(*((solver, "MAX_SOLVER_SECONDS") if setting == "time limit"
                          else (main, "MAX_EARLY_SEARCH_SECONDS")), value)
    post(client, OPTIMIZE, {"time_limit_seconds": 3})
    assert search_turns._early is None and large == ["balanced"]


def test_the_deadline_allows_for_an_early_search_before_a_repeatable_comparison(monkeypatch):
    monkeypatch.setenv("INDOFLOW_DETERMINISTIC_SEARCH", "true")
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", str(5 * solver.deterministic_wall_seconds(1.8) + 5))
    main._check_solve_deadline(1.8, 0)
    monkeypatch.setenv("INDOFLOW_EARLY_PLANNING", "true")
    with pytest.raises(RuntimeError, match="INDOFLOW_SOLVE_DEADLINE_SECONDS must be at least"):
        main._check_solve_deadline(1.8, 0)


async def test_a_shutdown_forgets_the_plans_and_starts_nothing_more():
    planned = threading.Event()
    with search_turns.person():
        async with main.lifespan(FastAPI()):
            kept_plans.use_snapshot("factory")
            kept_plans.find_or_solve(key_for(), "optimize", Solve())
            search_turns.start_early([planned.set])
        assert not kept_plans._plans and search_turns._early is None
    assert not planned.wait(0.1)
