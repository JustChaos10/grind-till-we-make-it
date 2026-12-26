"""Saved scenarios use reproducible search; the runtime fingerprint ignores comments."""

from pathlib import Path

import pytest

import replay_verification
import solver
from replay_verification import _code_structure, schedule_result_fingerprint
from tests.test_seed_profiles import _compact_specs


def test_deterministic_search_returns_the_same_plan_and_says_so():
    specs, resources, parts = _compact_specs()
    first = solver.solve(specs, resources, parts, time_limit_seconds=0.5, deterministic=True)
    second = solver.solve(specs, resources, parts, time_limit_seconds=0.5, deterministic=True)
    assert first.metrics["cp_sat_status"] in ("OPTIMAL", "FEASIBLE")
    assert first.metrics["search_mode"] == "deterministic"
    assert first.metrics["reproducible"] is True
    assert schedule_result_fingerprint(first) == schedule_result_fingerprint(second)


def test_time_limited_parallel_search_is_not_marked_reproducible():
    specs, resources, parts = _compact_specs()
    result = solver.solve(specs, resources, parts, time_limit_seconds=0.5)
    assert result.metrics["search_mode"] == "parallel_time_limit"
    assert result.metrics["reproducible"] is False


def test_deterministic_search_stopped_by_the_wall_clock_is_not_reproducible(monkeypatch):
    specs, resources, parts = _compact_specs()
    monkeypatch.setattr(solver, "DETERMINISTIC_WALL_FACTOR", 0.001)
    monkeypatch.setattr(solver, "DETERMINISTIC_MIN_WALL_SECONDS", 0)
    result = solver.solve(specs, resources, parts, time_limit_seconds=1, deterministic=True)
    assert result.metrics["search_mode"] == "deterministic"
    assert result.metrics["reproducible"] is False


def test_dispatch_plans_are_reproducible(monkeypatch):
    specs, resources, parts = _compact_specs()
    monkeypatch.setattr(solver, "CP_SAT_MODEL_UNIT_BUDGET", 0)
    result = solver.solve(specs, resources, parts, time_limit_seconds=0.5)
    assert result.metrics["search_mode"] == "dispatch"
    assert result.metrics["reproducible"] is True


@pytest.mark.parametrize("edited, same", [
    ('def f(x):\n    """Changed docstring."""\n    return x + 1  # new comment\n', True),
    ('def f(x):\n\n    return (x\n            + 1)\n', True),
    ('def f(x):\n    """Return x plus one."""\n    return x + 2\n', False),
    ('def f(x):\n    """Return x plus one."""\n    return x + 1 or "label"\n', False),
])
def test_runtime_fingerprint_ignores_comments_docstrings_and_formatting(edited, same):
    original = 'def f(x):\n    """Return x plus one."""\n    return x + 1\n'
    assert (_code_structure(original) == _code_structure(edited)) is same


def test_saved_cp_sat_scenario_passes_verified_replay(client):
    import sqlite3

    try:
        assert client.post("/api/seed", params={"profile": "compact"}).status_code == 200
        saved = client.post(
            "/api/schedule/simulate",
            json={"save_name": "Deterministic replay", "time_limit_seconds": 0.5},
            headers={"Idempotency-Key": "deterministic-replay"},
        )
        assert saved.status_code == 200, saved.text
        assert saved.json()["provenance"]["scenario"]["method"] == "CP_SAT"
        scenario_id = saved.json()["saved_scenario"]["id"]
        request = {"schedule_id": scenario_id, "source": "verified"}

        replay = client.post("/api/schedule/replay", json=request)
        assert replay.status_code == 200, replay.text
        assert replay.json()["replayed_scenario"]["verified_result"] is True

        with sqlite3.connect(client.app.state.database_path) as connection:
            connection.execute(
                "UPDATE schedule_versions SET provenance = "
                "json_set(provenance, '$.replay_verification.reproducible', json('false')) WHERE id = ?",
                (scenario_id,),
            )
        refused = client.post("/api/schedule/replay", json=request)
        assert refused.status_code == 409
        assert "wall-clock safety limit" in refused.json()["detail"]
    finally:
        assert client.post("/api/seed").status_code == 200


@pytest.mark.parametrize("reproducible, message", [
    (False, "cannot be reproduced"),
    (True, "integrity check"),
])
def test_replay_bundles_refuse_searches_that_cannot_be_reproduced(reproducible, message):
    from verify_replay_bundle import BUNDLE_VERSION, check_bundle

    fingerprint = "sha256:" + "0" * 64
    bundle = {
        "bundle_version": BUNDLE_VERSION,
        "snapshot_version": 1,
        "verification": {
            "version": 2, "reproducible": reproducible,
            "runtime": fingerprint, "reference": fingerprint, "scenario": fingerprint,
        },
        "scenario_inputs": {},
        "captured_at": "2026-12-03T00:00:00+00:00",
        "factory_snapshot": {},
    }
    with pytest.raises(ValueError, match=message):
        check_bundle(bundle, 1)


@pytest.mark.parametrize("value, expected", [("", False), ("false", False), ("1", True), ("TRUE", True)])
def test_deterministic_search_setting_is_parsed(monkeypatch, value, expected):
    import main

    monkeypatch.setenv("INDOFLOW_DETERMINISTIC_SEARCH", value)
    assert main.deterministic_search_enabled() is expected


async def test_deterministic_search_needs_a_deadline_for_every_objective(monkeypatch):
    from fastapi import FastAPI

    from main import lifespan

    monkeypatch.setenv("INDOFLOW_DETERMINISTIC_SEARCH", "maybe")
    with pytest.raises(RuntimeError, match="must be true or false"):
        async with lifespan(FastAPI()):
            pass
    monkeypatch.setenv("INDOFLOW_DETERMINISTIC_SEARCH", "true")
    with pytest.raises(RuntimeError, match="at least 59"):
        async with lifespan(FastAPI()):
            pass
    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "60")
    async with lifespan(FastAPI()):
        pass


def test_deterministic_search_repeats_optimize_and_objective_results(client, monkeypatch):
    import main

    # Without kept plans, every run has to search again.
    monkeypatch.setattr(main.kept_plans, "use_snapshot", lambda _snapshot_id: None)
    try:
        assert client.post("/api/seed", params={"profile": "compact"}).status_code == 200
        monkeypatch.setenv("INDOFLOW_DETERMINISTIC_SEARCH", "true")
        runs = [client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.2,
                                                           "objective_profile": "on_time_delivery"}).json()
                for _ in range(2)]
        plans = [[(op["work_order_id"], op["stage"], op["resource_id"], op["start_hour"])
                  for op in run["gantt"]["optimized"]] for run in runs]
        assert plans[0] == plans[1]
        assert runs[0]["comparison"]["optimized"]["cp_sat_status"] in ("OPTIMAL", "FEASIBLE")
        assert runs[0]["comparison"]["optimized"]["reproducible"] is True
        assert runs[0]["comparison"]["optimized"]["search_mode"] == "deterministic"
        comparisons = [client.post("/api/schedule/objectives", json={"time_limit_seconds": 0.3}).json()
                       for _ in range(2)]
        assert [option["plan_fingerprint"] for option in comparisons[0]["options"]] == [
            option["plan_fingerprint"] for option in comparisons[1]["options"]
        ]
    finally:
        assert client.post("/api/seed").status_code == 200


@pytest.mark.parametrize("module", ["transport_capacity.py", "plant_transfers.py"])
def test_runtime_fingerprint_covers_the_transport_rules(monkeypatch, module):
    original = replay_verification.solver_runtime()
    read_text = Path.read_text

    def edited(path, *args, **kwargs):
        source = read_text(path, *args, **kwargs)
        return source + "\nCHANGED = True\n" if path.name == module else source

    monkeypatch.setattr(Path, "read_text", edited)
    assert replay_verification.solver_runtime.__wrapped__() != original
