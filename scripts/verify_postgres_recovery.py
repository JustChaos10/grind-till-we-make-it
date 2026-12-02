"""Exercise a populated legacy upgrade and custom-format PostgreSQL restore.

Uses a new, temporary PostgreSQL cluster; never connects to an existing server.
"""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

import asyncpg
from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("resources", "parts", "work_orders", "schedule_versions", "scheduled_operations")
LEGACY_TABLES = (*TABLES, "import_batches", "solve_requests")
ALL_TABLES = (
    *LEGACY_TABLES, "published_schedules", "stage_queue_visits", "resource_utilization_windows",
    "schedule_lifecycle_events",
)


def run(args, **kwargs):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kwargs)


async def seed_and_check(port):
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database="legacy")
    try:
        await conn.execute("""
        INSERT INTO resources VALUES ('r1','Legacy press','plant-a','press',10,'[]','[]',5,'active');
        INSERT INTO parts VALUES ('p1','SKU-1','Legacy part','test','alloy','recipe','{}',false);
        INSERT INTO work_orders VALUES ('w1','WO-1','p1',12,48,1,'press','active',3);
        INSERT INTO work_orders VALUES ('w2','WO-2','p1',8,60,2,'press','active',4);
        INSERT INTO schedule_versions (id,mode,total_late_orders,avg_wip_age_hours,bottleneck_resource_id,summary_metrics)
          VALUES ('s1','baseline',0,3,'r1','{"fixture":true}');
        INSERT INTO scheduled_operations VALUES ('o1','s1','w1','r1','press',0,2,NULL,false,NULL);
        """)
        return {table: [dict(row) for row in await conn.fetch(f'SELECT * FROM "{table}" ORDER BY id')]
                for table in TABLES}
    finally:
        await conn.close()


async def snapshot(port, database, tables=ALL_TABLES):
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database=database)
    try:
        result = {table: [dict(row) for row in await conn.fetch(
            f'SELECT * FROM "{table}" ORDER BY {"key_hash" if table == "solve_requests" else "id"}')]
                  for table in tables}
        result["revision"] = await conn.fetchval("SELECT version_num FROM alembic_version")
        return result
    finally:
        await conn.close()


async def populate_current(port):
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database="legacy")
    try:
        # This assignment represents a confirmed plant input for w1 only.
        await conn.execute("""
        UPDATE work_orders SET plant='plant-a', queue_entered_at='2026-11-01 12:15:00+00' WHERE id='w1';
        UPDATE resources SET calendar_coverage='{"timezone":"Etc/UTC","model_hour_zero":"2026-11-01T00:00:00+00:00",
          "coverage_end":"2026-11-08T00:00:00+00:00","coverage_hours":168}' WHERE id='r1';
        INSERT INTO schedule_versions (id,mode,total_late_orders,avg_wip_age_hours,
          bottleneck_resource_id,summary_metrics,provenance,archived_at)
          VALUES ('s2','INDOFLOW_OPTIMIZED',1,4,'r1','{"count":2}',
          '{"source":"fixture","import_batch":"i1","partial":true}', '2026-11-08 15:00:00+00');
        INSERT INTO schedule_lifecycle_events (schedule_version_id, occurred_at, action, source, retention_cutoff)
          VALUES ('s2', '2026-11-08 15:00:00+00', 'archive', 'retention', '2026-11-08 00:00:00+00');
        INSERT INTO published_schedules (id,input_snapshot_id,source_system,source_revision,
          planning_origin,imported_at,operations)
          VALUES ('p1','fixture-snapshot','fixture','rev-1','2026-11-01T00:00:00+00:00',
          '2026-11-01 16:00:00+00','[{"wo_number":"WO-1","stage":"press",
            "starts_at":"2026-11-01T00:00:00+00:00","ends_at":"2026-11-01T02:00:00+00:00"}]');
        INSERT INTO stage_queue_visits (id,source,visit_id,work_order_id,stage,entered_at,exited_at)
          VALUES ('q1','fixture MES','visit-1','w1','press','2026-11-01 01:00:00+00','2026-11-01 02:00:00+00');
        INSERT INTO resource_utilization_windows (id,source,window_id,resource_id,calendar_reference,
          coverage_start,coverage_end,scheduled_windows,running_windows)
          VALUES ('u1','fixture machine log','window-1','r1','fixture calendar v1',
          '2026-11-01 00:00:00+00','2026-11-02 00:00:00+00',
          '[["2026-11-01T08:00:00+00:00","2026-11-01T16:00:00+00:00"]]',
          '[["2026-11-01T08:30:00+00:00","2026-11-01T13:30:00+00:00"]]');
        """)
    finally:
        await conn.close()


async def insert_revision_fixtures(port, sql):
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database="legacy")
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, required=True, help="Directory containing PostgreSQL server and client tools")
    args = parser.parse_args()
    def exe(name):
        return args.pg_bin / (name + (".exe" if os.name == "nt" else ""))
    for name in ("initdb", "pg_ctl", "createdb", "pg_dump", "pg_restore"):
        if not exe(name).is_file():
            parser.error(f"Missing PostgreSQL tool: {exe(name)}")
    head = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini"))).get_current_head()
    with tempfile.TemporaryDirectory(prefix="indoflow-recovery-") as tmp:
        tmp = Path(tmp)
        data = tmp / "cluster"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        started = False
        try:
            run([exe("initdb"), "-D", data, "-U", "postgres", "-A", "trust", "--no-instructions"], stdout=subprocess.DEVNULL)
            run([exe("pg_ctl"), "-D", data, "-l", tmp / "postgres.log", "-o", f'-h 127.0.0.1 -p {port}', "-w", "start"], stdout=subprocess.DEVNULL)
            started = True
            common = ["-h", "127.0.0.1", "-p", str(port), "-U", "postgres"]
            run([exe("createdb"), *common, "legacy"])
            env = os.environ.copy()
            env.update(APP_ENV="development", DATABASE_URL=f"postgresql+asyncpg://postgres@127.0.0.1:{port}/legacy")
            run([sys.executable, "-m", "alembic", "upgrade", "0001_initial"], env=env)
            original = asyncio.run(seed_and_check(port))
            run([sys.executable, "-m", "alembic", "upgrade", "0005_import_batches"], env=env)
            asyncio.run(insert_revision_fixtures(port, """
                INSERT INTO import_batches VALUES ('i1','erp','2026-11-01 12:00:00+00',
                  '2026-10-31 11:00:00+00',1,2,3,1,'[{"row":4,"error":"missing plant"}]');
            """))
            at_five = asyncio.run(snapshot(port, "legacy", (*TABLES, "import_batches")))
            run([sys.executable, "-m", "alembic", "upgrade", "0006_solve_requests"], env=env)
            asyncio.run(insert_revision_fixtures(port, """
                INSERT INTO solve_requests VALUES ('key1','payload1','{"schedule_id":"s2","ok":true}');
                INSERT INTO solve_requests VALUES ('key2','payload2',NULL);
            """))
            at_six = asyncio.run(snapshot(port, "legacy", LEGACY_TABLES))
            assert at_five["import_batches"] == at_six["import_batches"]
            run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env)
            upgraded = asyncio.run(snapshot(port, "legacy"))
            assert upgraded["revision"] == head, (upgraded["revision"], head)
            assert at_six["import_batches"] == upgraded["import_batches"]
            assert at_six["solve_requests"] == upgraded["solve_requests"]
            for table in TABLES:
                assert len(upgraded[table]) == len(original[table])
                for old, new in zip(original[table], upgraded[table], strict=True):
                    for key, value in old.items():
                        assert new[key] == value, (table, key)
            assert upgraded["resources"][0]["blackout_windows"] == "[]"
            assert upgraded["resources"][0]["calendar_coverage"] is None
            assert upgraded["parts"][0]["process_route"] is None
            assert upgraded["work_orders"][0]["locked_until_hour"] == 0
            assert all(row["plant"] is None for row in upgraded["work_orders"])
            assert all(row["queue_entered_at"] is None for row in upgraded["work_orders"])
            assert upgraded["schedule_versions"][0]["provenance"] is None
            assert upgraded["schedule_versions"][0]["archived_at"] is None
            assert upgraded["published_schedules"] == []
            assert upgraded["stage_queue_visits"] == []
            assert upgraded["resource_utilization_windows"] == []
            asyncio.run(populate_current(port))
            upgraded = asyncio.run(snapshot(port, "legacy"))
            assert [row["plant"] for row in upgraded["work_orders"]] == ["plant-a", None]
            assert len(upgraded["import_batches"]) == 1 and len(upgraded["solve_requests"]) == 2
            assert upgraded["schedule_versions"][1]["provenance"] is not None
            assert upgraded["schedule_versions"][1]["archived_at"] is not None
            assert upgraded["resources"][0]["calendar_coverage"] is not None
            assert upgraded["work_orders"][0]["queue_entered_at"] is not None
            assert len(upgraded["published_schedules"]) == 1
            assert len(upgraded["stage_queue_visits"]) == 1
            assert len(upgraded["resource_utilization_windows"]) == 1
            event, = upgraded["schedule_lifecycle_events"]
            assert event["schedule_version_id"] == "s2"
            assert event["occurred_at"] == upgraded["schedule_versions"][1]["archived_at"]
            assert event["action"] == "archive" and event["source"] == "retention"
            assert event["retention_cutoff"] is not None
            backup = tmp / "legacy.dump"
            run([exe("pg_dump"), *common, "-Fc", "-f", backup, "legacy"])
            run([exe("createdb"), *common, "restored"])
            run([exe("pg_restore"), *common, "--exit-on-error", "--no-owner", "-d", "restored", backup])
            restored = asyncio.run(snapshot(port, "restored"))
            assert restored == upgraded, "Restored app records or migration revision differ"
            print(f"PASS: populated 0001 -> {head}; {len(ALL_TABLES)} app tables and revision restored and matched")
        finally:
            if started:
                run([exe("pg_ctl"), "-D", data, "-m", "fast", "-w", "stop"], stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
