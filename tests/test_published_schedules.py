from datetime import datetime, timedelta, timezone


def test_published_plan_comparison(client, monkeypatch):
    assert client.post("/api/seed").status_code == 200
    run = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert run.status_code == 200, run.text
    schedule_id = run.json()["comparison"]["optimized"]["schedule_version_id"]
    proposed = run.json()["gantt"]["optimized"]
    order_number = proposed[0]["wo_number"]
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    operations = [
        {
            "wo_number": op["wo_number"],
            "stage": op["stage"],
            "starts_at": (origin + timedelta(hours=op["start_hour"] + 2)).isoformat(),
            "ends_at": (origin + timedelta(hours=op["end_hour"] + 2)).isoformat(),
        }
        for op in proposed
        if op["wo_number"] == order_number
    ]
    operations.append({**operations[0], "wo_number": "EXTERNAL-ONLY"})
    payload = {
        "schedule_id": schedule_id,
        "source_system": "Test ERP",
        "source_revision": "Jan 1 / A",
        "planning_origin": origin.isoformat(),
        "operations": operations,
    }
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-test")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "admin-test")
    planner = {"Authorization": "Bearer planner-test"}
    admin = {"Authorization": "Bearer admin-test"}
    write = "/api/import/published-schedules"
    assert client.post(write, json=payload, headers=planner).status_code == 403
    assert client.post(write, json={**payload, "planning_origin": "2026-01-01T00:00:00"}, headers=admin).status_code == 422
    assert client.post(write, json={**payload, "operations": operations + operations}, headers=admin).status_code == 422
    saved = client.post(write, json=payload, headers=admin)
    assert saved.status_code == 201, saved.text
    plan_id = saved.json()["id"]
    assert client.post(write, json=payload, headers=admin).status_code == 409
    lookup = f"/api/published-schedules?schedule_id={schedule_id}"
    assert client.get(lookup).status_code == 401
    plans = client.get(lookup, headers=planner).json()
    assert any(plan["id"] == plan_id for plan in plans["items"])
    path = f"/api/published-schedules/{plan_id}/compare?schedule_id={schedule_id}"
    result = client.get(path, headers=planner)
    assert result.status_code == 200, result.text
    comparison = result.json()
    assert comparison["summary"]["earlier"] == 1
    assert comparison["summary"]["published_only"] == 1
    assert comparison["summary"]["proposed_only"] > 0
    match = next(item for item in comparison["items"] if item["wo_number"] == order_number)
    assert match["delta_hours"] == -2
    assert len(client.get(path + "&limit=1", headers=planner).json()["items"]) == 1
    baseline_id = run.json()["comparison"]["baseline"]["schedule_version_id"]
    assert client.get(path.replace(schedule_id, baseline_id), headers=planner).status_code == 422
