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


def test_readiness_counts_molding_skus_and_words_single_items_correctly(client):
    assert client.post("/api/seed").status_code == 200
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE parts SET tool_id = 'MOLD-' || id")
        db.execute("UPDATE parts SET tool_id = NULL WHERE id = (SELECT id FROM parts LIMIT 1)")
        db.execute("UPDATE resources SET status = 'ACTIVE', calendar_coverage = "
                   "json_object('model_hour_zero', '2026-12-07T00:00:00+00:00', 'coverage_hours', 1000)")
        db.execute("UPDATE resources SET calendar_coverage = NULL WHERE id = (SELECT id FROM resources LIMIT 1)")
        db.execute("UPDATE resources SET status = 'DOWN' WHERE id = "
                   "(SELECT id FROM resources ORDER BY id DESC LIMIT 1)")
    report = client.get("/api/factory/readiness").json()
    counts = report["counts"]
    assert counts["molding_parts"] == counts["molding_parts_with_tool_id"] + 1
    detail = {item["key"]: item["detail"] for item in report["checks"]}
    assert f"1 of {counts['molding_parts']} molding SKUs does not identify" in detail["mold_identity"]
    assert "for that SKU" in detail["mold_identity"]
    assert f"1 of {counts['active_resources']} active resources has no" in detail["calendar_coverage"]
    assert detail["resources_down"].startswith("1 resource is marked down")
    assert client.post("/api/seed").status_code == 200
