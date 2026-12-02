from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import main
from models import Base, ScheduleLifecycleEvent, ScheduleVersion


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
        engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'retention.db').as_posix()}")
        sessions = async_sessionmaker(engine)
        monkeypatch.setattr(main, "SessionLocal", sessions)

        async def init_db():
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)

        monkeypatch.setattr(main, "init_db", init_db)
        finished = asyncio.Event()
        archive_batch = main.archive_retention_batch

        async def archive_then_signal(*args, **kwargs):
            result = await archive_batch(*args, **kwargs)
            if not result["has_more"]:
                finished.set()
            return result

        monkeypatch.setattr(main, "archive_retention_batch", archive_then_signal)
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
