"""Optimizer timelines name their saved rows, with keys no longer than they need to be."""

import uuid

PLACEMENT = ("work_order_id", "stage", "resource_id", "start_hour", "end_hour", "batch_id")


def placements(rows, id_field):
    return {row[id_field]: tuple(row[name] for name in PLACEMENT) for row in rows}


def test_timeline_rows_carry_the_saved_ids(client):
    assert client.post("/api/seed", params={"profile": "compact"}).status_code == 200
    headers = {"Idempotency-Key": uuid.uuid4().hex}
    body = {"time_limit_seconds": 0.2}
    run = client.post("/api/schedule/optimize", json=body, headers=headers).json()
    for plan, rows in run["gantt"].items():
        version = run["comparison"][plan]["schedule_version_id"]
        saved = client.get(f"/api/schedules/{version}").json()["operations"]
        assert len(rows) == len(saved) > 0
        assert placements(rows, "operation_id") == placements(saved, "id")
        assert {len(row["operation_key"]) for row in rows} == {16}
        assert len({row["operation_key"] for row in rows}) == len(rows)
    assert client.post("/api/schedule/optimize", json=body, headers=headers).json() == run
    pinned = client.post("/api/schedule/optimize",
                         json={**body, "pin_operation_ids": [run["gantt"]["optimized"][0]["operation_id"]]})
    assert pinned.status_code == 200, pinned.text
    # Nothing is saved for an unnamed scenario, so its rows have no ID to offer.
    scenario = client.post("/api/schedule/simulate", json=body).json()
    assert scenario["gantt"] and not any("operation_id" in row for row in scenario["gantt"])
