"""Synthetic seed profiles: neutral naming, solver size and honest labelling."""
import random

import pytest

import solver
from seed import (
    COMPACT_ORDER_COUNT, COMPACT_SEED, PLANT_A, PLANT_B, make_compact_resources, make_compact_work_orders,
    make_parts, make_resources,
)
from domain import OrderSpec


def _compact_specs():
    rng = random.Random(COMPACT_SEED)
    parts = make_parts(rng)
    resources = make_compact_resources()
    orders = make_compact_work_orders(parts, rng, resources)
    specs = [
        OrderSpec(
            order.id, order.wo_number, order.part_id, order.quantity, order.due_date_hours, order.priority,
            order.current_stage, order.wip_age_hours, order.status, order.locked_resource_id,
            order.locked_until_hour, order.plant, order.stage_transfers,
        )
        for order in orders
    ]
    return specs, resources, {part.id: part for part in parts}


def test_synthetic_plants_use_neutral_names():
    assert {resource.plant for resource in make_resources()} == {PLANT_A, PLANT_B}
    assert {resource.plant for resource in make_compact_resources()} == {PLANT_A, PLANT_B}


def test_compact_profile_is_deterministic_and_exercises_demo_constraints():
    first, _, _ = _compact_specs()
    second, _, _ = _compact_specs()
    assert first == second
    assert len(first) == COMPACT_ORDER_COUNT
    assert sum(order.status == "QUALITY_HOLD" for order in first) == 3
    assert sum(order.locked_resource_id is not None for order in first) == 1
    locked = next(order for order in first if order.locked_resource_id is not None)
    assert locked.status == "IN_PROGRESS"
    assert sum(bool(order.stage_transfers) for order in first) == 1


def test_compact_profile_stays_well_inside_the_cp_sat_model_budget(monkeypatch):
    specs, resources, parts = _compact_specs()
    # Keep a 30% margin so the exact model still fits after small data changes.
    monkeypatch.setattr(solver, "CP_SAT_MODEL_UNIT_BUDGET", int(solver.CP_SAT_MODEL_UNIT_BUDGET * 0.7))
    assert not solver.exceeds_cp_sat_model_budget(specs, resources, parts)


def test_compact_profile_seeds_labels_and_schedules_with_the_exact_solver(client):
    try:
        response = client.post("/api/seed", params={"profile": "compact"})
        assert response.status_code == 200, response.text
        assert response.json()["work_orders"] == COMPACT_ORDER_COUNT
        metadata = client.get("/api/factory/metadata").json()
        assert metadata["dataset_type"] == "synthetic"
        assert metadata["dataset_profile"] == "compact"

        result = client.post("/api/schedule/optimize", json={}).json()
        optimized = result["comparison"]["optimized"]
        assert optimized["provenance"]["method"] == "CP_SAT"
        checked = {
            family["id"]: family["checked"]
            for family in optimized["provenance"]["validation"]["rule_families"]
        }
        assert checked["excluded_orders"] == 3
        assert checked["wip_locks"] == 1
        assert checked["plant_transfers"] == 1
        assert checked["furnace_batches"] > 0
        objective = result["comparison"]["objective"]
        assert objective["profile"] == "balanced"
        assert objective["proposed_value"] == pytest.approx(optimized["objective_value"])
        assert objective["proposed_worse"] == (objective["proposed_value"] > objective["reference_value"])
        assert client.post("/api/seed", params={"profile": "unknown"}).status_code == 422
    finally:
        assert client.post("/api/seed").status_code == 200
    assert client.get("/api/factory/metadata").json()["dataset_profile"] == "standard"
