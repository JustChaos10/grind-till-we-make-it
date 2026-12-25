"""Screens about current work must cost the same however many finished orders the factory keeps."""

from collections import Counter
import re
import sqlite3

import pytest
from sqlalchemy import event

from database import engine
from models import WorkOrder

PATHS = ("/api/flow-board", "/api/catalog", "/api/exceptions")
FINISHED = ("COMPLETED", "CANCELLED", "Completed", "cancelled")
COPIES = 5


@pytest.fixture
def factory(client):
    """A seeded factory with every kind of open order: queued, late, held, awaiting transfer, odd spellings."""
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        ids = [row[0] for row in db.execute("SELECT id FROM work_orders ORDER BY id")]
        statuses = ("QUEUED", "queued", "IN_PROGRESS", "LATE_RISK", "late_risk", "QUALITY_HOLD", "Quality_Hold", "PAUSED")
        for index, order_id in enumerate(ids):
            db.execute("UPDATE work_orders SET status = ?, due_date_hours = ? WHERE id = ?",
                       (statuses[index % len(statuses)], (index * 37) % 400 - 100, order_id))
        db.execute("INSERT INTO import_batches (id, source, received_at, created, updated, unchanged, rejected, "
                   "rejected_rows) VALUES ('approval', 'quality', '2026-01-01 00:00:00', 0, 1, 0, 0, '[]')")
        db.execute("UPDATE resources SET status = 'DOWN' WHERE id = (SELECT MIN(id) FROM resources)")
        add_approved_transfer(db, ids[5])
    yield client
    assert client.post("/api/seed").status_code == 200


def add_approved_transfer(db, order_id):
    db.execute("INSERT INTO quality_releases (order_id, import_batch_id, code, released_at, resulting_status, transfer) "
               "VALUES (?, 'approval', 'OK', '2026-01-01 00:00:00', 'AWAITING_TRANSFER', '{\"receipt\": null}')", (order_id,))


def add_finished_orders(client) -> int:
    """Finish a copy of every order: past due, held long ago and at the same stages as the open ones."""
    with sqlite3.connect(client.app.state.database_path) as db:
        for copy in range(COPIES):
            db.execute(
                "INSERT INTO work_orders (id, wo_number, part_id, plant, quantity, due_date_hours, priority, current_stage, "
                "status, wip_age_hours, quality_hold_since, locked_until_hour) SELECT ? || id, ? || wo_number, part_id, "
                "plant, quantity, -500, 5, current_stage, ?, 999, '2026-01-01 00:00:00', 0 "
                "FROM work_orders WHERE id NOT LIKE 'done-%'",
                (f"done-{copy}-", f"A{copy}-", FINISHED[copy % len(FINISHED)]),
            )
        # An approved transfer whose order was later finished no longer needs a receipt.
        add_approved_transfer(db, db.execute("SELECT MIN(id) FROM work_orders WHERE id LIKE 'done-%'").fetchone()[0])
        return db.execute("SELECT COUNT(*) FROM work_orders WHERE id LIKE 'done-%'").fetchone()[0]


def read(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    body = response.json()
    # Ages are measured from the current time, so they can tick over between two requests.
    for item in body.get("items", []) + body.get("needs_decision", {}).get("items", []):
        item.pop("age_hours")
    body.pop("generated_at", None)
    return body


def order_reads(client, path) -> tuple[int, int]:
    """Count the orders a request turns into objects, and its queries that list orders."""
    seen = Counter()

    def loaded(_order, _context):
        seen["orders"] += 1

    def executed(_connection, _cursor, statement, *_):
        seen["queries"] += bool(re.search(r"SELECT work_orders\.id, work_orders\.wo_number.*FROM work_orders", statement, re.S))

    event.listen(WorkOrder, "load", loaded)
    event.listen(engine.sync_engine, "after_cursor_execute", executed)
    try:
        read(client, path)
    finally:
        event.remove(WorkOrder, "load", loaded)
        event.remove(engine.sync_engine, "after_cursor_execute", executed)
    return seen["orders"], seen["queries"]


def test_finished_orders_do_not_change_any_answer(factory):
    before = {path: read(factory, path) for path in PATHS}
    assert before["/api/flow-board"]["orders_on_hold"] == len(before["/api/catalog"]["held_work_orders"]) > 0
    assert before["/api/exceptions"]["counts_by_kind"]["transfer_awaiting_receipt"] == 1
    assert before["/api/flow-board"]["needs_decision"]["total"] == before["/api/exceptions"]["total"]
    add_finished_orders(factory)
    assert {path: read(factory, path) for path in PATHS} == before


@pytest.mark.parametrize("path", PATHS)
def test_finished_orders_are_not_loaded(factory, path):
    expected = order_reads(factory, path)
    assert expected == (factory.get("/api/flow-board").json()["total_wip_orders"], 1)
    assert add_finished_orders(factory) == COPIES * expected[0]
    assert order_reads(factory, path) == expected


def test_a_factory_with_only_finished_orders_is_not_empty(factory):
    metadata = factory.get("/api/factory/metadata").json()
    assert metadata["has_orders"] is True
    with sqlite3.connect(factory.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET status = 'COMPLETED'")
    assert factory.get("/api/factory/metadata").json() == metadata
    board, catalog, inbox = (read(factory, path) for path in PATHS)
    assert board["total_wip_orders"] == board["orders_on_hold"] == board["due_within_72h"] == 0
    assert board["avg_wip_age_hours"] == 0 and board["due_next"] == []
    assert catalog["work_orders"] == catalog["held_work_orders"] == [] and catalog["parts"]
    assert inbox["dataset_type"] == metadata["dataset_type"] != "empty"
    assert inbox["counts_by_kind"] == {"resource_down": 1}
