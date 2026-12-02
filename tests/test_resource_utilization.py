import pytest

IMPORT_URL = "/api/import/resource-utilization"
REPORT_URL = "/api/resource-utilization"


@pytest.fixture
def resource(client):
    assert client.post("/api/seed").status_code == 200
    return client.get("/api/catalog").json()["resources"][0]["id"]


def timestamp(hour):
    return f"2025-10-15T{hour:02}:00:00Z"


def windows(*pairs):
    return [{"starts_at": timestamp(start), "ends_at": timestamp(end)} for start, end in pairs]


def observation(resource, **changes):
    return {
        "source": "test-machine-events",
        "window_id": "2025-10-15",
        "resource_id": resource,
        "calendar_reference": "shift-log-29",
        "coverage_start": timestamp(8),
        "coverage_end": timestamp(20),
        "telemetry_complete": True,
        "scheduled_windows": windows((14, 18), (9, 12), (11, 13)),
        "running_windows": windows((8, 10), (10, 11), (12, 16), (18, 19)),
        **changes,
    }


def test_canonical_import_preserves_schedule_overlap_and_pages_reports(client, resource):
    query = {"resource_id": resource, "limit": 1}
    assert client.get(REPORT_URL, params=query).json()["items"] == []
    assert client.post(IMPORT_URL, json=observation(resource)).json() == {"created": True}
    retry = observation(
        resource, scheduled_windows=windows((9, 13), (14, 18)),
        running_windows=windows((18, 19), (12, 16), (8, 11)), coverage_start="2025-10-15T13:30:00+05:30",
    )
    assert client.post(IMPORT_URL, json=retry).json() == {"created": False}
    zero = observation(
        resource, window_id="zero", coverage_start=timestamp(9),
        scheduled_windows=windows((9, 13)), running_windows=windows((14, 15)),
    )
    assert client.post(IMPORT_URL, json=zero).json() == {"created": True}
    latest = client.get(REPORT_URL, params=query).json()
    assert latest["total"] == 2
    assert latest["items"][0]["window_id"] == "zero"
    assert latest["items"][0]["utilization_pct"] == 0
    assert latest["items"][0]["running_outside_schedule_hours"] == 1
    older = client.get(REPORT_URL, params={**query, "offset": 1}).json()
    assert older == {"total": 2, "offset": 1, "limit": 1, "items": [{
        "source": "test-machine-events", "window_id": "2025-10-15", "calendar_reference": "shift-log-29",
        "coverage_start": timestamp(8), "coverage_end": timestamp(20), "scheduled_hours": 8,
        "running_hours": 8, "running_in_schedule_hours": 5, "running_outside_schedule_hours": 3,
        "utilization_pct": 62.5,
    }]}
    assert client.post("/api/seed").status_code == 200
    after_reset = client.get("/api/catalog").json()["resources"][0]["id"]
    assert client.get(REPORT_URL, params={"resource_id": after_reset}).json()["total"] == 0


@pytest.mark.parametrize("changes", [
    {"telemetry_complete": False},
    {"telemetry_complete": "true"},
    {"coverage_end": "2200-01-01T00:00:00Z"},
    {"coverage_start": "2025-10-15T08:00:00"},
    {"scheduled_windows": windows((7, 10))},
    {"running_windows": windows((10, 10))},
    {"calendar_reference": " "},
])
def test_import_rejects_unusable_evidence(client, resource, changes):
    assert client.post(IMPORT_URL, json=observation(resource, **changes)).status_code == 422
    assert client.get(REPORT_URL, params={"resource_id": resource}).json()["total"] == 0


def test_conflict_unknown_resource_and_no_scheduled_hours(client, resource):
    payload = observation(resource, scheduled_windows=[], running_windows=windows((8, 9)))
    assert client.post(IMPORT_URL, json={**payload, "resource_id": "unknown"}).status_code == 422
    assert client.get(REPORT_URL, params={"resource_id": "unknown"}).status_code == 404
    assert client.post(IMPORT_URL, json=payload).status_code == 200
    assert client.post(IMPORT_URL, json={**payload, "calendar_reference": "other"}).status_code == 409
    assert client.get(REPORT_URL, params={"resource_id": resource, "offset": -1}).status_code == 422
    report, = client.get(REPORT_URL, params={"resource_id": resource}).json()["items"]
    assert report["calendar_reference"] == payload["calendar_reference"]
    assert report["scheduled_hours"] == 0
    assert report["running_in_schedule_hours"] == 0
    assert report["running_outside_schedule_hours"] == 1
    assert report["utilization_pct"] is None


def test_utilization_access_uses_api_token_for_reads_and_admin_token_for_import(client, resource, monkeypatch):
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "test-api-token")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "test-admin-token")
    api = {"Authorization": "Bearer test-api-token"}
    admin = {"Authorization": "Bearer test-admin-token"}
    payload = observation(resource)
    query = {"resource_id": resource}
    assert client.get(REPORT_URL, params=query).status_code == 401
    assert client.post(IMPORT_URL, json=payload).status_code == 403
    assert client.post(IMPORT_URL, json=payload, headers=api).status_code == 403
    assert client.post(IMPORT_URL, json=payload, headers=admin).status_code == 200
    assert client.get(REPORT_URL, params=query, headers=api).json()["total"] == 1
