"""Exercise a populated legacy upgrade and custom-format PostgreSQL restore.

Uses a new, temporary PostgreSQL cluster; never connects to an existing server.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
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
    "schedule_lifecycle_events", "factory_snapshots", "quality_releases",
    "quality_inspections", "schedule_dispatches", "schedule_execution_events",
    "work_order_lot_splits", "work_order_transfer_changes", "factory_master_changes",
    "plan_decisions", "production_events", "runtime_source_files", "runtime_archives",
)
TABLE_ORDER = {
    "solve_requests": "key_hash", "quality_releases": "order_id, import_batch_id",
    "runtime_source_files": "sha256", "runtime_archives": "runtime",
}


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
        if tables == ALL_TABLES:
            actual = await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            assert {row["tablename"] for row in actual} == {*tables, "alembic_version"}
        result = {table: [dict(row) for row in await conn.fetch(
            f'SELECT * FROM "{table}" ORDER BY {TABLE_ORDER.get(table, "id")}')]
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
        INSERT INTO schedule_lifecycle_events (schedule_version_id, occurred_at, action, source, retention_cutoff, actor_id)
          VALUES ('s2', '2026-11-08 15:00:00+00', 'archive', 'retention', '2026-11-08 00:00:00+00', 'admin-fixture');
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
        INSERT INTO resources (id,name,plant,stage,capacity_units,alloy_compatibility,recipe_compatibility,
          setup_changeover_mins,status,blackout_windows,continuous_feed_mins)
          VALUES ('r2','Continuous furnace','plant-b','Sintering',80,'["alloy"]','["recipe"]',0,'ACTIVE','[]',20);
        UPDATE parts SET process_route='["Sintering"]', cycle_times_mins='{"Sintering":120}' WHERE id='p1';
        UPDATE work_orders SET wo_number='WO-1-L1', source_order_number='WO-1', current_stage='Sintering',
          stage_transfers='{"Sintering":{"plant":"plant-b","hours":1.5}}' WHERE id='w1';
        UPDATE work_orders SET status='QUALITY_HOLD', quality_hold_since='2026-11-07 09:00:00+00' WHERE id='w2';
        INSERT INTO import_batches (id,source,received_at,source_timestamp,created,updated,unchanged,rejected,
          rejected_rows,actor_id) VALUES ('i2','erp','2026-11-08 12:00:00+00','2026-11-08 11:00:00+00',
          0,1,0,0,'[]','admin-fixture');
        INSERT INTO quality_releases (order_id,import_batch_id,code,released_at,resulting_status)
          VALUES ('w1','i2','APPROVED','2026-11-08 10:00:00+00','QUEUED');
        INSERT INTO quality_inspections (id,order_id,hold_started_at,inspected_at,actor_id,passed,reference,release_batch_id)
          VALUES ('qi1','w1','2026-11-08 08:00:00+00','2026-11-08 09:00:00+00',
          'admin-fixture',true,'fixture inspection','i2');
        WITH dispatched AS (
          INSERT INTO schedule_dispatches (schedule_version_id,source,actor_id,released_at,planning_origin,manifest)
          VALUES ('s1','fixture MES','admin-fixture','2026-11-08 15:00:00+00','2026-11-01 00:00:00+00',
          '{"version":1,"operations":["o1"]}') RETURNING id
        )
        INSERT INTO schedule_execution_events (dispatch_id,event_id,operation_id,status,occurred_at)
          SELECT id,'mes-event-1','o1','COMPLETED','2026-11-08 16:00:00+00' FROM dispatched;
        INSERT INTO work_order_lot_splits (id,source_order_number,actor_id,applied_at,plan)
          VALUES ('lot-audit','WO-1','admin-fixture','2026-11-08 11:15:00+00','{"lots":["WO-1-L1"]}');
        INSERT INTO work_order_transfer_changes (id,order_id,actor_id,applied_at,plan)
          VALUES ('transfer-audit','w1','admin-fixture','2026-11-08 11:30:00+00','{"plant":"plant-b"}');
        INSERT INTO schedule_lifecycle_events (schedule_version_id,occurred_at,action,source,retention_cutoff,actor_id)
          VALUES ('expired-schedule','2026-11-09 00:00:00+00','expire','expiration',
          '2026-11-01 00:00:00+00','admin-fixture');
        UPDATE parts SET debinding_recipe_id='debinding-recipe' WHERE id='p1';
        INSERT INTO factory_master_changes (kind,subject_id,actor_id,applied_at,change)
          VALUES ('resource_move','r1','admin-fixture','2026-11-08 11:45:00+00',
          '{"before":{"plant":null},"after":{"plant":"plant-a"}}');
        INSERT INTO plan_decisions (schedule_version_id,decision,reason,actor,decided_at)
          VALUES ('s2','accepted','fixture reason','planner-fixture','2026-11-08 13:00:00+00');
        INSERT INTO production_events (id,source,external_event_id,payload_hash,work_order_id,stage,event_type,
          event_at,received_at,resource_id,quantity,readings)
          VALUES ('pe1','fixture MES','event-1',repeat('a',64),'w1','Sintering','INSPECTION_RECORDED',
          '2026-11-08 14:00:00+00','2026-11-08 14:01:00+00','r2',12,
          '[{"characteristic":"diameter","measured_value":10.02,"unit":"mm"}]');
        INSERT INTO runtime_source_files (sha256,content) VALUES (repeat('b',64),'VERSION = "fixture"');
        INSERT INTO runtime_archives (runtime,archive_version,created_at,python,ortools,system,machine,files)
          VALUES ('sha256:fixture',1,'2026-11-08 14:30:00+00','3.12.0','9.15.6755','Linux','x86_64',
          json_build_object('solver.py',repeat('b',64)));
        """)
        payload = {
            "resources": [json.loads(await conn.fetchval("SELECT row_to_json(r) FROM resources r WHERE id='r2'"))],
            "parts": [json.loads(await conn.fetchval("SELECT row_to_json(p) FROM parts p WHERE id='p1'"))],
            "orders": [json.loads(await conn.fetchval("""
                SELECT to_jsonb(w) - 'queue_entered_at' - 'quality_hold_since' FROM work_orders w WHERE id='w1'
                """))],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
        snapshot_id = 'sha256:' + hashlib.sha256(encoded.encode()).hexdigest()
        await conn.execute("INSERT INTO factory_snapshots (id,schema_version,payload) VALUES ($1,1,$2)",
                           snapshot_id, encoded)
        await conn.execute("""
            UPDATE schedule_versions SET provenance=provenance::jsonb ||
              jsonb_build_object('input_snapshot_id',$1::text,'replay_snapshot_version',1) WHERE id='s2'
            """, snapshot_id)
    finally:
        await conn.close()


async def insert_fixture(port, sql, *, database="legacy"):
    conn = await asyncpg.connect(host="127.0.0.1", port=port, user="postgres", database=database)
    try:
        return await conn.fetchval(sql)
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
            asyncio.run(insert_fixture(port, """
                INSERT INTO import_batches VALUES ('i1','erp','2026-11-01 12:00:00+00',
                  '2026-10-31 11:00:00+00',1,2,3,1,'[{"row":4,"error":"missing plant"}]');
            """))
            at_five = asyncio.run(snapshot(port, "legacy", (*TABLES, "import_batches")))
            run([sys.executable, "-m", "alembic", "upgrade", "0006_solve_requests"], env=env)
            asyncio.run(insert_fixture(port, """
                INSERT INTO solve_requests VALUES ('key1','payload1','{"schedule_id":"s2","ok":true}'),
                  ('key2','payload2',NULL);
            """))
            at_six = asyncio.run(snapshot(port, "legacy", LEGACY_TABLES))
            assert at_five["import_batches"] == at_six["import_batches"]
            run([sys.executable, "-m", "alembic", "upgrade", "0014_schedule_lifecycle"], env=env)
            legacy_event_id = asyncio.run(insert_fixture(port, """
                INSERT INTO schedule_lifecycle_events (schedule_version_id,occurred_at,action,source)
                  VALUES ('s1','2026-11-07 14:00:00+00','restore','manual') RETURNING id
            """))
            run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env)
            upgraded = asyncio.run(snapshot(port, "legacy"))
            assert upgraded["revision"] == head, (upgraded["revision"], head)
            assert [dict(batch, actor_id=None) for batch in at_six["import_batches"]] == upgraded["import_batches"]
            assert at_six["solve_requests"] == upgraded["solve_requests"]
            for table in TABLES:
                assert len(upgraded[table]) == len(original[table])
                for old, new in zip(original[table], upgraded[table], strict=True):
                    for key, value in old.items():
                        assert new[key] == value, (table, key)
            assert upgraded["resources"][0]["blackout_windows"] == "[]"
            assert upgraded["resources"][0]["calendar_coverage"] is None
            assert upgraded["resources"][0]["continuous_feed_mins"] is None
            assert upgraded["parts"][0]["process_route"] is None
            assert upgraded["parts"][0]["debinding_recipe_id"] is None
            assert upgraded["work_orders"][0]["locked_until_hour"] == 0
            assert all(row["plant"] is None for row in upgraded["work_orders"])
            assert all(row["queue_entered_at"] is None for row in upgraded["work_orders"])
            for column in ("source_order_number", "stage_transfers", "quality_hold_since", "lot_split_superseded_at"):
                assert all(row[column] is None for row in upgraded["work_orders"]), column
            assert upgraded["schedule_versions"][0]["provenance"] is None
            assert upgraded["schedule_versions"][0]["archived_at"] is None
            assert upgraded["published_schedules"] == []
            assert upgraded["stage_queue_visits"] == []
            assert upgraded["resource_utilization_windows"] == []
            assert upgraded["factory_snapshots"] == []
            assert upgraded["quality_releases"] == []
            legacy_event, = upgraded["schedule_lifecycle_events"]
            assert (legacy_event["id"], legacy_event["actor_id"]) == (legacy_event_id, None)
            asyncio.run(populate_current(port))
            upgraded = asyncio.run(snapshot(port, "legacy"))
            empty = [table for table in ALL_TABLES if not upgraded[table]]
            assert not empty, f"Add fixture rows, or the restore check proves nothing for {empty}"
            assert [row["plant"] for row in upgraded["work_orders"]] == ["plant-a", None]
            assert len(upgraded["import_batches"]) == 2 and len(upgraded["solve_requests"]) == 2
            assert upgraded["import_batches"][1]["actor_id"] == "admin-fixture"
            provenance = json.loads(upgraded["schedule_versions"][1]["provenance"])
            assert upgraded["schedule_versions"][1]["archived_at"] is not None
            assert upgraded["resources"][0]["calendar_coverage"] is not None
            assert upgraded["resources"][1]["continuous_feed_mins"] == 20
            assert upgraded["work_orders"][0]["queue_entered_at"] is not None
            assert upgraded["work_orders"][0]["source_order_number"] == "WO-1"
            assert json.loads(upgraded["work_orders"][0]["stage_transfers"])["Sintering"]["plant"] == "plant-b"
            assert upgraded["work_orders"][1]["quality_hold_since"] is not None
            assert len(upgraded["published_schedules"]) == 1
            assert len(upgraded["stage_queue_visits"]) == 1
            assert len(upgraded["resource_utilization_windows"]) == 1
            saved_snapshot, = upgraded["factory_snapshots"]
            assert saved_snapshot["id"] == provenance["input_snapshot_id"]
            assert saved_snapshot["schema_version"] == provenance["replay_snapshot_version"]
            assert json.loads(saved_snapshot["payload"])["resources"][0]["continuous_feed_mins"] == 20
            release, = upgraded["quality_releases"]
            assert (release["order_id"], release["import_batch_id"], release["code"]) == ("w1", "i2", "APPROVED")
            inspection, = upgraded["quality_inspections"]
            assert inspection["release_batch_id"] == release["import_batch_id"]
            dispatch, = upgraded["schedule_dispatches"]
            receipt, = upgraded["schedule_execution_events"]
            assert (receipt["dispatch_id"], receipt["status"]) == (dispatch["id"], "COMPLETED")
            split, = upgraded["work_order_lot_splits"]
            assert split["source_order_number"] == upgraded["work_orders"][0]["source_order_number"]
            transfer, = upgraded["work_order_transfer_changes"]
            assert transfer["order_id"] == upgraded["work_orders"][0]["id"]
            assert json.loads(saved_snapshot["payload"])["parts"][0]["debinding_recipe_id"] == "debinding-recipe"
            assert upgraded["schedule_lifecycle_events"][0] == legacy_event
            event = upgraded["schedule_lifecycle_events"][1]
            assert event["schedule_version_id"] == "s2"
            assert event["occurred_at"] == upgraded["schedule_versions"][1]["archived_at"]
            assert event["action"] == "archive" and event["source"] == "retention"
            assert event["retention_cutoff"] is not None
            assert event["actor_id"] == "admin-fixture"
            expiration = upgraded["schedule_lifecycle_events"][2]
            assert expiration["action"] == "expire" and expiration["schedule_version_id"] == "expired-schedule"
            backup = tmp / "legacy.dump"
            run([exe("pg_dump"), *common, "-Fc", "-f", backup, "legacy"])
            run([exe("createdb"), *common, "restored"])
            run([exe("pg_restore"), *common, "--exit-on-error", "--no-owner", "-d", "restored", backup])
            restored = asyncio.run(snapshot(port, "restored"))
            assert restored == upgraded, "Restored app records or migration revision differ"
            next_id = asyncio.run(insert_fixture(port, """
                INSERT INTO schedule_lifecycle_events (schedule_version_id,occurred_at,action,source)
                  VALUES ('s2','2026-11-09 12:00:00+00','restore','manual') RETURNING id
            """, database="restored"))
            assert next_id == expiration["id"] + 1, "Restored lifecycle sequence did not continue after the last event"
            print(f"PASS: populated 0001 -> {head}; {len(ALL_TABLES)} app tables, revision and lifecycle sequence matched")
        finally:
            if started:
                run([exe("pg_ctl"), "-D", data, "-m", "fast", "-w", "stop"], stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
