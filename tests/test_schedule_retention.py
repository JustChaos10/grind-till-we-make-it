from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

import main
from models import ScheduleLifecycleEvent, ScheduleVersion
from tests.helpers import lifespan_database


@pytest.mark.parametrize("days,interval", [("30", ""), ("0", "1"), ("30", "8761"), ("٣٠", "1")])
def test_partial_or_invalid_automatic_retention_policy_fails_startup(monkeypatch, days, interval):
    monkeypatch.setenv("INDOFLOW_RETENTION_DAYS", days)
    monkeypatch.setenv("INDOFLOW_RETENTION_INTERVAL_HOURS", interval)

    async def start():
        async with main.lifespan(main.app):
            pytest.fail("Invalid retention policy should prevent startup")

    with pytest.raises(RuntimeError, match="Set both INDOFLOW_RETENTION"):
        asyncio.run(start())


def test_automatic_retention_archives_old_versions_in_batches_on_startup(tmp_path, monkeypatch):
    monkeypatch.setenv("INDOFLOW_RETENTION_DAYS", "30")
    monkeypatch.setenv("INDOFLOW_RETENTION_INTERVAL_HOURS", "1")
    monkeypatch.setattr(main, "RETENTION_BATCH_SIZE", 1)

    async def exercise():
        engine, sessions, init_db, finished = lifespan_database(
            monkeypatch, tmp_path / "retention.db", "archive_retention_batch",
        )
        try:
            await init_db()
            now = datetime.now(timezone.utc)
            async with sessions() as session:
                session.add_all([
                    ScheduleVersion(id="first", mode="baseline", created_at=now - timedelta(days=32)),
                    ScheduleVersion(id="second", mode="baseline", created_at=now - timedelta(days=31)),
                    ScheduleVersion(id="new", mode="baseline", created_at=now - timedelta(days=1)),
                    ScheduleVersion(id="other-mode", mode="optimized", created_at=now - timedelta(days=40)),
                ])
                await session.commit()

            for _ in range(2):
                finished.clear()
                async with main.lifespan(main.app):
                    await asyncio.wait_for(finished.wait(), timeout=5)

            async with sessions() as session:
                active = await session.scalars(
                    select(ScheduleVersion.id).where(ScheduleVersion.archived_at.is_(None))
                )
                assert set(active) == {"new", "other-mode"}
                events = (await session.scalars(
                    select(ScheduleLifecycleEvent).order_by(ScheduleLifecycleEvent.id)
                )).all()
                assert [(row.schedule_version_id, row.action, row.source) for row in events] == [
                    ("first", "archive", "retention"),
                    ("second", "archive", "retention"),
                ]
                assert events[0].retention_cutoff == events[1].retention_cutoff
                assert all(row.actor_id == "system:retention" for row in events)
                cutoff = events[0].retention_cutoff.replace(tzinfo=timezone.utc)
                assert now - timedelta(days=30) <= cutoff <= datetime.now(timezone.utc) - timedelta(days=30)
        finally:
            await engine.dispose()

    asyncio.run(exercise())
