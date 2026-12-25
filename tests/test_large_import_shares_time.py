"""A large ERP import must let other requests run, and must save exactly what it saved before."""
import asyncio
import sqlite3

import httpx
import pytest
from sqlalchemy import event

import main
from database import engine

HEADER = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,split_oversize\n"
KNOWN = "IF-AER-001,Plant-A,Aerospace,MIM-17-4PH"
ORDER_COLUMNS = (
    "wo_number, source_order_number, quantity, due_date_hours, current_stage, status, priority, plant, part_id"
)


def order(number, quantity=10, due=80, sku=KNOWN, split=""):
    return f"{number},{sku},{quantity},{due},Molding,{split}\n"


@pytest.fixture(autouse=True)
def clean_factory(client):
    def clear():
        with sqlite3.connect(client.app.state.database_path) as connection:
            connection.execute("DELETE FROM import_batches")

    clear()
    assert client.post("/api/seed").status_code == 200
    yield
    clear()
    assert client.post("/api/seed").status_code == 200


def send(client, body, day):
    return client.post("/api/import/erp-csv", content=HEADER + body,
                       headers={"X-Source-Timestamp": f"2026-03-{day:02d}T00:00:00Z"})


def saved(client):
    with sqlite3.connect(client.app.state.database_path) as connection:
        orders = connection.execute(f"SELECT {ORDER_COLUMNS} FROM work_orders ORDER BY wo_number").fetchall()
        batches = connection.execute(
            "SELECT created, updated, unchanged, rejected FROM import_batches ORDER BY received_at").fetchall()
    return orders, batches


def test_other_requests_run_and_rows_are_saved_in_parts(client, monkeypatch):
    monkeypatch.setattr(main, "IMPORT_TURN_ROWS", 20)
    checked, at_each_turn, saved_at_once = [0], [], []
    real_check = main.release_evidence

    def count_row(*args):
        checked[0] += 1
        return real_check(*args)

    def on_execute(_connection, _cursor, statement, parameters, _context, many):
        if statement.startswith("INSERT INTO work_orders"):
            saved_at_once.append(len(parameters) if many else 1)

    async def other_requests():
        while True:
            at_each_turn.append(checked[0])
            await asyncio.sleep(0)

    async def import_beside_other_requests():
        others = asyncio.create_task(other_requests())
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as session:
            response = await session.post(
                "/api/import/erp-csv", content=HEADER + "".join(order(f"TURN-{i:03d}") for i in range(205)),
                headers={"X-Source-Timestamp": "2026-03-01T00:00:00Z"},
            )
        others.cancel()
        return response

    monkeypatch.setattr(main, "release_evidence", count_row)
    event.listen(engine.sync_engine, "before_cursor_execute", on_execute)
    try:
        response = client.portal.call(import_beside_other_requests)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", on_execute)

    assert response.status_code == 200, response.text
    assert response.json()["created"] == sum(saved_at_once) == checked[0] == 205
    at_each_turn.append(checked[0])
    assert max(after - before for before, after in zip(at_each_turn, at_each_turn[1:])) <= 20
    assert max(saved_at_once) <= 20


def test_result_does_not_depend_on_the_turns(client, monkeypatch):
    first = "".join(order(f"SAME-{i}") for i in range(6))
    second = "".join([
        order("SAME-0"), order("same-1", due=99), order("SAME-2", quantity=0), order("SAME-0"),
        order("SAME-3", quantity=11), order("NEW-1"), order("BIG-1", quantity=20_000, split="true"),
        order("NEW-2", sku="IF-AER-001,Nowhere,Aerospace,MIM-17-4PH"), order("SAME-4"), order("NEW-3"),
    ])
    results = []
    for rows in (1, 1_000_000):
        monkeypatch.setattr(main, "IMPORT_TURN_ROWS", rows)
        with sqlite3.connect(client.app.state.database_path) as connection:
            connection.execute("DELETE FROM import_batches")
        assert client.post("/api/seed").status_code == 200
        assert send(client, first, 1).status_code == 200
        response = send(client, second, 2)
        assert response.status_code == 200, response.text
        answer = {key: value for key, value in response.json().items() if key != "batch_id"}
        results.append((answer, saved(client)))
    assert results[0] == results[1]
    answer = results[0][0]
    assert answer["updated"] == 2 and answer["unchanged"] == 2 and answer["rejected"] == 3
    assert answer["created"] > 3  # the oversize order became several lots


def test_a_failure_after_some_parts_saves_nothing(client, monkeypatch):
    before = saved(client)
    monkeypatch.setattr(main, "IMPORT_TURN_ROWS", 2)

    def fail(*_args):
        raise RuntimeError("stopped before the end")

    import factory_import
    monkeypatch.setattr(factory_import, "finish_batch", fail)
    with pytest.raises(RuntimeError):
        send(client, "".join(order(f"LOST-{i}") for i in range(9)), 1)
    assert saved(client) == before


def test_preview_with_turns_saves_nothing(client, monkeypatch):
    before = saved(client)
    monkeypatch.setattr(main, "IMPORT_TURN_ROWS", 1)
    response = client.post("/api/import/erp-csv/preview", content=HEADER + order("LOOK-1") + order("LOOK-2"),
                           headers={"X-Source-Timestamp": "2026-03-01T00:00:00Z"})
    assert response.status_code == 200 and response.json()["created"] == 2
    assert saved(client) == before
