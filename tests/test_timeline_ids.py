"""Optimizer timelines name their saved rows, with keys no longer than they need to be."""

import uuid

from sqlalchemy import event

from database import engine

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


def test_each_plan_is_saved_with_one_statement(client):
    """Rows with and without a furnace batch alternate; that must not split the insert into hundreds."""
    assert client.post("/api/seed", params={"profile": "compact"}).status_code == 200
    inserts = []

    def on_execute(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("INSERT INTO scheduled_operations"):
            inserts.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", on_execute)
    try:
        response = client.post("/api/schedule/optimize", json={"time_limit_seconds": 1})
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", on_execute)
    assert response.status_code == 200, response.text
    batches = [row["batch_id"] is None for row in response.json()["gantt"]["optimized"]]
    assert True in batches and False in batches
    assert len(inserts) == 2  # FIFO and optimized
