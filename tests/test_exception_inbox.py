from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

PATH = "/api/exceptions"


def stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


@pytest.fixture
def quiet_factory(client):
    """Seed, then clear every exception condition so each test adds only what it checks."""
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE resources SET status = 'ACTIVE', calendar_coverage = NULL")
        db.execute(
            "UPDATE work_orders SET status = 'QUEUED', due_date_hours = 100, priority = 3, "
            "quality_hold_since = NULL, wip_age_hours = 5"
        )
    return client


def edit(client, sql: str, *params) -> None:
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute(sql, params)


def order_ids(client, count: int) -> list[str]:
    with sqlite3.connect(client.app.state.database_path) as db:
        return [row[0] for row in db.execute("SELECT id FROM work_orders ORDER BY id LIMIT ?", (count,))]


def items_by_id(client) -> dict[str, dict]:
    response = client.get(PATH)
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


def test_no_exceptions_gives_an_empty_labelled_list(quiet_factory):
    body = quiet_factory.get(PATH).json()
    assert body["items"] == [] and body["total"] == 0 and body["counts_by_kind"] == {}
    assert body["dataset_type"] == "synthetic"
    assert datetime.fromisoformat(body["generated_at"]).tzinfo is not None


def test_resource_down_is_high_severity_and_points_at_the_board(quiet_factory):
    edit(quiet_factory, "UPDATE resources SET status = 'DOWN' WHERE id = (SELECT id FROM resources ORDER BY id LIMIT 1)")
    (item,) = quiet_factory.get(PATH).json()["items"]
    assert item["kind"] == "resource_down" and item["severity"] == "high"
    assert item["id"] == f"resource_down:{item['subject_id']}"
    assert item["age_hours"] is None
    assert item["action"] == {"label": "Review the flow board", "target": "#board"}
    assert "marked down in the resource catalog" in item["detail"]


def test_quality_hold_reports_age_and_escalates_when_past_due(quiet_factory):
    held, held_unstamped, held_overdue = order_ids(quiet_factory, 3)
    since = datetime.now(timezone.utc) - timedelta(hours=30)
    edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', quality_hold_since = ? WHERE id = ?",
         stamp(since), held)
    edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD' WHERE id = ?", held_unstamped)
    edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', due_date_hours = -2 WHERE id = ?", held_overdue)
    items = items_by_id(quiet_factory)
    assert {key.split(":")[0] for key in items} == {"quality_hold"}
    assert items[f"quality_hold:{held}"]["severity"] == "medium"
    assert items[f"quality_hold:{held}"]["age_hours"] == pytest.approx(30, abs=0.2)
    assert items[f"quality_hold:{held_unstamped}"]["age_hours"] is None
    assert "hold start is not recorded" in items[f"quality_hold:{held_unstamped}"]["detail"]
    overdue = items[f"quality_hold:{held_overdue}"]
    assert overdue["severity"] == "high" and "2 h past due" in overdue["detail"]
    # Inspections can only be recorded for a timestamped hold at Quality Inspection.
    assert overdue["action"] == {"label": "Resolve the hold in your quality system or ERP", "target": None}
    edit(quiet_factory, "UPDATE work_orders SET current_stage = 'Quality Inspection' WHERE id = ?", held)
    assert items_by_id(quiet_factory)[f"quality_hold:{held}"]["action"]["target"] == "/admin#admin-floor"
    assert overdue["subject_id"] == held_overdue


def test_late_risk_uses_past_due_or_the_late_risk_flag_only_for_open_orders(quiet_factory):
    overdue, flagged_high, flagged_low, not_yet_due, done_overdue, cancelled_flag = order_ids(quiet_factory, 6)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -5.5 WHERE id = ?", overdue)
    edit(quiet_factory, "UPDATE work_orders SET status = 'LATE_RISK', priority = 5, wip_age_hours = 40 WHERE id = ?", flagged_high)
    edit(quiet_factory, "UPDATE work_orders SET status = 'LATE_RISK', priority = 3, wip_age_hours = 10 WHERE id = ?", flagged_low)
    edit(quiet_factory, "UPDATE work_orders SET status = 'COMPLETED', due_date_hours = -9 WHERE id = ?", done_overdue)
    edit(quiet_factory, "UPDATE work_orders SET status = 'CANCELLED' WHERE id = ?", cancelled_flag)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = 0 WHERE id = ?", not_yet_due)  # not yet past due
    items = items_by_id(quiet_factory)
    assert set(items) == {f"late_risk:{overdue}", f"late_risk:{flagged_high}", f"late_risk:{flagged_low}"}
    assert items[f"late_risk:{overdue}"]["severity"] == "high"
    assert items[f"late_risk:{overdue}"]["age_hours"] == 5.5
    assert "5.5 h past due on the model clock" in items[f"late_risk:{overdue}"]["detail"]
    assert items[f"late_risk:{flagged_high}"]["severity"] == "medium"
    assert items[f"late_risk:{flagged_high}"]["age_hours"] == 40
    assert items[f"late_risk:{flagged_low}"]["severity"] == "low"
    assert items[f"late_risk:{flagged_low}"]["action"] == {
        "label": "Review in the schedule optimizer", "target": "#optimizer",
    }


def test_stale_data_reports_only_calendars_whose_coverage_has_ended(quiet_factory):
    now = datetime.now(timezone.utc)
    ended = (now - timedelta(hours=48)).replace(microsecond=0).isoformat()
    current = (now + timedelta(hours=48)).replace(microsecond=0).isoformat()
    with sqlite3.connect(quiet_factory.app.state.database_path) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM resources ORDER BY id LIMIT 3")]
        for resource_id, coverage_end in zip(ids, (ended, ended, current)):
            db.execute("UPDATE resources SET calendar_coverage = ? WHERE id = ?",
                       (json.dumps({"coverage_end": coverage_end}), resource_id))
    (item,) = quiet_factory.get(PATH).json()["items"]
    assert item["kind"] == "stale_data" and item["severity"] == "medium"
    assert item["id"] == f"stale_data:calendar:{ended}"
    assert item["age_hours"] == pytest.approx(48, abs=0.2)
    assert "for 2 resources ended at" in item["detail"] and ended in item["detail"]
    assert item["action"]["target"] == "/admin#admin-intake"


def add_transfer(client, order_id: str, *, receipt, released_at: datetime, resulting_status="AWAITING_TRANSFER") -> None:
    transfer = {"origin_plant": "Plant A", "destination_plant": "Plant B", "destination_stage": "Sintering",
                "receipt": receipt}
    with sqlite3.connect(client.app.state.database_path) as db:
        batch = f"batch-{order_id}"
        db.execute(
            "INSERT INTO import_batches (id, source, actor_id, received_at, source_timestamp, created, updated, "
            "unchanged, rejected, rejected_rows) VALUES (?, 'quality', 'alice', ?, ?, 0, 1, 0, 0, '[]')",
            (batch, stamp(released_at), stamp(released_at)),
        )
        db.execute(
            "INSERT INTO quality_releases (order_id, import_batch_id, code, released_at, resulting_status, transfer) "
            "VALUES (?, ?, 'OK', ?, ?, ?)",
            (order_id, batch, stamp(released_at), resulting_status, json.dumps(transfer)),
        )


def test_transfer_awaiting_receipt_replaces_the_hold_item_and_skips_received_transfers(quiet_factory):
    waiting, received, overdue = order_ids(quiet_factory, 3)
    approved = datetime.now(timezone.utc) - timedelta(hours=12)
    for order in (waiting, overdue):
        edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', quality_hold_since = ? WHERE id = ?",
             stamp(approved - timedelta(hours=1)), order)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -1 WHERE id = ?", overdue)
    add_transfer(quiet_factory, waiting, receipt=None, released_at=approved)
    add_transfer(quiet_factory, overdue, receipt=None, released_at=approved)
    add_transfer(quiet_factory, received, resulting_status="QUEUED", released_at=approved, receipt={
        "reference": "TR-1", "arrived_at": "2026-01-01T00:00:00+00:00",
        "recorded_at": "2026-01-01T00:00:00+00:00", "actor_id": "alice",
    })
    items = items_by_id(quiet_factory)
    assert set(items) == {f"transfer_awaiting_receipt:{waiting}", f"transfer_awaiting_receipt:{overdue}"}
    item = items[f"transfer_awaiting_receipt:{waiting}"]
    assert item["kind"] == "transfer_awaiting_receipt" and item["severity"] == "medium"
    assert item["age_hours"] == pytest.approx(12, abs=0.2)
    assert "Plant A to Plant B (Sintering)" in item["detail"]
    assert item["action"]["target"] == "/admin#admin-floor"
    assert items[f"transfer_awaiting_receipt:{overdue}"]["severity"] == "high"


def test_items_sort_by_severity_then_age_then_id(quiet_factory):
    a, b, c, d, e = order_ids(quiet_factory, 5)
    now = datetime.now(timezone.utc)
    edit(quiet_factory, "UPDATE resources SET status = 'DOWN' WHERE id = (SELECT id FROM resources ORDER BY id LIMIT 1)")
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -3 WHERE id = ?", a)  # high, 3 h
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -30 WHERE id = ?", b)  # high, 30 h
    edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', quality_hold_since = ? WHERE id = ?",
         stamp(now - timedelta(hours=8)), c)  # medium, 8 h
    edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', quality_hold_since = ? WHERE id = ?",
         stamp(now - timedelta(hours=80)), d)  # medium, 80 h
    edit(quiet_factory, "UPDATE work_orders SET status = 'LATE_RISK', priority = 1 WHERE id = ?", e)  # low
    ids = [item["id"] for item in quiet_factory.get(PATH).json()["items"]]
    down = next(i for i in ids if i.startswith("resource_down:"))
    assert ids == [f"late_risk:{b}", f"late_risk:{a}", down, f"quality_hold:{d}", f"quality_hold:{c}", f"late_risk:{e}"]
    severities = [item["severity"] for item in quiet_factory.get(PATH).json()["items"]]
    assert severities == ["high", "high", "high", "medium", "medium", "low"]
    assert quiet_factory.get(PATH).json()["counts_by_kind"] == {
        "late_risk": 3, "resource_down": 1, "quality_hold": 2,
    }


def test_list_is_capped_at_200_with_the_full_total(quiet_factory):
    with sqlite3.connect(quiet_factory.app.state.database_path) as db:
        db.execute(
            "INSERT INTO work_orders (id, wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, locked_until_hour) "
            "SELECT 'extra-' || id, 'EX-' || wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, 0 FROM work_orders LIMIT 60"
        )
        db.execute("UPDATE work_orders SET due_date_hours = -1")
    body = quiet_factory.get(PATH).json()
    assert len(body["items"]) == 200
    assert body["total"] == 210 and body["counts_by_kind"] == {"late_risk": 210}
    import exception_inbox

    assert exception_inbox.MAX_ITEMS == 200


def test_cap_applies_after_sorting_and_keeps_the_total(quiet_factory, monkeypatch):
    import exception_inbox

    monkeypatch.setattr(exception_inbox, "MAX_ITEMS", 2)
    first, second, third = order_ids(quiet_factory, 3)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -1 WHERE id = ?", first)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -9 WHERE id = ?", second)
    edit(quiet_factory, "UPDATE work_orders SET status = 'LATE_RISK', priority = 1 WHERE id = ?", third)
    body = quiet_factory.get(PATH).json()
    assert [item["id"] for item in body["items"]] == [f"late_risk:{second}", f"late_risk:{first}"]
    assert body["total"] == 3


def test_endpoint_is_read_only(quiet_factory):
    (order,) = order_ids(quiet_factory, 1)
    edit(quiet_factory, "UPDATE work_orders SET due_date_hours = -4 WHERE id = ?", order)
    edit(quiet_factory, "UPDATE resources SET status = 'DOWN' WHERE id = (SELECT id FROM resources ORDER BY id LIMIT 1)")

    def snapshot():
        with sqlite3.connect(quiet_factory.app.state.database_path) as db:
            return {table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
                    for table in ("work_orders", "resources", "import_batches", "quality_releases", "schedule_versions")}

    before = snapshot()
    assert quiet_factory.get(PATH).status_code == 200
    assert snapshot() == before
    for method in (quiet_factory.post, quiet_factory.put, quiet_factory.delete):
        assert method(PATH).status_code == 405


def test_authentication_and_reviewer_access(quiet_factory, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_REVIEWER_TOKEN", "test-reviewer-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    assert quiet_factory.get(PATH).status_code == 401
    assert quiet_factory.get(PATH, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert quiet_factory.get(PATH, headers={"Authorization": "Bearer test-admin-token"}).status_code == 401
    planner = quiet_factory.get(PATH, headers={"Authorization": "Bearer test-api-token"})
    reviewer = quiet_factory.get(PATH, headers={"Authorization": "Bearer test-reviewer-token"})
    assert planner.status_code == reviewer.status_code == 200
    assert planner.json()["items"] == reviewer.json()["items"] == []


def test_items_of_unknown_age_list_the_soonest_due_first(quiet_factory):
    orders = order_ids(quiet_factory, 3)
    for order, due in zip(orders, (90, 7.5, 40)):
        edit(quiet_factory, "UPDATE work_orders SET status = 'QUALITY_HOLD', due_date_hours = ?, priority = 4 "
                            "WHERE id = ?", due, order)
    body = quiet_factory.get(PATH).json()
    assert [item["due_date_hours"] for item in body["items"]] == [7.5, 40, 90]
    assert all(item["priority"] == 4 and item["quantity"] > 0 for item in body["items"])
    board = quiet_factory.get("/api/flow-board").json()
    assert board["needs_decision"] == {
        "total": 3, "counts_by_kind": {"quality_hold": 3}, "items": body["items"],
    }
    assert board["orders_on_hold"] == 3
    held = {item["title"].split()[0] for item in body["items"]}
    assert len(board["due_next"]) == 5 and not held & {order["wo_number"] for order in board["due_next"]}
