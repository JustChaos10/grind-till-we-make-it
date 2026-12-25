"""A large ERP import shares the one process with every other request, and is still saved all at once."""
import asyncio
import sqlite3

import pytest

import main

HEADER = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,wip_age_hours\n"


def erp_file(count):
    return HEADER + "".join(
        f"TURN-{number},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding,0\n" for number in range(count)
    )


@pytest.fixture
def turns(client, monkeypatch):
    """What another connection sees of the import each time the import lets others run."""
    seen, pause = [], asyncio.sleep

    async def sleep(delay, *args):
        if delay == 0 and turns.importing:
            with sqlite3.connect(client.app.state.database_path) as other:
                seen.append(other.execute("SELECT count(*) FROM work_orders WHERE wo_number LIKE 'TURN-%'").fetchone()[0])
            if len(seen) == turns.fail_at:
                raise RuntimeError("the import broke off")
        return await pause(delay, *args)

    class turns:
        importing, fail_at = False, None

        @staticmethod
        def send(path, count):
            turns.importing = True
            try:
                return client.post(path, content=erp_file(count), headers={"X-Source-Timestamp": "2026-02-01T00:00:00Z"})
            finally:
                turns.importing = False

    def forget_imports():
        with sqlite3.connect(client.app.state.database_path) as database:
            database.execute("DELETE FROM work_orders WHERE wo_number LIKE 'TURN-%'")
            database.execute("DELETE FROM import_batches")

    turns.seen = seen
    assert client.post("/api/seed").status_code == 200
    forget_imports()
    monkeypatch.setattr(main, "IMPORT_TURN_ROWS", 4)
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    yield turns
    forget_imports()


def saved(client):
    with sqlite3.connect(client.app.state.database_path) as database:
        return database.execute("SELECT count(*) FROM work_orders WHERE wo_number LIKE 'TURN-%'").fetchone()[0]


def test_a_large_import_gives_others_a_turn_and_shows_no_half_import(client, turns):
    response = turns.send("/api/import/erp-csv", 12)
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 12
    assert turns.seen == [0, 0, 0]  # rows 4, 8 and 12 of the file; nobody sees part of it
    assert saved(client) == 12


def test_an_import_that_breaks_off_after_a_turn_saves_nothing(client, turns):
    turns.fail_at = 2
    with pytest.raises(RuntimeError, match="broke off"):
        turns.send("/api/import/erp-csv", 12)
    assert saved(client) == 0
