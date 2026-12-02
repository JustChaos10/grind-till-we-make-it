import sqlite3

import pytest


PREVIEW = "/api/import/calendar/preview"
RECURRING = "/api/import/calendar/recurring"


def test_shift_calendar_preview_merges_overnight_shifts_and_closures(client):
    payload = {
        "timezone": "America/Chicago",
        "model_hour_zero": "2026-01-11T22:00:00-06:00",
        "coverage_end": "2026-01-12T05:00:00-06:00",
        "shifts": [
            {"weekday": 6, "start": "23:00", "end": "02:00"},
            {"weekday": 0, "start": "01:30", "end": "04:00"},
        ],
        "closures": [{"start": "2026-01-12T07:00:00Z", "end": "2026-01-12T07:30:00Z"}],
    }
    before = client.get("/api/import/freshness").json()
    response = client.post(PREVIEW, json=payload)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "timezone": "America/Chicago",
        "model_hour_zero": "2026-01-12T04:00:00+00:00",
        "coverage_end": "2026-01-12T11:00:00+00:00",
        "coverage_hours": 7,
        "available_hours": 4.5,
        "blackout_windows": [[0, 1], [3, 3.5], [6, 7]],
    }
    assert client.get("/api/import/freshness").json() == before


@pytest.mark.parametrize(("origin", "end", "available"), [
    ("2026-03-08T06:00:00Z", "2026-03-08T10:00:00Z", 2),
    ("2026-11-01T05:00:00Z", "2026-11-01T11:00:00Z", 4),
])
def test_shift_calendar_uses_real_elapsed_hours_during_dst(client, origin, end, available):
    response = client.post(PREVIEW, json={
        "timezone": "America/Chicago", "model_hour_zero": origin, "coverage_end": end,
        "shifts": [{"weekday": 6, "start": "01:00", "end": "04:00"}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["available_hours"] == available
    assert response.json()["blackout_windows"] == [[0, 1], [1 + available, 2 + available]]


def test_shift_calendar_preview_rejects_invalid_values_and_requires_admin(client, monkeypatch):
    payload = {
        "timezone": "UTC", "model_hour_zero": "2026-01-01T00:00:00Z",
        "coverage_end": "2026-01-02T00:00:00Z",
        "shifts": [{"weekday": 3, "start": "00:00", "end": "24:00"}],
    }
    assert client.post(PREVIEW, json=payload).json()["blackout_windows"] == []
    for invalid in [
        {"timezone": "../outside"}, {"coverage_end": "2026-01-02T00:00:00"},
        {"coverage_end": "2026-03-02T00:00:00Z"}, {"coverage_end": "2026-01-02T00:05:00Z"},
        {"shifts": [{"weekday": 3, "start": "08:10", "end": "16:00"}]},
        {"closures": [{"start": "2025-12-31T23:00:00Z", "end": "2026-01-01T01:00:00Z"}]},
    ]:
        assert client.post(PREVIEW, json={**payload, **invalid}).status_code == 422
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-key")
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "administrator-key")
    assert client.post(PREVIEW, json=payload, headers={"Authorization": "Bearer planner-key"}).status_code == 403
    assert client.post(PREVIEW, json=payload, headers={"Authorization": "Bearer administrator-key"}).status_code == 200


def test_recurring_calendar_import_safeguards_scheduling_and_published_plan_alignment(client):
    assert client.post("/api/seed").status_code == 200
    payload = {
        "model_hour_zero": "2026-01-05T00:00:00Z", "coverage_end": "2026-02-05T00:00:00Z",
        "rows": [
            {"resource_id": rid, "timezone": zone, "shifts": [
                {"weekday": day, "start": "00:00", "end": "24:00"} for day in range(7)
            ]} for rid, zone in (("M-1", "America/Chicago"), ("M-2", "Asia/Kolkata"))
        ],
    }
    options = {"time_limit_seconds": 0.1}
    try:
        imported = client.post(RECURRING, json=payload)
        assert imported.status_code == 200, imported.text
        assert imported.json()["updated"] == 2
        assert client.post(RECURRING, json=payload).json()["unchanged"] == 2

        before = client.get("/api/import/freshness").json()
        invalid = {**payload, "rows": [payload["rows"][0], {**payload["rows"][1], "resource_id": "missing"}]}
        assert client.post(RECURRING, json=invalid).status_code == 422
        assert client.post(RECURRING, json={**payload, "model_hour_zero": "2026-01-04T00:00:00Z"}).status_code == 409
        short = {**payload, "coverage_end": "2026-01-05T01:00:00Z"}
        assert client.post(RECURRING, json={**short, "rows": payload["rows"][:1]}).status_code == 409
        assert client.get("/api/import/freshness").json() == before

        run = client.post("/api/schedule/optimize", json=options)
        assert run.status_code == 200, run.text
        optimized = run.json()["comparison"]["optimized"]
        assert optimized["provenance"]["model_hour_zero"] == "2026-01-05T00:00:00+00:00"
        assert optimized["provenance"]["calendar_coverage_end"] == "2026-02-05T00:00:00+00:00"
        expected_zones = {"M-1": "America/Chicago", "M-2": "Asia/Kolkata"}
        assert optimized["provenance"]["resource_calendar_timezones"] == expected_zones
        saved = client.get(f'/api/schedules/{optimized["schedule_version_id"]}')
        assert saved.json()["provenance"]["resource_calendar_timezones"] == expected_zones
        proposed = run.json()["gantt"]["optimized"][0]
        published = {
            "schedule_id": optimized["schedule_version_id"], "source_system": "Test ERP", "source_revision": "1",
            "planning_origin": "2026-01-05T01:00:00Z", "operations": [{
                "wo_number": proposed["wo_number"], "stage": proposed["stage"],
                "starts_at": "2026-01-05T01:00:00Z", "ends_at": "2026-01-05T02:00:00Z",
            }],
        }
        assert client.post("/api/import/published-schedules", json=published).status_code == 409
        published["planning_origin"] = "2026-01-04T18:00:00-06:00"
        assert client.post("/api/import/published-schedules", json=published).status_code == 201

        shortened = client.post(RECURRING, json=short)
        assert shortened.status_code == 200, shortened.text
        for flow in ("optimize", "simulate"):
            rejected = client.post(f"/api/schedule/{flow}", json=options)
            assert rejected.status_code == 409, rejected.text
            assert "coverage" in rejected.json()["detail"]
        with sqlite3.connect(client.app.state.database_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM schedule_versions").fetchone()[0] == 2

        flat = {"rows": [{"resource_id": "M-1", "blackout_windows": []}]}
        assert client.post("/api/import/calendar", json=flat).json()["rejected"] == 1
        flat["rows"][0]["replace_recurring"] = True
        assert client.post("/api/import/calendar", json=flat).json()["updated"] == 1
        with sqlite3.connect(client.app.state.database_path) as connection:
            assert connection.execute("SELECT calendar_coverage FROM resources WHERE id = 'M-1'").fetchone() == (None,)
    finally:
        assert client.post("/api/seed").status_code == 200
        with sqlite3.connect(client.app.state.database_path) as connection:
            connection.execute("DELETE FROM import_batches WHERE source = 'calendar'")
