import asyncio
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import io
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from database import get_session
from main import app
from models import ScheduleVersion


def test_named_admins_authenticate_and_attribute_lifecycle(client, monkeypatch, tmp_path):
    path = tmp_path / "admins.json"
    first, second = "a" * 64, "b" * 64
    path.write_text(json.dumps({"alice": sha256(first.encode()).hexdigest(),
                                "bob": sha256(second.encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    query = "/api/admin/schedule-lifecycle?schedule_id=named-account-test"

    async def save_versions():
        async for session in get_session():
            session.add_all([
                ScheduleVersion(id="named-account-test", mode="named-account-test",
                                created_at=datetime(2024, 6, 1, tzinfo=timezone.utc)),
                ScheduleVersion(id="named-account-newest", mode="named-account-test",
                                created_at=datetime(2024, 8, 1, tzinfo=timezone.utc)),
            ])
            await session.commit()

    asyncio.run(save_versions())
    assert client.get(query).status_code == 403
    assert client.get("/api/flow-board").status_code == 401
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-test")
    planner_headers = {"Authorization": "Bearer planner-test"}
    alice_headers = {"Authorization": f"Bearer {first}", "X-Actor-Id": "bob"}
    bob_headers = {"Authorization": f"Bearer {second}"}
    assert client.get(query, headers=planner_headers).status_code == 403
    assert client.get("/api/flow-board", headers=alice_headers).status_code == 401
    action = "/api/schedules/named-account-test/archive"
    assert client.put(action, json={"archived": True}, headers=alice_headers).status_code == 200
    assert client.put(action, json={"archived": False}, headers=bob_headers).status_code == 200
    assert client.post("/api/admin/schedule-retention", headers=alice_headers,
                       json={"created_through": "2024-07-01T00:00:00Z", "apply": True}).status_code == 200
    events = client.get(query, headers=bob_headers).json()["items"]
    assert [(event["action"], event["source"], event["actor_id"]) for event in events] == [
        ("archive", "manual", "alice"), ("restore", "manual", "bob"), ("archive", "retention", "alice"),
    ]


def test_factory_imports_attribute_the_authenticated_admin(client, monkeypatch, tmp_path):
    path = tmp_path / "admins.json"
    token = "a" * 64
    path.write_text(json.dumps({"alice": sha256(token.encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "legacy-admin")
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-test")
    alice = {"Authorization": f"Bearer {token}", "X-Actor-Id": "forged"}
    legacy = {"Authorization": "Bearer legacy-admin", "X-Actor-Id": "forged"}
    planner = {"Authorization": "Bearer planner-test"}

    response = client.post("/api/import/resources", json={"rows": []}, headers=alice)
    assert response.status_code == 200, response.text
    named_batch = response.json()["batch_id"]
    response = client.post("/api/import/calendar", json={"rows": []}, headers=legacy)
    assert response.status_code == 200, response.text
    legacy_batch = response.json()["batch_id"]
    csv = "wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage\n"
    assert client.post("/api/import/erp-csv", content=csv, headers=planner).status_code == 403
    response = client.post("/api/import/erp-csv", content=csv, headers=alice)
    assert response.status_code == 200, response.text
    erp_batch = response.json()["batch_id"]

    response = client.get("/api/import/freshness", headers=planner)
    assert response.status_code == 200, response.text
    actors = {batch["id"]: batch["actor_id"] for batch in response.json()["batches"]}
    assert actors[named_batch] == "alice"
    assert actors[legacy_batch] is None
    assert actors[erp_batch] == "alice"


def test_quality_release_requires_latest_passing_inspection_and_preserves_evidence(client, monkeypatch, tmp_path):
    assert client.post("/api/seed").status_code == 200
    path = tmp_path / "admins.json"
    token = "a" * 64
    path.write_text(json.dumps({"alice": sha256(token.encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    monkeypatch.setenv("INDOFLOW_QUALITY_RELEASE_CODES", "qa-approved")
    admin = {"Authorization": f"Bearer {token}"}
    number = "QA-LOCAL-01"
    columns = ("wo_number,sku_code,plant,segment,alloy_family,quantity,due_date_hours,current_stage,status,"
               "process_route,finishing_cycle_mins,quality_inspection_cycle_mins\n")

    def import_order(status, hour):
        return client.post(
            "/api/import/erp-csv", headers={**admin, "X-Source-Timestamp": f"2025-01-01T{hour}:00:00Z"},
            content=columns + f"{number},QA-LOCAL-SKU,Plant-A,Aerospace,MIM-17-4PH,10,200,Quality Inspection,"
                              f"{status},Finishing>Quality Inspection,2,3\n",
        )

    result = import_order("QUALITY_HOLD", "00")
    assert result.json().get("created") == 1, result.text
    inspections = "/api/admin/quality/inspections"
    releases = "/api/admin/quality/releases"

    def inspect(reference, passed):
        result = client.post(inspections, headers=admin, json={"wo_number": number, "reference": reference, "passed": passed})
        assert result.status_code == 200, result.text
        return result.json()

    def approve(inspection):
        return client.post(releases, headers=admin, json={"inspection_id": inspection["inspection_id"], "code": "QA-APPROVED"})

    assert client.get(inspections, params={"wo_number": number}).status_code == 403
    early = inspect("report-1", True)
    assert inspect("report-1", True) == early
    failed = inspect("report-2", False)
    assert approve(early).status_code == 409
    assert approve(failed).status_code == 409
    latest = inspect("report-3", True)
    history = client.get(inspections, headers=admin, params={"wo_number": number}).json()
    assert history["releasable_inspection_id"] == latest["inspection_id"]
    assert latest["actor_id"] == "alice"
    released = approve(latest)
    assert released.status_code == 200, released.text
    assert released.json()["resulting_status"] == "COMPLETED"
    assert approve(latest).json() == released.json()
    stale = import_order("QUALITY_HOLD", "01")
    assert "newer than the in-app quality release" in str(stale.json()["rejected_rows"])
    history = client.get(inspections, headers=admin, params={"wo_number": number}).json()
    assert history["status"] == "COMPLETED"
    assert history["can_inspect"] is False
    assert history["items"][0]["release_batch_id"] == released.json()["release_batch_id"]


def test_quality_transfer_waits_for_audited_arrival_and_preserves_the_remaining_route(client, monkeypatch, tmp_path):
    assert client.post("/api/seed").status_code == 200
    rows = [
        {"resource_id": key, "name": key, "stage": stage, "plant": plant, "capacity_units": 100,
         "alloy_compatibility": ["MIM-17-4PH"], "recipe_compatibility": []}
        for key, stage, plant in [
            ("qa-check", "Quality Inspection", "QA A"), ("qa-pack", "Site: PACK", "QA B"),
            ("qa-label", "Site: LABEL", "QA C"),
        ]
    ]
    assert client.post("/api/import/resources", json={"rows": rows}).json()["created"] == 3
    tokens = {"alice": "a" * 64, "bob": "b" * 64}
    path = tmp_path / "admins.json"
    path.write_text(json.dumps({name: sha256(token.encode()).hexdigest() for name, token in tokens.items()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "legacy-token")
    monkeypatch.setenv("INDOFLOW_QUALITY_RELEASE_CODES", "qa-approved")
    alice = {"Authorization": f"Bearer {tokens['alice']}"}
    bob = {"Authorization": f"Bearer {tokens['bob']}"}
    number = "QA-TRANSFER-01"
    pending_route = {"Site: PACK": {"plant": "QA B", "hours": 1}, "Site: LABEL": {"plant": "QA C", "hours": 2}}
    body = io.StringIO()
    writer = csv.writer(body)
    writer.writerow(["wo_number", "sku_code", "plant", "segment", "alloy_family", "quantity", "due_date_hours",
                     "current_stage", "status", "process_route", "quality_inspection_cycle_mins",
                     "site_cycle_times_mins", "stage_transfers"])
    writer.writerow([number, "QA-TRANSFER-SKU", "QA A", "Aerospace", "MIM-17-4PH", 10, 200,
                     "Quality Inspection", "QUALITY_HOLD", "Quality Inspection>Site: PACK>Site: LABEL", 3,
                     json.dumps({"Site: PACK": 1, "Site: LABEL": 2}), json.dumps(pending_route)])

    def import_order(source_time):
        response = client.post("/api/import/erp-csv", content=body.getvalue(),
                               headers={**alice, "X-Source-Timestamp": source_time})
        assert response.status_code == 200, response.text
        return response.json()

    imported = import_order("2025-01-01T00:00:00Z")
    assert imported["created"] == 1, imported
    inspections = "/api/admin/quality/inspections"
    releases = "/api/admin/quality/releases"
    receipts = "/api/admin/quality/transfer-receipts"
    inspection = client.post(inspections, headers=alice, json={"wo_number": number, "reference": "report-1", "passed": True})
    assert inspection.status_code == 200, inspection.text
    inspection_id = inspection.json()["inspection_id"]
    approval = {"inspection_id": inspection_id, "code": "QA-APPROVED"}
    released = client.post(releases, headers=alice, json=approval)
    assert released.status_code == 200, released.text
    pending = released.json()
    assert pending["resulting_status"] == "AWAITING_TRANSFER"
    assert pending["transfer"] == {"origin_plant": "QA A", "destination_plant": "QA B",
                                   "destination_stage": "Site: PACK", "receipt": None}
    history = client.get(inspections, headers=bob, params={"wo_number": number}).json()
    assert history["status"] == "QUALITY_HOLD"
    assert not history["can_inspect"] and history["releasable_inspection_id"] is None
    assert history["items"][0] == pending
    assert client.post(inspections, headers=alice, json={"wo_number": number, "reference": "other", "passed": True}).status_code == 409
    assert "Record arrival" in str(import_order(datetime.now(timezone.utc).isoformat())["rejected_rows"])

    approved_at = datetime.fromisoformat(pending["released_at"])
    receipt = {"inspection_id": inspection_id, "destination_plant": "QA B", "reference": "delivery-02",
               "arrived_at": approved_at.isoformat()}
    assert client.post(receipts, headers={"Authorization": "Bearer legacy-token"}, json=receipt).status_code == 403
    assert client.post(receipts, headers=bob, json={**receipt, "destination_plant": "QA C"}).status_code == 409
    assert client.post(receipts, headers=bob, json={**receipt, "arrived_at": approved_at.replace(tzinfo=None).isoformat()}).status_code == 422
    for invalid_time in (approved_at - timedelta(seconds=1), approved_at + timedelta(hours=1)):
        assert client.post(receipts, headers=bob, json={**receipt, "arrived_at": invalid_time.isoformat()}).status_code == 409
    result = client.post(receipts, headers=bob, json=receipt)
    assert result.status_code == 200, result.text
    received = result.json()
    assert received["resulting_status"] == "QUEUED"
    assert received["transfer"]["receipt"]["actor_id"] == "bob"
    assert received["transfer"]["receipt"]["reference"] == "delivery-02"
    assert client.post(receipts, headers=bob, json=receipt).json() == received
    assert client.post(receipts, headers=bob, json={**receipt, "reference": "different"}).status_code == 409
    assert client.post(releases, headers=alice, json=approval).json() == received
    assert "newer than the in-app quality release" in str(import_order(approved_at.isoformat())["rejected_rows"])
    with sqlite3.connect(client.app.state.database_path) as db:
        plant, stage, status, transfers = db.execute(
            "SELECT plant, current_stage, status, stage_transfers FROM work_orders WHERE wo_number = ?", (number,),
        ).fetchone()
        assert (plant, stage, status) == ("QA B", "Site: PACK", "QUEUED")
        assert json.loads(transfers) == {"Site: LABEL": pending_route["Site: LABEL"]}
        assert db.execute("SELECT actor_id FROM import_batches WHERE id = ?", (received["release_batch_id"],)).fetchone() == ("alice",)


@pytest.mark.parametrize("content", ["{}", '{"alice":"bad"}', "duplicate", "matches planner"])
def test_invalid_named_configuration_prevents_startup(monkeypatch, tmp_path, content):
    path = tmp_path / "admins.json"
    fingerprint = sha256(b"planner-test").hexdigest()
    if content == "duplicate":
        content = f'{{"alice":"{fingerprint}","alice":"{"2" * 64}"}}'
    if content == "matches planner":
        monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-test")
        content = json.dumps({"alice": fingerprint})
    path.write_text(content, encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    with pytest.raises(RuntimeError, match="Invalid INDOFLOW_ADMIN_USERS_FILE"), TestClient(app):
        pytest.fail("Invalid account configuration should prevent startup")
