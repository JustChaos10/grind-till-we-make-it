import sqlite3

import pytest


@pytest.fixture(autouse=True)
def clear_import_history(client):
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute("DELETE FROM import_batches")
    yield
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute("DELETE FROM import_batches")


def test_erp_repeat_updates_and_rejects_duplicates(client):
    assert client.post("/api/seed").status_code == 200
    header = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
    row = "TEST-ORDER,IF-AER-001,Hoskote,Aerospace,MIM-17-4PH,10,80,Molding\n"
    first = client.post("/api/import/erp-csv", content=header + row, headers={"X-Source-Timestamp": "2026-01-02T00:00:00Z"})
    assert first.status_code == 200
    assert first.json()["created"] == 1
    metadata = client.get("/api/factory/metadata").json()
    assert metadata["dataset_type"] == "mixed" and metadata["has_orders"] and metadata["dataset_id"]
    assert metadata["seed_safe"] is False
    assert client.post("/api/seed?only_safe=true").status_code == 409
    assert client.get("/api/flow-board").json()["total_wip_orders"] > 0
    repeat = client.post("/api/import/erp-csv", content=header + row + row, headers={"X-Source-Timestamp": "2026-01-03T00:00:00Z"})
    assert repeat.json()["unchanged"] == 1
    assert repeat.json()["rejected"] == 1
    changed = client.post("/api/import/erp-csv", content=header + row.replace(",10,80,", ",12,80,"), headers={"X-Source-Timestamp": "2026-01-04T00:00:00Z"})
    assert changed.json()["updated"] == 1
    stale = client.post("/api/import/erp-csv", content=header + row, headers={"X-Source-Timestamp": "2026-01-01T00:00:00Z"})
    assert stale.status_code == 409


def test_erp_queue_entry_timestamp_follows_the_current_stage(client):
    assert client.post("/api/seed").status_code == 200
    headers = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage"
    order_id = "000-QUEUE-ENTRY"
    row = f"{order_id},IF-AER-001,Hoskote,Aerospace,MIM-17-4PH,10,80,"

    def import_orders(day, content):
        response = client.post("/api/import/erp-csv", content=content, headers={
            "X-Source-Timestamp": f"2026-01-{day:02d}T00:00:00Z",
        })
        assert response.status_code == 200, response.text
        return response.json()

    def order():
        response = client.get("/api/work-orders?limit=50")
        assert response.status_code == 200
        return next(order for order in response.json()["items"] if order["wo_number"] == order_id)

    timestamp_headers = headers + ",queue_entered_at\n"
    imported = import_orders(2, timestamp_headers + row + "Molding,2026-01-01T06:00:45+05:30\n"
        + row.replace(order_id, "BAD-NAIVE") + "Molding,2026-01-01T00:00:00\n"
        + row.replace(order_id, "BAD-FUTURE") + "Molding,2026-01-02T00:00:01Z\n")
    assert (imported["created"], imported["rejected"]) == (1, 2)
    assert "with timezone" in imported["rejected_rows"][0]["errors"][0]
    assert "at or before" in imported["rejected_rows"][1]["errors"][0]
    assert order()["queue_entered_at"] == "2026-01-01T00:30:45+00:00"
    assert import_orders(3, timestamp_headers + row + "Molding,2026-01-01T00:30:45Z\n")["unchanged"] == 1
    assert import_orders(4, headers + "\n" + row + "Molding\n")["unchanged"] == 1
    assert order()["queue_entered_at"] == "2026-01-01T00:30:45+00:00"
    assert import_orders(5, headers + "\n" + row + "Debinding\n")["updated"] == 1
    assert order()["queue_entered_at"] is None
    assert import_orders(6, timestamp_headers + row + "Debinding,2026-01-05T00:30:45Z\n")["updated"] == 1
    assert import_orders(7, timestamp_headers + row + "Debinding,\n")["updated"] == 1
    assert order()["queue_entered_at"] is None


def test_calendar_reconciliation_and_history(client):
    assert client.post("/api/seed").status_code == 200
    rows = [{"resource_id": "M-1", "blackout_windows": [[4, 8]]},
            {"resource_id": "M-1", "blackout_windows": []},
            {"resource_id": "missing", "blackout_windows": [[1, 2]]}]
    response = client.post("/api/import/calendar", json={"rows": rows})
    assert response.status_code == 200
    assert response.json()["updated"] == 1
    assert response.json()["rejected"] == 2
    repeat = client.post("/api/import/calendar", json={"rows": rows[:1]})
    assert repeat.json()["unchanged"] == 1
    history = client.get("/api/import/freshness").json()["batches"]
    assert any(batch["id"] == response.json()["batch_id"] and batch["rejected"] == 2 for batch in history)


def test_unstamped_cannot_follow_stamped(client):
    payload = {"rows": [{"resource_id": "M-1", "blackout_windows": []}]}
    assert client.post("/api/seed").status_code == 200
    assert client.post("/api/import/calendar", json=payload, headers={"X-Source-Timestamp": "2099-01-01T00:00:00Z"}).status_code == 200
    assert client.post("/api/import/calendar", json=payload).status_code == 409
    assert client.post("/api/import/calendar", json=payload, headers={"X-Source-Timestamp": "2099-01-01T00:00:00Z"}).status_code == 409


def test_resource_master_bootstraps_empty_database(tmp_path):
    import asyncio
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from factory_import import import_resource_rows
    from models import Base, Resource

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'empty.db').as_posix()}")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        row = {"resource_id": "plant-press", "name": "Plant press", "plant": "Plant A",
               "stage": "Molding", "capacity_units": 1, "alloy_compatibility": ["MIM-17-4PH"],
               "recipe_compatibility": [], "setup_changeover_mins": 15}
        async with sessions() as session:
            result = await import_resource_rows(session, {"rows": [row, row, {**row, "resource_id": "bad", "capacity_units": 0}]}, None)
            assert (result["created"], result["rejected"]) == (1, 2)
        async with sessions() as session:
            resource = (await session.scalars(select(Resource))).one()
            assert resource.plant == "Plant A" and resource.capacity_units == 1
            result = await import_resource_rows(session, {"rows": [{**row, "capacity_units": 2}]}, None)
            assert result["updated"] == 1
        await engine.dispose()
    asyncio.run(run())


def test_concurrent_calendar_batches_are_serialized(tmp_path):
    import asyncio
    from fastapi import HTTPException
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from factory_import import import_calendar_rows
    from models import Base, Resource

    async def run():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'race.db').as_posix()}")
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            session.add(Resource(id="r", name="R", plant="A", stage="Molding", capacity_units=1,
                                 alloy_compatibility=[], recipe_compatibility=[], setup_changeover_mins=0,
                                 blackout_windows=[], status="ACTIVE"))
            await session.commit()
        async def submit(end):
            async with sessions() as session:
                try:
                    return await import_calendar_rows(session, {"rows": [{"resource_id": "r", "blackout_windows": [[0, end]]}]}, "2099-01-01T00:00:00Z")
                except HTTPException as exc:
                    return exc.status_code
        results = await asyncio.gather(submit(2), submit(3))
        assert sum(isinstance(result, dict) for result in results) == 1
        assert 409 in results
        await engine.dispose()
    asyncio.run(run())


def test_production_requires_source_timestamp(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin")
    response = client.post("/api/import/calendar", json={"rows": []}, headers={"Authorization": "Bearer test-admin"})
    assert response.status_code == 422
    assert client.post("/api/import/resources", content=b"{}", headers={
        "Authorization": "Bearer test-admin",
        "Content-Length": str(6 * 1024 * 1024),
    }).status_code == 413


def test_synthetic_metadata_tracks_demo_reset(client):
    assert client.post("/api/seed").status_code == 200
    first = client.get("/api/factory/metadata").json()
    assert first["dataset_type"] == "synthetic" and first["seed_safe"] is True
    assert client.post("/api/seed?only_safe=true").status_code == 200
    new = client.get("/api/factory/metadata").json()
    assert new["dataset_id"] != first["dataset_id"]
    assert client.get("/api/import/freshness").json()["batches"] == []
