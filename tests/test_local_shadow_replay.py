from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from scripts.export_shadow_replay import load_report


def test_local_shadow_export_reads_only_and_reports_actual_execution(tmp_path):
    database = tmp_path / "factory.db"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE schedule_dispatches (
              id INTEGER PRIMARY KEY, released_at TEXT, planning_origin TEXT, manifest TEXT
            );
            CREATE TABLE schedule_execution_events (
              id INTEGER PRIMARY KEY, dispatch_id INTEGER, operation_id TEXT,
              status TEXT, occurred_at TEXT
            );
        """)
        connection.execute(
            "INSERT INTO schedule_dispatches VALUES (?, ?, ?, ?)",
            (7, "2026-12-07T08:00:00+00:00", "2026-12-07T08:00:00+00:00",
             json.dumps({"operations": [{
                 "id": "op-1", "work_order_number": "WO-1", "stage": "Molding",
                 "resource_id": "M-1", "start_hour": 0, "end_hour": 1,
             }]})),
        )
        connection.execute(
            "INSERT INTO schedule_execution_events VALUES (?, ?, ?, ?, ?)",
            (1, 7, "op-1", "COMPLETED", "2026-12-07T09:30:00+00:00"),
        )

    report = load_report(
        database, 7, 15, datetime(2026, 12, 7, 10, tzinfo=timezone.utc),
    )
    assert report["report_type"] == "local_shadow_replay"
    assert report["execution_receipts"] == 1
    assert report["counts"]["completed"] == 1
    assert report["operations"][0]["end_delay_minutes"] == 30
    assert "no network requests" in report["storage"]
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM schedule_execution_events").fetchone()[0] == 1


def test_local_shadow_export_refuses_unknown_release(tmp_path):
    database = tmp_path / "empty.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE schedule_dispatches (id INTEGER PRIMARY KEY, released_at TEXT, planning_origin TEXT, manifest TEXT)")
        connection.execute("CREATE TABLE schedule_execution_events (id INTEGER PRIMARY KEY, dispatch_id INTEGER, operation_id TEXT, status TEXT, occurred_at TEXT)")
    try:
        load_report(database, 404, 15)
    except ValueError as exc:
        assert "was not found" in str(exc)
    else:
        raise AssertionError("Unknown release should not create an empty report")


def test_readme_command_starts_and_gives_each_order_one_alias(tmp_path):
    database = tmp_path / "factory.db"
    operations = [
        {"id": f"op-{index}", "work_order_number": number, "stage": "Molding", "resource_id": "M-1",
         "start_hour": index, "end_hour": index + 1}
        for index, number in enumerate(["WO-1", "WO-2", "WO-1"])
    ]
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE schedule_dispatches (id INTEGER PRIMARY KEY, released_at TEXT, planning_origin TEXT, manifest TEXT)")
        connection.execute("CREATE TABLE schedule_execution_events (id INTEGER PRIMARY KEY, dispatch_id INTEGER, operation_id TEXT, status TEXT, occurred_at TEXT)")
        connection.execute(
            "INSERT INTO schedule_dispatches VALUES (?, ?, ?, ?)",
            (7, "2026-12-07T08:00:00+00:00", "2026-12-07T08:00:00+00:00", json.dumps({"operations": operations})),
        )
    output = tmp_path / "review.json"
    # No PYTHONPATH: the script has to find the backend modules by itself.
    environment = {name: value for name, value in os.environ.items() if name != "PYTHONPATH"}
    result = subprocess.run(
        [sys.executable, "scripts/export_shadow_replay.py", "--database", str(database), "--dispatch-id", "7",
         "--output", str(output), "--redact-orders"],
        cwd=Path(__file__).resolve().parents[1], env=environment, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    aliases = {row["operation_id"]: row["wo_number"]
               for row in json.loads(output.read_text(encoding="utf-8"))["operations"]}
    assert aliases["op-0"] == aliases["op-2"] != aliases["op-1"]
    assert set(aliases.values()) == {"Order 1", "Order 2"}
