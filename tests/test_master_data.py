import json
import sqlite3
from hashlib import sha256

import pytest


@pytest.fixture
def master_admin(client, monkeypatch, tmp_path):
    assert client.post("/api/seed").status_code == 200
    token = "a" * 64
    path = tmp_path / "admins.json"
    path.write_text(json.dumps({"alice": sha256(token.encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    monkeypatch.setenv("INDOFLOW_ADMIN_TOKEN", "legacy-admin")
    yield {"Authorization": f"Bearer {token}", "X-Actor-Id": "ignored"}
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("DELETE FROM factory_master_changes WHERE subject_id LIKE 'master-test-%'")
        db.execute("DELETE FROM work_orders WHERE id LIKE 'master-test-%'")
        db.execute("DELETE FROM parts WHERE id LIKE 'master-test-%'")
        db.execute("DELETE FROM resources WHERE id LIKE 'master-test-%'")


def test_sku_process_change_requires_named_confirmation_and_closed_work(client, master_admin):
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute(
            "INSERT INTO parts (id, sku_code, name, segment, alloy_family, sintering_recipe_id, "
            "cycle_times_mins, requires_machining, process_route) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("master-test-part", "MASTER-SKU", "Master test", "Aerospace", "MIM-17-4PH", "NONE",
             '{"Finishing": 1}', 0, '["Finishing"]'),
        )
        db.execute(
            "INSERT INTO work_orders (id, wo_number, part_id, plant, quantity, due_date_hours, priority, "
            "current_stage, status, wip_age_hours, locked_until_hour) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("master-test-order", "MASTER-CLOSED", "master-test-part", "Hoskote", 1, 5, 3,
             "Finishing", "QUEUED", 0, 0),
        )
    path = "/api/admin/master-data-change"
    payload = {"kind": "sku_process", "sku_code": "MASTER-SKU", "reason": "Revised process sheet",
               "process_route": ["Finishing"], "cycle_times_mins": {"Finishing": 2}}
    assert client.post(path, json=payload, headers={"Authorization": "Bearer legacy-admin"}).status_code == 403
    blocked = client.post(path, json=payload, headers=master_admin)
    assert blocked.status_code == 409 and "Close active work orders" in blocked.text
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute("UPDATE work_orders SET status = 'COMPLETED' WHERE id = 'master-test-order'")
    response = client.post(path, json=payload, headers=master_admin)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["applied"] is False
    assert preview["before"]["cycle_times_mins"] == {"Finishing": 1}
    assert preview["after"]["cycle_times_mins"] == {"Finishing": 2}
    payload["preview_token"] = preview["preview_token"]
    assert client.post(path, json={**payload, "reason": "Changed reason"}, headers=master_admin).status_code == 409
    response = client.post(path, json=payload, headers=master_admin)
    assert response.status_code == 200, response.text
    assert response.json()["actor_id"] == "alice"
    with sqlite3.connect(client.app.state.database_path) as db:
        cycles, = db.execute("SELECT cycle_times_mins FROM parts WHERE id = 'master-test-part'").fetchone()
        assert json.loads(cycles) == {"Finishing": 2}
        assert db.execute("SELECT actor_id FROM factory_master_changes WHERE id = ?",
                          (response.json()["change_id"],)).fetchone() == ("alice",)


def test_resource_move_preserves_old_identity_and_blocks_reactivation(client, master_admin):
    with sqlite3.connect(client.app.state.database_path) as db:
        db.execute(
            "INSERT INTO resources (id, name, plant, stage, capacity_units, alloy_compatibility, "
            "recipe_compatibility, setup_changeover_mins, blackout_windows, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("master-test-source", "Master test old", "Hoskote", "Finishing", 7,
             '["MIM-17-4PH"]', "[]", 0, "[[1, 2]]", "DOWN"),
        )
    path = "/api/admin/master-data-change"
    payload = {"kind": "resource_move", "resource_id": "master-test-source", "successor_id": "master-test-new",
               "successor_name": "Master test new", "plant": "Doddaballapura", "stage": "Finishing",
               "reason": "Asset transfer"}
    response = client.post(path, json=payload, headers=master_admin)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["after"]["capacity_units"] == 7
    response = client.post(path, json={**payload, "preview_token": preview["preview_token"]}, headers=master_admin)
    assert response.status_code == 200, response.text
    with sqlite3.connect(client.app.state.database_path) as db:
        rows = db.execute(
            "SELECT id, plant, stage, status, capacity_units, blackout_windows FROM resources "
            "WHERE id IN ('master-test-source', 'master-test-new') ORDER BY id DESC",
        ).fetchall()
    assert [row[:5] for row in rows] == [
        ("master-test-source", "Hoskote", "Finishing", "INACTIVE", 7),
        ("master-test-new", "Doddaballapura", "Finishing", "INACTIVE", 7),
    ]
    assert [json.loads(row[5]) for row in rows] == [[[1, 2]], []]
    response = client.post("/api/import/resources", headers=master_admin, json={"rows": [{
        "resource_id": "master-test-source", "name": "Master test old", "plant": "Hoskote", "stage": "Finishing",
        "capacity_units": 7, "alloy_compatibility": ["MIM-17-4PH"], "recipe_compatibility": [], "status": "ACTIVE",
    }]})
    assert response.status_code == 200, response.text
    assert "the resource identity is retired" in response.text
    response = client.post("/api/import/resources", headers=master_admin, json={"rows": [{
        "resource_id": "master-test-new", "name": "Master test new", "plant": "Doddaballapura",
        "stage": "Finishing", "capacity_units": 7, "alloy_compatibility": [],
        "recipe_compatibility": [], "status": "ACTIVE",
    }]})
    assert response.status_code == 200, response.text
    assert "requires at least one alloy qualification" in response.text
