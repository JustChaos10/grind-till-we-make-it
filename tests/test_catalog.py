import sqlite3


def test_catalog_exposes_scenario_choices_without_excluded_orders(client):
    seeded = client.post("/api/seed")
    assert seeded.status_code == 200

    response = client.get("/api/catalog")

    assert response.status_code == 200
    payload = response.json()
    assert payload["resources"]
    assert payload["work_orders"]
    assert all(order["status"] not in {"COMPLETED", "QUALITY_HOLD"} for order in payload["work_orders"])
    assert {"id", "name", "stage", "plant", "status"} <= payload["resources"][0].keys()
    assert {"id", "wo_number", "sku_code", "stage", "due_date_hours"} <= payload["work_orders"][0].keys()


def test_catalog_lists_held_orders_apart_from_planning_choices(client):
    assert client.post("/api/seed").status_code == 200
    before = client.get("/api/catalog").json()
    with sqlite3.connect(client.app.state.database_path) as connection:
        held = {number for number, in connection.execute(
            "SELECT wo_number FROM work_orders WHERE status = 'QUALITY_HOLD'")}
        chosen = before["work_orders"][0]
        connection.execute("UPDATE work_orders SET status = 'QUALITY_HOLD' WHERE id = ?", (chosen["id"],))
    assert {order["wo_number"] for order in before["held_work_orders"]} == held

    after = client.get("/api/catalog").json()
    assert {order["wo_number"] for order in after["held_work_orders"]} == held | {chosen["wo_number"]}
    assert after["work_orders"] == before["work_orders"][1:]
    listed = next(order for order in after["held_work_orders"] if order["id"] == chosen["id"])
    assert listed == {**chosen, "status": "QUALITY_HOLD"}
    assert client.get(f"/api/work-orders/{chosen['wo_number']}/traceability").status_code == 200


def test_trace_uses_the_same_route_as_the_work_order_list(client):
    assert client.post("/api/seed").status_code == 200
    for order in client.get("/api/work-orders?limit=20").json()["items"]:
        trace = client.get(f"/api/work-orders/{order['wo_number']}/traceability").json()
        assert trace["work_order"]["process_route"] == order["route_stages"]


def test_demo_furnace_downtime_reroutes_to_compatible_backup(client):
    assert client.post("/api/seed").status_code == 200

    response = client.post("/api/schedule/simulate", json={
        "down_resource_ids": ["F-1"],
        "time_limit_seconds": 0.2,
    })

    assert response.status_code == 200, response.text
    sintering_operations = [operation for operation in response.json()["gantt"] if operation["stage"] == "Sintering"]
    assert sintering_operations
    assert all(operation["resource_id"] != "F-1" for operation in sintering_operations)
