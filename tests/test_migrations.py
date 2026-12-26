from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing

from alembic.config import Config
from alembic.script import ScriptDirectory

from scripts.verify_postgres_recovery import ALL_TABLES


def test_fresh_database_migrates_to_head(tmp_path):
    database_path = tmp_path / "migration-check.db"
    env = os.environ.copy()
    env["APP_ENV"] = "development"
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{database_path.as_posix()}"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    with sqlite3.connect(database_path) as connection:
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert revision == ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    assert {"resources", "parts", "work_orders", "schedule_versions", "scheduled_operations"} <= tables
    assert "stage_queue_visits" in tables
    assert "resource_utilization_windows" in tables
    assert "schedule_lifecycle_events" in tables
    assert {"plan_decisions", "production_events"} <= tables
    # The PostgreSQL recovery check compares exactly these tables, so a new migration must add its own.
    assert {name for name in tables if not name.startswith("sqlite_")} == {*ALL_TABLES, "alembic_version"}
    with sqlite3.connect(database_path) as connection:
        resource_columns = {row[1] for row in connection.execute("PRAGMA table_info(resources)")}
        part_columns = {row[1] for row in connection.execute("PRAGMA table_info(parts)")}
        work_order_columns = {row[1] for row in connection.execute("PRAGMA table_info(work_orders)")}
        schedule_columns = {row[1] for row in connection.execute("PRAGMA table_info(schedule_versions)")}
    assert {"blackout_windows", "calendar_coverage"} <= resource_columns
    assert "tool_id" in part_columns
    assert "process_route" in part_columns
    assert {"locked_resource_id", "locked_until_hour", "queue_entered_at"} <= work_order_columns
    assert "plant" in work_order_columns
    assert "archived_at" in schedule_columns
    assert "planning_origin_at" in schedule_columns
    with sqlite3.connect(database_path) as connection:
        event_columns = {row[1] for row in connection.execute("PRAGMA table_info(production_events)")}
    assert {"source", "external_event_id", "payload_hash", "event_at", "received_at", "readings"} <= event_columns


def test_archive_migration_preserves_existing_history(tmp_path):
    database_path = tmp_path / "archive-upgrade.db"
    env = {**os.environ, "APP_ENV": "development", "DATABASE_URL": f"sqlite+aiosqlite:///{database_path.as_posix()}"}

    def migrate(*args):
        result = subprocess.run([sys.executable, "-m", "alembic", *args], capture_output=True, text=True, env=env)
        assert result.returncode == 0, result.stdout + result.stderr

    migrate("upgrade", "0008_published_schedules")
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.execute(
            "INSERT INTO schedule_versions (id, mode, total_late_orders, avg_wip_age_hours, summary_metrics)"
            " VALUES (?, ?, ?, ?, ?)",
            ("saved-run", "fifo", 1, 2.0, "{}"),
        )

    migrate("upgrade", "0009_schedule_archive")
    with closing(sqlite3.connect(database_path)) as connection, connection:
        assert connection.execute("SELECT id, archived_at FROM schedule_versions").fetchall() == [("saved-run", None)]
        connection.execute("UPDATE schedule_versions SET archived_at = '2026-12-01 00:00:00'")

    migrate("upgrade", "head")
    with closing(sqlite3.connect(database_path)) as connection:
        assert connection.execute("SELECT archived_at FROM schedule_versions").fetchall() == [("2026-12-01 00:00:00",)]
        assert connection.execute("SELECT * FROM schedule_lifecycle_events").fetchall() == []

    migrate("downgrade", "0008_published_schedules")
    with closing(sqlite3.connect(database_path)) as connection:
        assert connection.execute("SELECT id, total_late_orders FROM schedule_versions").fetchall() == [("saved-run", 1)]


def test_migrated_schema_matches_the_models(tmp_path):
    """Development builds tables from the models; production runs Alembic. They must agree."""
    import sqlalchemy as sa
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import factory_import  # noqa: F401  registers import_batches on the shared metadata
    from models import Base

    database_path = tmp_path / "drift-check.db"
    env = {**os.environ, "APP_ENV": "development", "DATABASE_URL": f"sqlite+aiosqlite:///{database_path.as_posix()}"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], check=False, capture_output=True, text=True, env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    engine = sa.create_engine(f"sqlite:///{database_path.as_posix()}")
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            differences = compare_metadata(context, Base.metadata)
    finally:
        engine.dispose()
    assert differences == [], "Add an Alembic migration for these model changes"


def test_dispatch_count_migration_counts_releases_already_saved(tmp_path):
    database_path = tmp_path / "dispatch-count.db"
    env = {**os.environ, "APP_ENV": "development", "DATABASE_URL": f"sqlite+aiosqlite:///{database_path.as_posix()}"}

    def migrate(*args):
        result = subprocess.run([sys.executable, "-m", "alembic", *args], capture_output=True, text=True, env=env)
        assert result.returncode == 0, result.stdout + result.stderr

    migrate("upgrade", "0032_runtime_archives")
    # An override reason may hold any character, including NUL.
    manifests = [{"operations": []}, {"operations": [{"id": "a"}] * 3, "decision_override": {"reason": "a\x00b"}}]
    with closing(sqlite3.connect(database_path)) as connection, connection:
        connection.executemany(
            "INSERT INTO schedule_dispatches (schedule_version_id, source, actor_id, released_at, planning_origin,"
            " manifest) VALUES (?, 'mes', 'a', '2026-12-01 00:00:00', '2026-12-01 00:00:00', ?)",
            [(f"plan-{number}", json.dumps(manifest)) for number, manifest in enumerate(manifests)],
        )

    migrate("upgrade", "head")
    with closing(sqlite3.connect(database_path)) as connection:
        assert connection.execute("SELECT operation_count FROM schedule_dispatches ORDER BY id").fetchall() == [(0,), (3,)]

    migrate("downgrade", "0032_runtime_archives")
    with closing(sqlite3.connect(database_path)) as connection:
        assert connection.execute("SELECT count(*) FROM schedule_dispatches").fetchone() == (2,)
