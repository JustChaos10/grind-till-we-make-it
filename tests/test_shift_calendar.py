import pytest


PREVIEW = "/api/import/calendar/preview"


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
