"""Operator limits for solver time and CP-SAT model size."""

import pytest
from fastapi import FastAPI

import solver
from main import lifespan


def test_defaults_apply_without_configuration():
    assert solver.configured_solver_limits({}) == (solver.MAX_SOLVER_SECONDS, solver.CP_SAT_MODEL_UNIT_BUDGET)


def test_configured_limits_are_parsed():
    assert solver.configured_solver_limits({
        "INDOFLOW_MAX_SOLVER_SECONDS": "10", "INDOFLOW_CP_SAT_MODEL_BUDGET": "90000",
    }) == (10.0, 90_000)


@pytest.mark.parametrize("name, value", [
    ("INDOFLOW_MAX_SOLVER_SECONDS", "0.1"),
    ("INDOFLOW_MAX_SOLVER_SECONDS", "61"),
    ("INDOFLOW_MAX_SOLVER_SECONDS", "fast"),
    ("INDOFLOW_MAX_SOLVER_SECONDS", "nan"),
    ("INDOFLOW_CP_SAT_MODEL_BUDGET", "999"),
    ("INDOFLOW_CP_SAT_MODEL_BUDGET", "300001"),
    ("INDOFLOW_CP_SAT_MODEL_BUDGET", "1.5"),
])
def test_out_of_range_limits_stop_startup(name, value):
    with pytest.raises(RuntimeError, match=name):
        solver.configured_solver_limits({name: value})


async def test_startup_applies_limits_and_requires_a_long_enough_deadline(monkeypatch):
    monkeypatch.setattr(solver, "MAX_SOLVER_SECONDS", solver.MAX_SOLVER_SECONDS)
    monkeypatch.setattr(solver, "CP_SAT_MODEL_UNIT_BUDGET", solver.CP_SAT_MODEL_UNIT_BUDGET)
    monkeypatch.setenv("INDOFLOW_MAX_SOLVER_SECONDS", "10")
    monkeypatch.setenv("INDOFLOW_CP_SAT_MODEL_BUDGET", "60000")
    with pytest.raises(RuntimeError, match="at least 125"):
        async with lifespan(FastAPI()):
            pass

    monkeypatch.setenv("INDOFLOW_SOLVE_DEADLINE_SECONDS", "125")
    async with lifespan(FastAPI()):
        assert (solver.MAX_SOLVER_SECONDS, solver.CP_SAT_MODEL_UNIT_BUDGET) == (10.0, 60_000)
