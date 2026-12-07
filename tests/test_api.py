from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone


def test_health_and_seed_are_repeatable(client):
    assert client.get("/health").status_code == 200
    assert client.get("/health/live").json()["status"] == "alive"
    first = client.post("/api/seed")
    second = client.post("/api/seed")
    assert first.status_code == second.status_code == 200
    assert second.json()["resources"] == 18
    assert second.json()["parts"] == 50
    assert second.json()["work_orders"] == 150
    board = client.get("/api/flow-board")
    assert board.status_code == 200
    assert board.json()["total_wip_orders"] == 150
    assert [item["stage"] for item in board.json()["queues"]] == [
        "Molding", "Debinding", "Sintering", "CNC Machining", "Finishing"
    ]


def test_configured_api_token_and_seed_admin_token(client, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    assert client.get("/api/flow-board").status_code == 401
    assert client.get("/api/flow-board", headers={"Authorization": "Bearer test-api-token"}).status_code == 200
    assert client.get("/api/flow-board", headers={"Authorization": "Bearer test-admin-token"}).status_code == 401
    assert client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1},
                       headers={"Authorization": "Bearer test-admin-token"}).status_code == 401
    assert client.post("/api/seed", headers={"Authorization": "Bearer test-api-token"}).status_code == 403
    assert client.post(
        "/api/import/production-events", json={"events": []},
        headers={"Authorization": "Bearer test-api-token"},
    ).status_code == 403
    assert client.post("/api/seed", headers={"Authorization": "Bearer test-admin-token"}).status_code == 200
    monkeypatch.delenv("INDOFLOW_API_TOKEN")
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")


def test_admin_token_does_not_open_or_authorize_normal_api(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    assert client.get("/api/flow-board").status_code == 401
    assert client.get(
        "/api/flow-board", headers={"Authorization": "Bearer test-admin-token"}
    ).status_code == 401
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")


def test_seed_is_disabled_in_production_by_default(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    response = client.post("/api/seed", headers={"Authorization": "Bearer test-admin-token"})
    assert response.status_code == 404
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN")


def test_optimize_persists_comparable_schedules_without_mutating_work_orders(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    before = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT current_stage, status, quantity, due_date_hours, wip_age_hours FROM work_orders ORDER BY id"
    ).fetchall()
    response = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["gantt"]["baseline"]) > 0
    assert len(data["gantt"]["optimized"]) > 0
    assert data["comparison"]["baseline"]["schedule_version_id"]
    assert data["comparison"]["optimized"]["schedule_version_id"]
    assert len(data["why_late"]["optimized"]) == data["comparison"]["optimized"]["late_orders"]
    after = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT current_stage, status, quantity, due_date_hours, wip_age_hours FROM work_orders ORDER BY id"
    ).fetchall()
    assert after == before


def test_scenario_validates_overrides_and_does_not_persist(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200
    before_versions = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT COUNT(*) FROM schedule_versions"
    ).fetchone()[0]
    response = client.post("/api/schedule/simulate", json={
        "down_resource_ids": ["CNC-3"],
        "rush_order_ids": ["wo-0001"],
        "demand_spike_pct": 10,
        "time_limit_seconds": 0.1,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["gantt"]) > 0
    assert result["scenario_inputs"]["rush_order_ids"] == ["wo-0001"]
    assert client.post("/api/schedule/simulate", json={"down_resource_ids": ["missing"]}).status_code == 422
    assert client.post("/api/schedule/simulate", json={"demand_spike_pct": 400}).status_code == 422
    after_versions = sqlite3.connect(client.app.state.database_path).execute(
        "SELECT COUNT(*) FROM schedule_versions"
    ).fetchone()[0]
    assert after_versions == before_versions


def test_prospective_order_promise_checks_capacity_without_persisting(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        work_order_count = connection.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0]
        schedule_version_count = connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0]
        sku, plant = connection.execute(
            "SELECT p.sku_code, w.plant FROM work_orders w JOIN parts p ON p.id = w.part_id LIMIT 1"
        ).fetchone()

    response = client.post("/api/schedule/promise", json={
        "sku_code": sku.lower(),
        "plant": plant,
        "quantity": 10,
        "due_date_hours": 120,
        "priority": 3,
        "time_limit_seconds": 0.1,
    })

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["estimate_only"] is True
    assert result["not_a_customer_quote"] is True
    assert result["estimate"]["completion_hours"] > 0
    assert result["estimate"]["meets_requested_due"] == (
        result["estimate"]["completion_hours"] <= 120
    )
    assert result["estimate"]["operations"]
    assert "price" in result["limitations"][0]
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == work_order_count
        assert connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0] == schedule_version_count


def test_prospective_order_promise_rejects_unknown_part_and_plant(client):
    assert client.post("/api/seed").status_code == 200
    base_request = {
        "sku_code": "UNKNOWN-SKU",
        "plant": "HOSKOTE",
        "quantity": 10,
        "due_date_hours": 120,
    }
    assert client.post("/api/schedule/promise", json=base_request).status_code == 422
    base_request["sku_code"] = client.get("/api/catalog").json()["work_orders"][0]["sku_code"]
    base_request["plant"] = "UNREGISTERED"
    assert client.post("/api/schedule/promise", json=base_request).status_code == 422


def test_production_event_ledger_is_idempotent_and_traceable(client):
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        wo_number, plant, quantity, stage, status = connection.execute(
            """SELECT wo_number, plant, quantity, current_stage, status FROM work_orders
               WHERE status NOT IN ('COMPLETED', 'QUALITY_HOLD') LIMIT 1"""
        ).fetchone()
        resource_id = connection.execute(
            "SELECT id FROM resources WHERE stage = ? AND plant = ? AND status = 'ACTIVE' LIMIT 1",
            (stage, plant),
        ).fetchone()[0]

    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200, optimized.text
    events = {
        "events": [
            {
                "source": "sample-mes",
                "external_event_id": "evt-start-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "STARTED",
                "event_at": "2026-12-07T01:00:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
            },
            {
                "source": "sample-mes",
                "external_event_id": "evt-inspect-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "INSPECTION_RECORDED",
                "event_at": "2026-12-07T01:30:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
                "readings": [{
                    "characteristic": "sample dimension A",
                    "measured_value": 10.02,
                    "unit": "mm",
                    "nominal_value": 10.0,
                    "lower_limit": 9.9,
                    "upper_limit": 10.1,
                }],
            },
            {
                "source": "sample-mes",
                "external_event_id": "evt-complete-001",
                "wo_number": wo_number,
                "stage": stage,
                "event_type": "COMPLETED",
                "event_at": "2026-12-07T02:00:00Z",
                "resource_id": resource_id,
                "lot_id": "LOT-TRACE-01",
                "batch_id": "BATCH-TRACE-01",
                "quantity": min(quantity, 10),
            },
        ]
    }
    imported = client.post("/api/import/production-events", json=events)
    assert imported.status_code == 200, imported.text
    assert imported.json()["accepted_count"] == 3
    assert imported.json()["duplicate_count"] == 0
    assert imported.json()["work_order_state_changed"] is False

    replay = client.post("/api/import/production-events", json=events)
    assert replay.status_code == 200, replay.text
    assert replay.json()["accepted_count"] == 0
    assert replay.json()["duplicate_count"] == 3

    trace = client.get(f"/api/work-orders/{wo_number}/traceability")
    assert trace.status_code == 200, trace.text
    data = trace.json()
    assert data["schedule"]["schedule_version_id"]
    assert data["schedule"]["planning_origin_at"]
    assert data["schedule"]["operations"]
    stage_plan = next(item for item in data["schedule"]["operations"] if item["stage"] == stage)
    assert stage_plan["actual_start_at"] == "2026-12-07T01:00:00Z"
    assert stage_plan["actual_completion_at"] == "2026-12-07T02:00:00Z"
    assert stage_plan["start_variance_hours"] is not None
    assert len(data["events"]) == 3
    assert data["events"][1]["readings"][0]["measured_value"] == 10.02
    assert data["automatic_release"] is False
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT status, current_stage FROM work_orders WHERE wo_number = ?", (wo_number,)
        ).fetchone() == (status, stage)

    conflicting = {"events": [{**events["events"][0], "quantity": min(quantity, 10) - 1}]}
    conflict = client.post("/api/import/production-events", json=conflicting)
    assert conflict.status_code == 409
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM production_events").fetchone()[0] == 0


def test_production_event_import_validates_references_and_timezone(client):
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        wo_number, stage = connection.execute(
            "SELECT wo_number, current_stage FROM work_orders WHERE status = 'QUEUED' LIMIT 1"
        ).fetchone()
    event = {
        "source": "sample-mes",
        "external_event_id": "evt-invalid-001",
        "wo_number": wo_number,
        "stage": stage,
        "event_type": "STARTED",
        "event_at": "2026-12-07T01:00:00",
    }
    assert client.post("/api/import/production-events", json={"events": [event]}).status_code == 422
    event["event_at"] = "2026-12-07T01:00:00Z"
    valid_first = {**event, "external_event_id": "evt-valid-before-invalid"}
    invalid_second = {**event, "external_event_id": "evt-invalid-stage", "stage": "Unregistered Stage"}
    invalid_stage = client.post("/api/import/production-events", json={"events": [valid_first, invalid_second]})
    assert invalid_stage.status_code == 422
    assert client.get("/api/work-orders/NOT-A-WO/traceability").status_code == 404
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM production_events").fetchone()[0] == 0
    event["event_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    future_timestamp = client.post("/api/import/production-events", json={"events": [event]})
    assert future_timestamp.status_code == 422


def test_simulation_keeps_locked_wip_and_excludes_quality_hold(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        locked_order_id, locked_plant = connection.execute(
            """SELECT w.id, w.plant FROM work_orders w JOIN parts p ON p.id = w.part_id
               WHERE p.requires_machining = 1 LIMIT 1"""
        ).fetchone()
        locked_resource_id = connection.execute(
            "SELECT id FROM resources WHERE stage = 'CNC Machining' AND plant = ? ORDER BY id LIMIT 1",
            (locked_plant,),
        ).fetchone()[0]
        held_order_id = connection.execute(
            "SELECT id FROM work_orders WHERE id != ? LIMIT 1", (locked_order_id,)
        ).fetchone()[0]
        connection.execute(
            "UPDATE work_orders SET current_stage = 'CNC Machining', locked_resource_id = ?, locked_until_hour = 12 WHERE id = ?",
            (locked_resource_id, locked_order_id),
        )
        connection.execute(
            "UPDATE work_orders SET status = 'QUALITY_HOLD' WHERE id = ?", (held_order_id,)
        )

    response = client.post("/api/schedule/simulate", json={"time_limit_seconds": 0.1})
    assert response.status_code == 200, response.text
    operations = response.json()["gantt"]
    assert held_order_id not in {operation["work_order_id"] for operation in operations}
    cnc = next(
        operation for operation in operations
        if operation["work_order_id"] == locked_order_id and operation["stage"] == "CNC Machining"
    )
    assert cnc["resource_id"] == locked_resource_id
    assert cnc["start_hour"] >= 12


def test_incomplete_part_master_is_rejected_before_solver_runs(client, monkeypatch):
    monkeypatch.delenv("INDOFLOW_API_TOKEN", raising=False)
    monkeypatch.delenv("INDOFLOW_ADMIN_TOKEN", raising=False)
    assert client.post("/api/seed").status_code == 200
    database_path = client.app.state.database_path
    with sqlite3.connect(database_path) as connection:
        part_id = connection.execute(
            """SELECT w.part_id FROM work_orders w
               WHERE w.status NOT IN ('COMPLETED', 'QUALITY_HOLD') LIMIT 1"""
        ).fetchone()[0]
        connection.execute("UPDATE parts SET cycle_times_mins = '{}' WHERE id = ?", (part_id,))

    response = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert response.status_code == 409
    assert "cycle time" in response.json()["detail"]
    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0] == 0
