import asyncio
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3

import pytest
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import main
import schedule_expiration
from models import Base, PlanDecision, ScheduleDispatch, ScheduleLifecycleEvent, ScheduleVersion, SolveRequest
from solve_controls import EXPIRED_SCHEDULE_RECEIPT


@pytest.mark.parametrize("days,interval", [("", "1"), ("30", "8761"), ("30", "٣")])
def test_invalid_automatic_expiration_policy_fails_startup(monkeypatch, days, interval):
    monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", days)
    monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS", interval)

    async def start():
        async with main.lifespan(main.app):
            pytest.fail("Invalid expiration policy should prevent startup")

    with pytest.raises(RuntimeError, match="Automatic schedule expiration requires"):
        asyncio.run(start())


def test_automatic_expiration_requires_opt_in_and_preserves_protected_history(monkeypatch, tmp_path):
    monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", "30")
    monkeypatch.setattr(schedule_expiration, "BATCH_SIZE", 1)

    async def exercise():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'expiration.db').as_posix()}")
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(main, "SessionLocal", sessions)

        async def init_db():
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)

        monkeypatch.setattr(main, "init_db", init_db)
        finished = asyncio.Event()
        expire_batch = main.expire_scheduled_batch

        async def expire_then_signal(*args):
            result = await expire_batch(*args)
            if not result["has_more"]:
                finished.set()
            return result

        monkeypatch.setattr(main, "expire_scheduled_batch", expire_then_signal)
        try:
            await init_db()
            now = datetime.now(timezone.utc)
            old = now - timedelta(days=35)
            async with sessions() as session:
                session.add_all([
                    ScheduleVersion(id="a", mode="baseline", created_at=old, archived_at=old),
                    ScheduleVersion(id="b", mode="baseline", created_at=old, archived_at=old),
                    ScheduleVersion(id="released", mode="baseline", created_at=old, archived_at=old),
                    ScheduleVersion(id="reference", mode="baseline", created_at=old, archived_at=old),
                    ScheduleVersion(id="recent", mode="baseline", created_at=old, archived_at=now),
                    ScheduleVersion(id="active", mode="optimized", created_at=old,
                                    provenance={"reference_schedule_version_id": "reference"}),
                ])
                await session.flush()
                session.add(ScheduleDispatch(schedule_version_id="released", source="mes", actor_id="planner",
                                             released_at=old, planning_origin=old, manifest={}))
                await session.commit()

            async with main.lifespan(main.app):
                async with sessions() as session:
                    assert len((await session.scalars(select(ScheduleVersion.id))).all()) == 6
                assert not finished.is_set()

            monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_INTERVAL_HOURS", "1")
            for _ in range(2):
                finished.clear()
                async with main.lifespan(main.app):
                    await asyncio.wait_for(finished.wait(), timeout=5)

            async with sessions() as session:
                assert set(await session.scalars(select(ScheduleVersion.id))) == {
                    "released", "reference", "recent", "active",
                }
                events = (await session.scalars(select(ScheduleLifecycleEvent).order_by(ScheduleLifecycleEvent.id))).all()
                assert [(event.schedule_version_id, event.action, event.actor_id) for event in events] == [
                    ("a", "expire", "system:expiration"), ("b", "expire", "system:expiration"),
                ]
        finally:
            await engine.dispose()

    asyncio.run(exercise())


def test_expiration_protects_references_and_preserves_named_audit(client, monkeypatch, tmp_path):
    assert client.post('/api/seed').status_code == 200
    request = {'save_name': 'Expiration test', 'demand_spike_pct': 5, 'time_limit_seconds': 0.1}
    solve = '/api/schedule/simulate'
    solve_headers = {'Idempotency-Key': 'expiration-test'}
    response = client.post(solve, json=request, headers=solve_headers)
    assert response.status_code == 200, response.text
    saved = response.json()['saved_scenario']
    snapshot_id = response.json()['provenance']['input_snapshot_id']

    endpoint = '/api/admin/schedule-expiration'
    cutoff = {'archived_through': '2021-01-01T00:00:00Z'}
    token = 'a' * 64
    admins = tmp_path / 'admins.json'
    admins.write_text(json.dumps({'alice': sha256(token.encode()).hexdigest()}), encoding='utf-8')
    monkeypatch.setenv('INDOFLOW_ADMIN_USERS_FILE', str(admins))
    monkeypatch.setenv('INDOFLOW_API_TOKEN', 'planner-test')
    planner_headers = {'Authorization': 'Bearer planner-test'}
    admin = {'Authorization': f'Bearer {token}'}
    assert client.post(endpoint, json=cutoff, headers=planner_headers).status_code == 403
    assert client.post(endpoint, json=cutoff, headers=admin).status_code == 409
    monkeypatch.setenv('INDOFLOW_SCHEDULE_EXPIRATION_DAYS', '30')
    assert client.post(endpoint, headers=admin, json={
        'archived_through': datetime.now(timezone.utc).isoformat(),
    }).status_code == 422

    for schedule_id in (saved['id'], saved['reference_id']):
        result = client.put(f'/api/schedules/{schedule_id}/archive', json={'archived': True}, headers=admin)
        assert result.status_code == 200, result.text
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute(
            'UPDATE schedule_versions SET archived_at = ? WHERE id IN (?, ?)',
            ('2020-01-01 00:00:00', saved['id'], saved['reference_id']),
        )

    preview = client.post(endpoint, json=cutoff, headers=admin)
    assert preview.status_code == 200, preview.text
    assert [item['id'] for item in preview.json()['items']] == [saved['id']]
    apply = {**cutoff, 'preview_token': preview.json()['preview_token']}
    assert client.post(endpoint, json={**apply, 'preview_token': '0' * 64}, headers=admin).status_code == 409
    expired = client.post(endpoint, json=apply, headers=admin)
    assert expired.status_code == 200, expired.text
    assert expired.json()['applied'] is True
    assert client.post(endpoint, json=apply, headers=admin).status_code == 409

    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute('SELECT COUNT(*) FROM scheduled_operations WHERE schedule_version_id = ?',
                                  (saved['id'],)).fetchone()[0] == 0
        assert connection.execute('SELECT 1 FROM factory_snapshots WHERE id = ?', (snapshot_id,)).fetchone() == (1,)
    assert client.get(f"/api/schedules/{saved['id']}", headers=planner_headers).status_code == 404
    events = client.get('/api/admin/schedule-lifecycle', params={'schedule_id': saved['id']}, headers=admin)
    assert [(event['action'], event['source'], event['actor_id']) for event in events.json()['items']] == [
        ('archive', 'manual', 'alice'), ('expire', 'expiration', 'alice'),
    ]
    assert client.post(solve, json=request, headers={**solve_headers, **planner_headers}).status_code == 410
    preview = client.post(endpoint, json=cutoff, headers=admin)
    assert [item['id'] for item in preview.json()['items']] == [saved['reference_id']]
    result = client.post(endpoint, headers=admin, json={**cutoff, 'preview_token': preview.json()['preview_token']})
    assert result.status_code == 200, result.text
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert connection.execute('SELECT 1 FROM factory_snapshots WHERE id = ?', (snapshot_id,)).fetchone() is None


def test_expiration_keeps_plans_with_a_recorded_decision(monkeypatch, tmp_path):
    monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", "30")

    def enforce_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async def exercise():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'decided.db').as_posix()}")
        event.listen(engine.sync_engine, "connect", enforce_foreign_keys)
        sessions = async_sessionmaker(engine)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            now = datetime.now(timezone.utc)
            old = now - timedelta(days=35)
            async with sessions() as session:
                session.add_all([
                    ScheduleVersion(id=name, mode="INDOFLOW_OPTIMIZED", created_at=old, archived_at=old)
                    for name in ("decided", "undecided")
                ])
                await session.flush()
                session.add(PlanDecision(schedule_version_id="decided", decision="rejected", reason="Too late",
                                         actor="alex", decided_at=old))
                await session.commit()
            async with sessions() as session:
                batch = await schedule_expiration.expire_scheduled_batch(session, now - timedelta(days=30), 30)
            assert [item["id"] for item in batch["items"]] == ["undecided"]
            async with sessions() as session:
                assert list(await session.scalars(select(ScheduleVersion.id))) == ["decided"]
                assert list(await session.scalars(select(PlanDecision.schedule_version_id))) == ["decided"]
        finally:
            await engine.dispose()

    asyncio.run(exercise())


@pytest.mark.parametrize("expired_plan", ["baseline", "optimized"])
def test_retry_of_an_expired_optimize_returns_410(client, monkeypatch, tmp_path, expired_plan):
    assert client.post("/api/seed").status_code == 200
    request = {"time_limit_seconds": 0.1}
    runs = {}
    for key in ("expiring", "kept"):
        response = client.post("/api/schedule/optimize", json=request, headers={"Idempotency-Key": key})
        assert response.status_code == 200, response.text
        runs[key] = response.json()
    plan_id = runs["expiring"]["comparison"][expired_plan]["schedule_version_id"]

    token = "a" * 64
    admins = tmp_path / "admins.json"
    admins.write_text(json.dumps({"alice": sha256(token.encode()).hexdigest()}), encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(admins))
    monkeypatch.setenv("INDOFLOW_API_TOKEN", "planner-test")
    monkeypatch.setenv("INDOFLOW_SCHEDULE_EXPIRATION_DAYS", "30")
    admin = {"Authorization": f"Bearer {token}"}
    assert client.put(f"/api/schedules/{plan_id}/archive", json={"archived": True}, headers=admin).status_code == 200
    with sqlite3.connect(client.app.state.database_path) as connection:
        connection.execute("UPDATE schedule_versions SET archived_at = '2020-01-01 00:00:00' WHERE id = ?", (plan_id,))
        others = {row[0] for row in connection.execute("SELECT id FROM schedule_versions")} - {plan_id}

    endpoint = "/api/admin/schedule-expiration"
    cutoff = {"archived_through": "2021-01-01T00:00:00Z"}
    preview = client.post(endpoint, json=cutoff, headers=admin).json()
    assert [item["id"] for item in preview["items"]] == [plan_id]
    applied = client.post(endpoint, json={**cutoff, "preview_token": preview["preview_token"]}, headers=admin)
    assert applied.status_code == 200, applied.text
    with sqlite3.connect(client.app.state.database_path) as connection:
        assert {row[0] for row in connection.execute("SELECT id FROM schedule_versions")} == others

    def retry(key):
        return client.post("/api/schedule/optimize", json=request,
                           headers={"Idempotency-Key": key, "Authorization": "Bearer planner-test"})

    assert retry("expiring").status_code == 410
    assert retry("kept").json() == runs["kept"]


def _optimize_receipt(baseline, optimized, pinned_from=None):
    return {"comparison": {
        "baseline": {"schedule_version_id": baseline},
        "optimized": {"schedule_version_id": optimized,
                      "provenance": {"operation_pins": {"source_schedule_id": pinned_from}}},
    }}


def test_expiration_searches_receipts_before_the_write_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_expiration, "BATCH_SIZE", 2)
    statements = []

    async def exercise():
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'receipts.db').as_posix()}")
        sessions = async_sessionmaker(engine)
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=35)
        receipts = {
            "expired-baseline": _optimize_receipt("a", "live"),
            "expired-optimized": _optimize_receipt("live", "b"),
            "expired-scenario": {"saved_scenario": {"id": "a", "reference_id": "b"}},
            "expired-reference": {"saved_scenario": {"id": "live", "reference_id": "b"}},
            "only-pinned-from-expired": _optimize_receipt("live", "live", pinned_from="a"),
            "restored": _optimize_receipt("restored", "live"),
            "late": _optimize_receipt("live", "late"),
            "still-solving": None,
            "already-expired": EXPIRED_SCHEDULE_RECEIPT,
        }

        async def saved_receipts():
            async with sessions() as session:
                return {row.key_hash: row.response for row in await session.scalars(select(SolveRequest))}

        async def expire():
            async with sessions() as session:
                batch = await schedule_expiration.expire_scheduled_batch(session, now - timedelta(days=30), 30)
            return [item["id"] for item in batch["items"]]

        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions() as session:
                session.add_all([
                    ScheduleVersion(id=name, mode="INDOFLOW_OPTIMIZED", created_at=old,
                                    archived_at=None if name == "live" else old + timedelta(minutes=minute))
                    for minute, name in enumerate(("a", "b", "restored", "restored-too", "referenced", "late", "live"))
                ])
                session.add_all([SolveRequest(key_hash=key, payload_hash="", response=response)
                                 for key, response in receipts.items()])
                await session.commit()

            event.listen(engine.sync_engine, "before_cursor_execute",
                         lambda _c, _cur, statement, *_: statements.append(statement))
            assert await expire() == ["a", "b"]
            locked = statements[statements.index("BEGIN IMMEDIATE"):]
            touching = [statement for statement in locked if "solve_requests" in statement]
            assert len(touching) == 1 and "JSON" not in touching[0]
            expected = {key: EXPIRED_SCHEDULE_RECEIPT if key.startswith("expired-") else response
                        for key, response in receipts.items()}
            assert await saved_receipts() == expected

            # Plans restored or referenced between the search and the lock stay. The plan that moves up was
            # not searched for yet, and its receipt must still expire.
            new_scenario = {"saved_scenario": {"id": "new-scenario", "reference_id": "referenced"}}
            lock_factory = schedule_expiration.lock_factory

            async def change_then_lock(session, *, write):
                async with sessions() as other:
                    await other.execute(update(ScheduleVersion).where(ScheduleVersion.id.like("restored%"))
                                        .values(archived_at=None))
                    other.add_all([
                        ScheduleVersion(id="new-scenario", mode="SCENARIO", created_at=now,
                                        provenance={"reference_schedule_version_id": "referenced"}),
                        SolveRequest(key_hash="new-scenario", payload_hash="", response=new_scenario),
                    ])
                    await other.commit()
                await lock_factory(session, write=write)

            monkeypatch.setattr(schedule_expiration, "lock_factory", change_then_lock)
            assert await expire() == ["late"]
            assert await saved_receipts() == {
                **expected, "late": EXPIRED_SCHEDULE_RECEIPT, "new-scenario": new_scenario,
            }
            async with sessions() as session:
                assert set(await session.scalars(select(ScheduleVersion.id))) == {
                    "restored", "restored-too", "referenced", "new-scenario", "live",
                }
        finally:
            await engine.dispose()

    asyncio.run(exercise())
