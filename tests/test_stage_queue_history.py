import pytest

from main import validate_observation_credentials

IMPORT_URL = "/api/import/stage-queue-visits"
HISTORY_URL = "/api/stage-queue-history"


@pytest.fixture
def order(client):
    assert client.post("/api/seed").status_code == 200
    return client.get("/api/work-orders?limit=1").json()["items"][0]


def visit(order, visit_id="queue-1", **changes):
    return {"visit_id": visit_id, "wo_number": order["wo_number"], "stage": "Molding",
            "entered_at": "2026-10-15T09:00:00-05:00", "exited_at": "2026-10-15T15:30:00Z", **changes}


def test_queue_history_import_retry_and_reset(client, order):
    query = {"work_order_id": order["id"], "limit": 1}
    assert client.get(HISTORY_URL, params=query).json()["items"] == []
    early = visit(order)
    late = visit(order, "queue-2", entered_at="2026-10-15T15:30:00Z", exited_at="2026-10-15T15:45:00Z")
    payload = {"source": "test-mes", "rows": [early, late]}
    assert client.post(IMPORT_URL, json=payload).json() == {"created": 2, "unchanged": 0}
    payload["rows"][0] = {**early, "entered_at": "2026-10-15T14:00:00Z"}
    assert client.post(IMPORT_URL, json=payload).json() == {"created": 0, "unchanged": 2}

    first = client.get(HISTORY_URL, params=query).json()
    assert first["total"] == 2
    assert first["items"][0]["visit_id"] == "queue-2"
    second = client.get(HISTORY_URL, params={**query, "offset": 1}).json()
    assert second["items"] == [{
        "source": "test-mes", "visit_id": "queue-1", "stage": "Molding",
        "entered_at": "2026-10-15T14:00:00Z", "exited_at": "2026-10-15T15:30:00Z", "queue_hours": 1.5,
    }]
    assert client.get("/api/work-orders", params={"limit": 1}).json()["items"] == [order]
    assert client.post("/api/seed").status_code == 200
    new_order = client.get("/api/work-orders?limit=1").json()["items"][0]
    assert client.get(HISTORY_URL, params={"work_order_id": new_order["id"]}).json()["total"] == 0


def test_queue_history_rejects_invalid_and_conflicting_batches(client, order):
    payload = {"source": "test-mes", "rows": [visit(order)]}
    assert client.post(IMPORT_URL, json=payload).status_code == 200
    fresh = visit(order, "queue-3")
    for invalid in [
        {"wo_number": "unknown"}, {"stage": "Unknown"}, {"entered_at": "2026-10-15T14:00:00"},
        {"exited_at": "2026-10-15T13:59:59Z"}, {"visit_id": "queue-3"},
    ]:
        assert client.post(IMPORT_URL, json={**payload, "rows": [fresh, visit(order, **invalid)]}).status_code == 422
    changed = visit(order, exited_at="2026-10-15T15:45:00Z")
    assert client.post(IMPORT_URL, json={**payload, "rows": [fresh, changed]}).status_code == 409
    assert client.get(HISTORY_URL, params={"work_order_id": order["id"]}).json()["total"] == 1
    assert client.get(HISTORY_URL, params={"work_order_id": "unknown"}).status_code == 404


def test_queue_history_credentials(client, order, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    api = {"Authorization": "Bearer test-api-token"}
    admin = {"Authorization": "Bearer test-admin-token"}
    payload = {"source": "test-mes", "rows": [visit(order)]}
    query = {"work_order_id": order["id"]}
    assert client.get(HISTORY_URL, params=query).status_code == 401
    assert client.post(IMPORT_URL, json=payload, headers=api).status_code == 403
    assert client.post(IMPORT_URL, json=payload, headers=admin).status_code == 200
    assert client.get(HISTORY_URL, params=query, headers=api).json()["total"] == 1


def test_observation_collectors_are_limited_to_their_feed_and_source(client, order, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("INDOFLOW_QUEUE_VISITS_TOKEN", "a" * 64)
    monkeypatch.setenv("INDOFLOW_QUEUE_VISITS_SOURCE", "test-mes")
    monkeypatch.setenv("INDOFLOW_MACHINE_ACTIVITY_TOKEN", "b" * 64)
    monkeypatch.setenv("INDOFLOW_MACHINE_ACTIVITY_SOURCE", "test-machine")
    validate_observation_credentials(())
    queue = {"Authorization": f"Bearer {'a' * 64}"}
    machine = {"Authorization": f"Bearer {'b' * 64}"}
    api = {"Authorization": "Bearer test-api-token"}
    resource = client.get("/api/catalog", headers=api).json()["resources"][0]["id"]
    queue_payload = {"source": "test-mes", "rows": [visit(order)]}
    machine_payload = {
        "source": "test-machine", "window_id": "collector-shift", "resource_id": resource,
        "calendar_reference": "shift-log", "coverage_start": "2025-10-15T08:00:00Z",
        "coverage_end": "2025-10-15T16:00:00Z", "telemetry_complete": True,
        "scheduled_windows": [], "running_windows": [],
    }
    machine_url = "/api/import/resource-utilization"
    assert client.post(IMPORT_URL, json=queue_payload, headers=machine).status_code == 403
    assert client.post(machine_url, json=machine_payload, headers=queue).status_code == 403
    assert client.post(IMPORT_URL, json={**queue_payload, "source": "other"}, headers=queue).status_code == 403
    assert client.post(machine_url, json={**machine_payload, "source": "other"}, headers=machine).status_code == 403
    assert client.post("/api/seed", headers=machine).status_code == 403
    assert client.get("/api/catalog", headers=queue).status_code == 401
    assert client.post(IMPORT_URL, json=queue_payload, headers=queue).json() == {"created": 1, "unchanged": 0}
    assert client.post(machine_url, json=machine_payload, headers=machine).json() == {"created": True}
    assert client.post(machine_url, json=machine_payload, headers=machine).json() == {"created": False}

    monkeypatch.setenv("INDOFLOW_MACHINE_ACTIVITY_TOKEN", "a" * 64)
    with pytest.raises(RuntimeError, match="requires a unique"):
        validate_observation_credentials(())
