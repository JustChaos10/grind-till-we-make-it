import asyncio
import csv
import io
import json
import sqlite3

import httpx
import pytest
from sqlalchemy import event

from database import engine
import erp_feed
import main
from models import WorkOrder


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
    row = "TEST-ORDER,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding\n"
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


def test_erp_csv_preview_matches_import_and_keeps_factory_revision(client, monkeypatch):
    assert client.post("/api/seed").status_code == 200
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-planner")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin")
    planner = {"Authorization": "Bearer test-planner"}
    admin = {"Authorization": "Bearer test-admin"}
    import_url = "/api/import/erp-csv"
    preview_url = f"{import_url}/preview"
    history_url = "/api/import/freshness?source=erp"
    columns = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
    first_row = "PREVIEW-EXISTING,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding\n"
    first = client.post(import_url, headers={**admin, "X-Source-Timestamp": "2026-01-02T00:00:00Z"},
                        content=columns + first_row)
    assert first.status_code == 200, first.text
    history = client.get(history_url, headers=planner).json()
    metadata = client.get("/api/factory/metadata", headers=planner).json()

    next_columns = columns.rstrip() + ",process_route,requires_machining,finishing_cycle_mins\n"
    body = next_columns + first_row.rstrip().replace(",10,80,", ",12,80,") + ",,true,\n"
    body += "PREVIEW-NEW-1,PREVIEW-SKU,Plant-A,Aerospace,MIM-17-4PH,10,80,Finishing,Finishing,false,5\n"
    body += "PREVIEW-NEW-2,PREVIEW-SKU,Plant-A,Aerospace,MIM-17-4PH,10,80,Finishing,Finishing,false,5\n"
    body += "PREVIEW-BAD,PREVIEW-SKU,Plant-A,Aerospace,MIM-17-4PH,2147483648,80,Finishing,Finishing,false,5\n"
    headers = {**admin, "X-Source-Timestamp": "2026-01-03T00:00:00Z"}
    assert client.post(preview_url, content=body).status_code == 403
    assert client.post(preview_url, headers=planner, content=body).status_code == 403
    assert client.post(preview_url, headers=admin, content=body).status_code == 422
    for endpoint in (preview_url, import_url):
        malformed = client.post(endpoint, headers=headers, content=next_columns + '"unterminated')
        assert malformed.status_code == 400, malformed.text

    preview = client.post(preview_url, headers=headers, content=body)
    assert preview.status_code == 200, preview.text
    expected = {
        "created": 2, "updated": 1, "unchanged": 0, "rejected": 1,
        "rejected_rows": [{"row": 5, "work_order_id": "PREVIEW-BAD", "errors": ["quantity must be at most 2147483647"]}],
    }
    assert preview.json() == {"preview": True, "accepted": 3, **expected}
    assert client.get(history_url, headers=planner).json() == history
    assert client.get("/api/factory/metadata", headers=planner).json() == metadata
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute("SELECT quantity FROM work_orders WHERE wo_number = 'PREVIEW-EXISTING'").fetchone() == (10,)
        assert connection.execute("SELECT id FROM parts WHERE sku_code = 'PREVIEW-SKU'").fetchone() is None

    committed = client.post(import_url, headers=headers, content=body)
    assert committed.status_code == 200, committed.text
    new_batch = committed.json()["batch_id"]
    assert committed.json() == {"imported": 3, "batch_id": new_batch, **expected}
    assert client.get(history_url, headers=planner).json()["batches"][0]["id"] == new_batch
    assert client.post(preview_url, headers=headers, content=body).status_code == 409


def test_erp_feed_import_uses_admin_access_and_shared_watermark(client, monkeypatch):
    assert client.post("/api/seed").status_code == 200
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-planner")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin")
    url = "/api/import/erp-feed"
    admin = {"Authorization": "Bearer test-admin"}
    preview_url = f"{url}/preview"
    assert client.post(preview_url, headers=admin).status_code == 404
    monkeypatch.setenv("INDOFLOW_ERP_FEED_URL", "https://erp.example.test/export")
    monkeypatch.setenv("INDOFLOW_ERP_FEED_TOKEN", "feed-credential")
    body = (
        "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
        "DIRECT-EXPORT,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding\n"
    )
    timestamp = "2026-01-02T00:00:00Z"
    headers = {"Content-Type": "text/csv; charset=utf-8", "X-Source-Timestamp": timestamp}
    calls = []
    outcome = 200

    def feed(request):
        calls.append(request.url)
        assert request.method == "GET" and str(request.url) == "https://erp.example.test/export"
        assert request.headers["Authorization"] == "Bearer feed-credential"
        assert request.headers["Accept-Encoding"] == "identity"
        return httpx.Response(outcome, headers=headers, stream=httpx.ByteStream(body.encode()))

    async_client = httpx.AsyncClient

    def mock_client(**options):
        assert not options["trust_env"] and not options["follow_redirects"]
        return async_client(transport=httpx.MockTransport(feed), **options)

    monkeypatch.setattr(erp_feed.httpx, "AsyncClient", mock_client)
    assert client.post(preview_url, headers={"Authorization": "Bearer test-planner"}).status_code == 403
    assert not calls
    headers["Location"] = "https://other.example.test/"
    outcome = 302
    assert client.post(url, headers=admin).status_code == 502
    assert len(calls) == 1
    outcome = 200
    headers.pop("X-Source-Timestamp")
    assert client.post(url, headers=admin).status_code == 502
    headers["X-Source-Timestamp"] = timestamp
    monkeypatch.setattr(erp_feed, "MAX_ERP_CSV_BYTES", 10)
    assert client.post(url, headers=admin).status_code == 502
    monkeypatch.setattr(erp_feed, "MAX_ERP_CSV_BYTES", 5 * 1024 * 1024)
    preview = client.post(preview_url, headers=admin)
    assert preview.status_code == 200, preview.text
    assert preview.json()["created"] == 1
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute("SELECT id FROM work_orders WHERE wo_number = 'DIRECT-EXPORT'").fetchone() is None
    applied = client.post(url, headers=admin)
    assert applied.status_code == 200, applied.text
    assert applied.json()["created"] == 1
    assert client.post(url, headers=admin).status_code == 409
    assert client.post("/api/import/erp-csv", headers={**admin, "X-Source-Timestamp": timestamp}, content=body).status_code == 409


@pytest.mark.parametrize("url", ["http://erp.test/export", "https://user:pass@erp.test/", "https://erp.test/?key=secret"])
def test_erp_feed_rejects_insecure_configuration(monkeypatch, url):
    monkeypatch.setenv("INDOFLOW_ERP_FEED_URL", url)
    monkeypatch.setenv("INDOFLOW_ERP_FEED_TOKEN", "feed-credential")
    with pytest.raises(RuntimeError, match="requires an HTTPS URL and a bearer credential"):
        erp_feed.configured_erp_feed()


def test_scheduled_erp_sync_imports_at_startup_and_skips_an_unchanged_export(client, monkeypatch):
    assert client.post("/api/seed").status_code == 200
    monkeypatch.setenv("INDOFLOW_ERP_FEED_URL", "https://erp.example.test/export")
    monkeypatch.setenv("INDOFLOW_ERP_FEED_TOKEN", "feed-credential")
    monkeypatch.setenv("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES", "10")
    body = (
        b"wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
        b"SCHEDULED-EXPORT,IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding\n"
    )
    timestamp = "2026-01-02T00:00:00Z"
    results = []
    sync_once = main.sync_erp_once

    async def fetch():
        return body, timestamp

    async def capture_result():
        result = await sync_once()
        results.append(result)
        finished.set()
        return result

    async def run_twice():
        nonlocal finished
        for _ in range(2):
            finished = asyncio.Event()
            async with main.lifespan(main.app):
                await asyncio.wait_for(finished.wait(), timeout=5)

    finished = None
    monkeypatch.setattr(main, "fetch_erp_csv", fetch)
    monkeypatch.setattr(main, "sync_erp_once", capture_result)
    asyncio.run(run_twice())

    assert results[0]["created"] == 1
    assert results[1] is None
    batches = client.get("/api/import/freshness?source=erp").json()["batches"]
    assert len(batches) == 1
    assert batches[0]["actor_id"] == "system:erp-sync"


def test_scheduled_erp_sync_requires_a_configured_feed(monkeypatch):
    monkeypatch.setenv("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES", "1441")
    with pytest.raises(RuntimeError, match="between 1 and 1440"):
        erp_feed.configured_erp_sync_interval(True)
    monkeypatch.setenv("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES", "10")
    with pytest.raises(RuntimeError, match="requires a configured ERP feed"):
        erp_feed.configured_erp_sync_interval(False)


def test_erp_queue_entry_timestamp_follows_the_current_stage(client):
    assert client.post("/api/seed").status_code == 200
    headers = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage"
    order_id = "000-QUEUE-ENTRY"
    row = f"{order_id},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,"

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


def test_site_quality_release_requires_fresh_evidence_and_records_accepted_events(client, monkeypatch):
    monkeypatch.setenv("INDOFLOW_QUALITY_RELEASE_CODES", "qa-approved,QA-REWORK")
    assert client.post("/api/seed").status_code == 200
    number = "000-QUALITY-ERP"
    columns = ("wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,"
               "status,quality_release_code,quality_released_at")
    order_row = f"{number},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding"

    def submit(status, day=None, code="", evidence="", *, preview=False):
        path = "/api/import/erp-csv/preview" if preview else "/api/import/erp-csv"
        headers = {"X-Source-Timestamp": f"2026-01-{day:02d}T00:00:00Z"} if day else {}
        response = client.post(path, content=f"{columns}\n{order_row},{status},{code},{evidence}\n", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    def work_order():
        return next(item for item in client.get(f"/api/work-orders?query={number}").json()["items"]
                    if item["wo_number"] == number)

    def is_active():
        return any(item["wo_number"] == number for item in client.get("/api/catalog").json()["work_orders"])

    assert submit("QUALITY_HOLD", 2)["created"] == 1
    assert not is_active()
    for day, code, evidence, expected in (
        (4, "", "", "approved quality_release_code"),
        (4, "unapproved", "2026-01-03T00:00:00Z", "approved quality_release_code"),
        (4, "qa-approved", "2026-01-05T00:00:00Z", "at or before X-Source-Timestamp"),
        (4, "qa-approved", "2026-01-02T00:00:00Z", "after the recorded quality hold"),
        (4, "qa-approved", "2026-01-03T00:00:00", "timestamp with timezone"),
        (4, "qa-approved", "", "requires quality_released_at and X-Source-Timestamp"),
    ):
        rejected = submit("QUEUED", day, code, evidence)
        assert rejected["updated"] == 0
        assert expected in rejected["rejected_rows"][0]["errors"][0]

    evidence = "2026-01-02T18:00:00-06:00"
    assert submit("QUEUED", 4, "qa-approved", evidence, preview=True)["accepted"] == 1
    assert work_order()["latest_quality_release"] is None
    assert not is_active()
    accepted = submit("QUEUED", 4, "qa-approved", evidence)
    assert accepted["updated"] == 1
    assert is_active()
    assert work_order()["latest_quality_release"] == {
        "code": "QA-APPROVED", "released_at": "2026-01-03T00:00:00+00:00", "resulting_status": "QUEUED",
        "import_batch_id": accepted["batch_id"],
    }
    assert submit("QUEUED", 5, "qa-approved", evidence)["unchanged"] == 1
    assert work_order()["latest_quality_release"]["import_batch_id"] == accepted["batch_id"]

    assert submit("QUALITY_HOLD", 6)["updated"] == 1
    assert submit("CANCELLED", 7)["updated"] == 1
    assert not is_active()
    assert submit("QUEUED", 8, "qa-approved", evidence)["rejected"] == 1
    assert work_order()["status"] == "CANCELLED"
    second = submit("QUEUED", 8, "qa-rework", "2026-01-07T20:00:00Z")
    assert second["updated"] == 1
    assert work_order()["latest_quality_release"]["import_batch_id"] == second["batch_id"]


def test_erp_cancellation_removes_order_from_scheduling_without_deleting_it(client):
    assert client.post("/api/seed").status_code == 200
    columns = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage"
    cancel_number = "000-CANCEL-ERP"
    keep_number = "001-KEEP-ERP"
    row = f"{cancel_number},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,10,80,Molding"

    def import_orders(day, content):
        return client.post("/api/import/erp-csv", content=content, headers={
            "X-Source-Timestamp": f"2026-01-{day:02d}T00:00:00Z",
        })

    def catalog():
        return {order["wo_number"]: order["id"] for order in client.get("/api/catalog").json()["work_orders"]}

    def molding_depth(board):
        return next(queue["queue_depth"] for queue in board["queues"] if queue["stage"] == "Molding")

    initial = import_orders(2, f"{columns}\n{row}\n{row.replace(cancel_number, keep_number)}\n")
    assert initial.status_code == 200, initial.text
    assert initial.json()["created"] == 2
    before = client.get("/api/flow-board").json()
    cancelled_id, kept_id = (catalog()[number] for number in (cancel_number, keep_number))

    cancelled = import_orders(4, f"{columns},status\n{row},CANCELED\n")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["updated"] == 1
    assert import_orders(3, f"{columns},status\n{row},QUEUED\n").status_code == 409
    assert import_orders(5, f"{columns}\n{row}\n").json()["unchanged"] == 1

    visible_orders = {order["wo_number"]: order for order in client.get("/api/work-orders?limit=50").json()["items"]}
    assert visible_orders[cancel_number]["status"] == "CANCELLED"
    assert visible_orders[keep_number]["status"] == "QUEUED"
    assert cancel_number not in catalog()
    assert catalog()[keep_number] == kept_id
    after = client.get("/api/flow-board").json()
    assert after["total_wip_orders"] == before["total_wip_orders"] - 1
    assert molding_depth(after) == molding_depth(before) - 1

    for modification in (
        {"rush_order_ids": [cancelled_id]},
        {"order_overrides": [{"work_order_id": cancelled_id, "quantity": 12}]},
    ):
        assert client.post("/api/schedule/simulate", json=modification).status_code == 422

    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200, optimized.text
    for operations in optimized.json()["gantt"].values():
        order_ids = {operation["work_order_id"] for operation in operations}
        assert kept_id in order_ids
        assert cancelled_id not in order_ids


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


def test_import_audit_limits_diagnostics_to_administrators(client, monkeypatch):
    assert client.post("/api/seed").status_code == 200
    marker = client.get("/api/factory/metadata").json()["dataset_id"]
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-planner")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin")
    planner = {"Authorization": "Bearer test-planner"}
    admin = {"Authorization": "Bearer test-admin", "X-Source-Timestamp": "2026-01-02T00:00:00Z"}
    first = client.post("/api/import/calendar", headers=admin, json={"rows": [
        {"resource_id": "M-1", "blackout_windows": []},
        {"resource_id": "invalid-resource-a", "blackout_windows": []},
        {"resource_id": "invalid-resource-b", "blackout_windows": []},
    ]})
    assert first.status_code == 200, first.text
    first_batch = first.json()
    second = client.post("/api/import/resources", headers=admin, json={"rows": []})
    assert second.status_code == 200, second.text
    second_id = second.json()["batch_id"]
    url = "/api/import/freshness"
    assert client.get(url).status_code == 401
    recent = client.get(url, headers=planner, params={"limit": 1}).json()
    assert recent["offset"] == 0 and recent["limit"] == 1
    assert [batch["id"] for batch in recent["batches"]] == [second_id]
    older = client.get(url, headers=planner, params={"offset": 1}).json()["batches"]
    assert [batch["id"] for batch in older] == [first_batch["batch_id"]]
    filtered = client.get(url, headers=planner, params={"source": "calendar"})
    assert filtered.json()["batches"] == older
    assert older[0]["rejected"] == 2 and "rejected_rows" not in older[0]
    assert "invalid-resource" not in filtered.text
    assert client.get(url, headers=planner, params={"source": "demo_seed"}).status_code == 422

    rejections = f"/api/import/batches/{first_batch['batch_id']}/rejections"
    assert client.get(rejections, headers=planner).status_code == 403
    assert client.get(rejections, headers=admin, params={"limit": 101}).status_code == 422
    assert client.get(rejections, headers=admin, params={"offset": -1}).status_code == 422
    response = client.get(rejections, headers=admin, params={"offset": 1, "limit": 1})
    assert response.json() == {"batch_id": first_batch["batch_id"], "items": first_batch["rejected_rows"][1:],
                               "total": 2, "offset": 1, "limit": 1}
    assert client.get(f"/api/import/batches/{second_id}/rejections", headers=admin).json()["items"] == []
    for missing in (marker, "unknown-batch"):
        assert client.get(f"/api/import/batches/{missing}/rejections", headers=admin).status_code == 404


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
        row = {"resource_id": "plant-press", "name": "Plant press", "plant": "Plant-A",
               "stage": "Molding", "capacity_units": 1, "alloy_compatibility": ["MIM-17-4PH"],
               "recipe_compatibility": [], "setup_changeover_mins": 15}
        async with sessions() as session:
            result = await import_resource_rows(session, {"rows": [row, row, {**row, "resource_id": "bad", "capacity_units": 0}]}, None)
            assert (result["created"], result["rejected"]) == (1, 2)
        async with sessions() as session:
            resource = (await session.scalars(select(Resource))).one()
            assert resource.plant == "Plant-A" and resource.capacity_units == 1
            result = await import_resource_rows(session, {"rows": [{**row, "capacity_units": 2}]}, None)
            assert result["updated"] == 1
        await engine.dispose()
    asyncio.run(run())


def test_custom_factory_alloy_and_recipe_are_qualified_by_imported_resources(client):
    assert client.post("/api/seed").status_code == 200
    furnace = {
        "resource_id": "custom-furnace", "name": "Custom furnace", "plant": "Custom plant",
        "stage": "Sintering", "capacity_units": 60,
        "alloy_compatibility": ["CoCrMo"], "recipe_compatibility": ["vacuum.cobalt-1"],
    }
    results = client.post("/api/import/resources", json={"rows": [
        furnace, {**furnace, "resource_id": "invalid", "name": "Invalid furnace",
                  "alloy_compatibility": ["CoCrMo", "COCRMO"]},
    ]}).json()
    assert (results["created"], results["rejected"]) == (1, 1)
    columns = (
        "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,"
        "process_route,sintering_recipe_id,sintering_cycle_mins\n"
    )
    body = columns + "CUSTOM-01,CUSTOM-SKU,Custom plant,Medical,CoCrMo,12,100,Sintering,Sintering,vacuum.cobalt-1,135\n"
    body += "CUSTOM-02,CUSTOM-SKU2,Custom plant,Medical,CoCrMo,12,100,Sintering,Sintering,unknown,135\n"
    result = client.post("/api/import/erp-csv", content=body)
    assert result.status_code == 200, result.text
    assert (result.json()["created"], result.json()["rejected"]) == (1, 1)
    assert "must be qualified" in result.json()["rejected_rows"][0]["errors"][0]
    with sqlite3.connect(client.app.state.database_path) as connection:
        codes = connection.execute(
            "SELECT alloy_family, sintering_recipe_id FROM parts WHERE sku_code = 'CUSTOM-SKU'"
        ).fetchone()
    assert codes == ("COCRMO", "VACUUM.COBALT-1")


def test_optional_inspection_is_imported_and_scheduled_after_finishing(client):
    assert client.post("/api/seed").status_code == 200
    before = client.get("/api/flow-board").json()
    assert all(queue["stage"] != "Quality Inspection" for queue in before["queues"])

    station = {
        "resource_id": "inspection-1", "name": "Quality station", "plant": "Plant-A",
        "stage": "Quality Inspection", "capacity_units": 100, "setup_changeover_mins": 30,
        "alloy_compatibility": ["MIM-17-4PH"], "recipe_compatibility": [],
    }
    resource = client.post("/api/import/resources", json={"rows": [station]})
    assert resource.json()["created"] == 1, resource.text
    header = (
        "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,"
        "process_route,finishing_cycle_mins,quality_inspection_cycle_mins\n"
    )
    row = (
        "QA-01,QA-SKU,Plant-A,Aerospace,MIM-17-4PH,10,200,Finishing,"
        "Finishing>Quality Inspection,2,"
    )
    preview = client.post("/api/import/erp-csv/preview", content=header + row + "\n")
    assert preview.json()["rejected"] == 1, preview.text
    imported = client.post("/api/import/erp-csv", content=header + row + "3\n")
    assert imported.json()["created"] == 1, imported.text

    queues = client.get("/api/flow-board").json()["queues"]
    inspection = next(queue for queue in queues if queue["stage"] == "Quality Inspection")
    assert inspection["queue_depth"] == 0
    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 0.1})
    assert optimized.status_code == 200, optimized.text
    for operations in optimized.json()["gantt"].values():
        finishing = next(op for op in operations if op["wo_number"] == "QA-01" and op["stage"] == "Finishing")
        inspections = [op for op in operations if op["stage"] == "Quality Inspection"]
        assert len(inspections) == 1
        inspection = inspections[0]
        assert inspection["wo_number"] == "QA-01"
        assert inspection["resource_id"] == "inspection-1"
        assert inspection["start_hour"] >= finishing["end_hour"]
        assert inspection["end_hour"] - inspection["start_hour"] == 0.5


def test_site_stages_follow_part_route_in_both_schedules(client):
    def station(resource_id, stage, alloy="MIM-17-4PH"):
        return {
            "resource_id": resource_id, "name": resource_id, "plant": "Route plant",
            "stage": stage, "capacity_units": 100, "setup_changeover_mins": 0,
            "alloy_compatibility": [alloy], "recipe_compatibility": [],
        }

    resources = client.post("/api/import/resources", json={"rows": [
        station("mark-1", "site: z-mark"),
        station("finish-1", "Finishing"),
        station("pack-1", "Site: A-PACK"),
        station("unqualified-1", "Site: WRONG", "CoCrMo"),
    ]})
    assert resources.json()["created"] == 4, resources.text

    def csv_body(route, times):
        body = io.StringIO()
        writer = csv.writer(body)
        writer.writerow([
            "wo_number", "sku_code", "plant", "segment", "alloy_family", "quantity",
            "due_date_hours", "current_stage", "process_route", "finishing_cycle_mins",
            "site_cycle_times_mins",
        ])
        writer.writerow(["SITE-1", "SITE-SKU", "Route plant", "Aerospace", "MIM-17-4PH", 10,
                         100, "site: z-mark", route, 2, times])
        return body.getvalue()

    route = "Site: Z-MARK>Finishing>site: a-pack"
    preview_url = "/api/import/erp-csv/preview"
    for invalid in ('{"Site: Z-MARK":4}', '{"Site: Z-MARK":4,"site: z-mark":5,"Site: A-PACK":1}',
                    '{"Site: Z-MARK":true,"Site: A-PACK":1}',
                    '{"Site: Z-MARK":4,"Site: A-PACK":1,"Site: EXTRA":3}'):
        preview = client.post(preview_url, content=csv_body(route, invalid))
        assert preview.json()["rejected"] == 1, preview.text
    unqualified = client.post(preview_url, content=csv_body(
        "Site: Z-MARK>Finishing>Site: WRONG", '{"Site: Z-MARK":4,"Site: WRONG":1}',
    ))
    assert unqualified.json()["rejected"] == 1, unqualified.text

    imported = client.post("/api/import/erp-csv", content=csv_body(
        route, '{"site: z-mark":4,"Site: A-PACK":1}',
    ))
    assert imported.json()["created"] == 1, imported.text
    queues = {queue["stage"]: queue["queue_depth"] for queue in client.get("/api/flow-board").json()["queues"]}
    assert queues["Site: Z-MARK"] == 1
    assert queues["Site: A-PACK"] == 0
    visit = {
        "visit_id": "site-visit-1", "wo_number": "SITE-1", "stage": "site: z-mark",
        "entered_at": "2026-01-04T09:00:00Z", "exited_at": "2026-01-04T09:15:00Z",
    }
    history_url = "/api/import/stage-queue-visits"
    assert client.post(history_url, json={"source": "MES", "rows": [
        {**visit, "stage": "Site: WRONG"},
    ]}).status_code == 422
    history = client.post(history_url, json={"source": "MES", "rows": [visit]})
    assert history.json()["created"] == 1, history.text

    optimized = client.post("/api/schedule/optimize", json={"time_limit_seconds": 1})
    assert optimized.status_code == 200, optimized.text
    for operations in optimized.json()["gantt"].values():
        by_start = sorted((op for op in operations if op["wo_number"] == "SITE-1"),
                          key=lambda op: op["start_hour"])
        assert [op["stage"] for op in by_start] == ["Site: Z-MARK", "Finishing", "Site: A-PACK"]
        assert [op["resource_id"] for op in by_start] == ["mark-1", "finish-1", "pack-1"]
        assert [op["end_hour"] - op["start_hour"] for op in by_start] == [0.75, 0.5, 0.25]
        assert all(left["end_hour"] <= right["start_hour"] for left, right in zip(by_start, by_start[1:]))


def test_erp_previews_persists_and_advances_cross_plant_routes(client):
    assert client.post("/api/seed").status_code == 200
    transfer_plan = {
        "Sintering": {"plant": "Plant-B", "hours": 1.1},
        "Finishing": {"plant": "Plant-A", "hours": 0.5},
    }

    def upload(day, stage, plant, plan, *, preview=False):
        content = io.StringIO()
        writer = csv.writer(content)
        writer.writerow([
            "wo_number", "sku_code", "plant", "segment", "alloy_family", "quantity", "due_date_hours",
            "current_stage", "process_route", "molding_cycle_mins", "sintering_cycle_mins",
            "finishing_cycle_mins", "stage_transfers",
        ])
        writer.writerow([
            "TRANSFER-01", "TRANSFER-SKU", plant, "Aerospace", "MIM-4605", 12, 100, stage,
            "Molding>Sintering>Finishing", 3, 120, 2, json.dumps(plan) if plan is not None else "",
        ])
        suffix = "/preview" if preview else ""
        response = client.post(f"/api/import/erp-csv{suffix}", content=content.getvalue(),
                               headers={"X-Source-Timestamp": f"2026-01-{day:02}T00:00:00Z"})
        assert response.status_code == 200, response.text
        return response.json()

    def work_order():
        orders = client.get("/api/work-orders", params={"q": "TRANSFER-01"}).json()["items"]
        return next((order for order in orders if order["wo_number"] == "TRANSFER-01"), None)

    preview = upload(2, "Molding", "Plant-A", transfer_plan, preview=True)
    assert preview["created"] == 1, preview
    assert work_order() is None
    invalid = {**transfer_plan, "Sintering": {"plant": "Unknown", "hours": 1}}
    assert upload(2, "Molding", "Plant-A", invalid, preview=True)["rejected"] == 1
    assert upload(2, "Molding", "Plant-A", transfer_plan)["created"] == 1
    assert work_order()["stage_transfers"] == transfer_plan
    wrong_plant = upload(3, "Sintering", "Plant-A", None, preview=True)
    assert wrong_plant["rejected"] == 1
    assert "must be reported at Plant-B" in wrong_plant["rejected_rows"][0]["errors"][0]
    assert upload(3, "Sintering", "Plant-B", None)["updated"] == 1
    assert work_order()["plant"] == "Plant-B"
    assert work_order()["stage_transfers"] == {"Finishing": transfer_plan["Finishing"]}
    assert upload(4, "Sintering", "Plant-B", {})["updated"] == 1
    assert work_order()["stage_transfers"] is None


def test_erp_splits_new_order_by_smallest_batch_capacity_without_resetting_lots(client):
    assert client.post("/api/seed").status_code == 200
    debinder = {
        "resource_id": "split-debinder", "name": "Debinder", "plant": "Split plant",
        "stage": "Debinding", "capacity_units": 40, "alloy_compatibility": ["MIM-316L"],
        "recipe_compatibility": [],
    }
    furnace = {
        **debinder, "resource_id": "split-furnace", "name": "Furnace", "stage": "Sintering",
        "capacity_units": 60, "recipe_compatibility": ["SPLIT-RECIPE"],
    }
    result = client.post("/api/import/resources", json={"rows": [debinder, furnace]})
    assert result.json()["created"] == 2, result.text
    header = (
        "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,"
        "requires_machining,process_route,sintering_recipe_id,debinding_cycle_mins,sintering_cycle_mins,"
        "split_oversize,status\n"
    )
    row = "SOURCE-SPLIT,SPLIT-SKU,Split plant,Medical,MIM-316L,105,100,Debinding,false,"
    row += "Debinding>Sintering,SPLIT-RECIPE,90,135,true,QUEUED\n"

    def send(body, day, preview=False):
        path = "/api/import/erp-csv" + ("/preview" if preview else "")
        response = client.post(path, content=header + body, headers={"X-Source-Timestamp": f"2026-03-{day:02d}T00:00:00Z"})
        assert response.status_code == 200, response.text
        return response.json()

    assert send(row, 1, preview=True)["created"] == 3
    assert client.get("/api/work-orders", params={"query": "SOURCE-SPLIT"}).json()["total"] == 0
    assert send(row, 1)["created"] == 3
    lots = client.get("/api/work-orders", params={"query": "SOURCE-SPLIT"}).json()["items"]
    assert [lot["quantity"] for lot in lots] == [40, 40, 25]
    assert all(lot["source_order_number"] == "SOURCE-SPLIT" for lot in lots)
    first_number = lots[0]["wo_number"]
    lot_update = row.replace("SOURCE-SPLIT", first_number).replace(",105,", ",40,")
    lot_update = lot_update.replace(",true,QUEUED", ",false,IN_PROGRESS")
    assert send(lot_update, 2)["updated"] == 1
    assert send(row, 3)["unchanged"] == 3
    assert client.get("/api/work-orders", params={"query": first_number}).json()["items"][0]["status"] == "IN_PROGRESS"
    result = send(row.replace(",105,", ",106,"), 4)
    assert "source quantity" in result["rejected_rows"][0]["errors"][0]
    result = send(row.replace("SOURCE-SPLIT", "TOO-LARGE").replace(",105,", ",4001,"), 5)
    assert "exceed 100 lots" in result["rejected_rows"][0]["errors"][0]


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


def test_a_bad_file_logs_a_few_rejected_rows_and_the_total(client, caplog):
    header = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
    rows = "".join(f"BAD-{number},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,0,80,Molding\n" for number in range(12))
    assert client.post("/api/seed").status_code == 200
    with caplog.at_level("WARNING", logger="indoflow.import"):
        result = client.post("/api/import/erp-csv", content=header + rows).json()
    assert result["rejected"] == 12
    lines = [record.message for record in caplog.records if record.name == "indoflow.import"]
    assert [line.split(" rejected")[0] for line in lines[:5]] == [f"ERP CSV row {number}" for number in range(2, 7)]
    assert lines[5:] == [f"ERP CSV import {result['batch_id']} rejected 12 rows in total; see its import history"]
    history = client.get(f"/api/import/batches/{result['batch_id']}/rejections").json()
    assert "quantity must be greater than zero" in str(history) and "BAD-11" in str(history)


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


def test_erp_import_loads_only_the_orders_the_file_can_touch_and_updates_them_together(client):
    assert client.post("/api/seed").status_code == 200
    header = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,wip_age_hours\n"

    def send(rows, day):
        body = header + "".join(f"{number},IF-AER-001,Plant-A,Aerospace,MIM-17-4PH,{rest}\n" for number, rest in rows)
        response = client.post("/api/import/erp-csv", content=body,
                               headers={"X-Source-Timestamp": f"2026-02-{day:02d}T00:00:00Z"})
        assert response.status_code == 200, response.text
        return response.json()

    numbers = ["Load-One", "Load-Two", "Load-Three", "Load-Four"]
    assert send([(number, "10,80,Molding,0") for number in numbers], 1)["created"] == 4
    loaded, updates = [], []

    def on_load(order, _context):
        loaded.append(order.wo_number)

    def on_execute(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("UPDATE work_orders"):
            updates.append(statement)

    event.listen(WorkOrder, "load", on_load)
    event.listen(engine.sync_engine, "before_cursor_execute", on_execute)
    try:
        # Each row changes a different column; the fourth changes nothing and the numbers differ in case.
        result = send([("LOAD-ONE", "11,80,Molding,0"), ("load-two", "10,81,Molding,0"),
                       ("Load-Three", "10,80,Molding,2"), ("load-four", "10,80,Molding,0")], 2)
    finally:
        event.remove(WorkOrder, "load", on_load)
        event.remove(engine.sync_engine, "before_cursor_execute", on_execute)

    assert (result["created"], result["updated"], result["unchanged"]) == (0, 3, 1)
    assert sorted(loaded) == sorted(numbers)  # the 150 seeded orders stay in the database
    assert len(updates) == 1
    with sqlite3.connect(client.app.state.database_path) as database:
        stored = database.execute(
            "SELECT wo_number, quantity, due_date_hours, wip_age_hours FROM work_orders "
            "WHERE wo_number LIKE 'Load-%' ORDER BY wo_number").fetchall()
    assert stored == [("Load-Four", 10, 80.0, 0.0), ("Load-One", 11, 80.0, 0.0),
                      ("Load-Three", 10, 80.0, 2.0), ("Load-Two", 10, 81.0, 0.0)]

