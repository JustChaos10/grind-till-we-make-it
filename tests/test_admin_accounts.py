import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json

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
