from __future__ import annotations

import sqlite3


def test_readiness_reports_coverage_gaps_without_writing_factory_data(client):
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE resources SET calendar_coverage = NULL")
        db.execute("UPDATE parts SET tool_id = NULL")

    before = client.get("/api/factory/readiness")
    assert before.status_code == 200, before.text
    report = before.json()
    assert report["status"] == "review"
    assert report["dataset_type"] == "synthetic"
    assert report["counts"]["work_orders"] > 0
    assert report["counts"]["schedulable_work_orders"] > 0
    assert {item["key"] for item in report["checks"]} >= {
        "calendar_coverage", "mold_identity", "synthetic_records",
    }

    with sqlite3.connect(client.app.state.database_path) as db:
        assert db.execute("SELECT COUNT(*) FROM resources WHERE calendar_coverage IS NULL").fetchone()[0] > 0
        assert db.execute("SELECT COUNT(*) FROM parts WHERE tool_id IS NULL").fetchone()[0] > 0


def test_readiness_explains_invalid_data_instead_of_failing_the_diagnostic(client):
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET plant = NULL WHERE id = (SELECT id FROM work_orders LIMIT 1)")
    response = client.get("/api/factory/readiness")
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["status"] == "blocked"
    blocker = next(item for item in report["checks"] if item["level"] == "blocker")
    assert "plant assignment" in blocker["detail"]
