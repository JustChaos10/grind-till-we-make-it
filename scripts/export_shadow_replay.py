"""Create a local-only plan-versus-execution report from a SQLite IndoFlow database."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from planning_insights import adherence  # noqa: E402


def load_report(database: Path, dispatch_id: int, tolerance_minutes: int, as_of: datetime | None = None) -> dict:
    if not database.is_file():
        raise FileNotFoundError(f"Local SQLite database not found: {database}")
    uri = f"file:{database.resolve().as_posix()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        connection.row_factory = sqlite3.Row
        release_row = connection.execute(
            "SELECT id, released_at, planning_origin, manifest FROM schedule_dispatches WHERE id = ?",
            (dispatch_id,),
        ).fetchone()
        if release_row is None:
            raise ValueError(f"Release {dispatch_id} was not found in the selected local database")
        events = connection.execute(
            "SELECT id, operation_id, status, occurred_at FROM schedule_execution_events "
            "WHERE dispatch_id = ? ORDER BY id",
            (dispatch_id,),
        ).fetchall()

    release = SimpleNamespace(
        id=release_row["id"], released_at=release_row["released_at"],
        planning_origin=datetime.fromisoformat(release_row["planning_origin"]),
        manifest=json.loads(release_row["manifest"]),
    )
    event_objects = [SimpleNamespace(
        id=row["id"], operation_id=row["operation_id"], status=row["status"],
        occurred_at=datetime.fromisoformat(row["occurred_at"]),
    ) for row in events]
    generated = as_of or datetime.now(timezone.utc)
    return {
        "report_type": "local_shadow_replay",
        "dispatch_id": dispatch_id,
        "generated_at": generated.isoformat(),
        "storage": "Read-only local SQLite; this script makes no network requests and writes no database rows.",
        "execution_receipts": len(event_objects),
        **adherence(release, event_objects, generated, tolerance_minutes),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Path("indoflow.db"), help="Local SQLite database path")
    parser.add_argument("--dispatch-id", type=int, required=True)
    parser.add_argument("--tolerance-minutes", type=int, default=15)
    parser.add_argument("--output", type=Path, required=True, help="Local JSON output path")
    parser.add_argument("--redact-orders", action="store_true", help="Replace work-order numbers in the report")
    args = parser.parse_args()
    if args.dispatch_id < 1 or not 0 <= args.tolerance_minutes <= 1440:
        parser.error("dispatch ID must be positive and tolerance must be between 0 and 1440 minutes")
    report = load_report(args.database, args.dispatch_id, args.tolerance_minutes)
    if args.redact_orders:
        aliases: dict[str, str] = {}
        for row in report["operations"]:
            row["wo_number"] = aliases.setdefault(row["wo_number"], f"Order {len(aliases) + 1}")
    rendered = json.dumps(report, indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")
    print(f"Wrote local-only report for release {args.dispatch_id} to {args.output}")


if __name__ == "__main__":
    main()
