"""Planner insights built from solver results and recorded releases.

Every function here only rearranges numbers that already exist: solver results,
released manifests and execution receipts. Nothing is estimated or predicted.
"""

from datetime import datetime, timedelta
from hashlib import sha256

from observed_time import in_utc

MAX_LISTED = 10
# Metrics shown when comparing objectives and quotes; all come from calculate_metrics.
COMPARED_METRICS = (
    "late_orders", "weighted_tardiness_hours", "makespan_hours", "avg_wip_age_hours",
    "throughput", "furnace_batch_efficiency_pct", "furnace_runs",
)


def _weighted_lateness(specs, completions) -> float:
    return round(sum(
        max(0.0, completions[spec.id] - spec.due_date_hours) * spec.priority
        for spec in specs if spec.id in completions
    ), 2)


def promise_summary(reference, quoted, specs, quotes, step_hours: float) -> dict:
    """What accepting a prospective order does: its planned finish and who it pushes later.

    ``quotes`` are the order's lots; the order is finished when its last lot is.
    """
    quote = quotes[0]
    completion = max(quoted.completion_hours[lot.id] for lot in quotes)
    existing = [spec for spec in specs if spec.id in reference.completion_hours and spec.id in quoted.completion_hours]
    before_late = {spec.id for spec in existing if reference.completion_hours[spec.id] > spec.due_date_hours}
    after_late = {spec.id for spec in existing if quoted.completion_hours[spec.id] > spec.due_date_hours}
    delayed = []
    for spec in existing:
        before, after = reference.completion_hours[spec.id], quoted.completion_hours[spec.id]
        if after - before >= step_hours:
            delayed.append({
                "work_order_id": spec.id, "wo_number": spec.wo_number, "priority": spec.priority,
                "due_date_hours": spec.due_date_hours, "before_completion_hours": before,
                "after_completion_hours": after, "delay_hours": round(after - before, 2),
                "becomes_late": spec.id in after_late and spec.id not in before_late,
            })
    delayed.sort(key=lambda row: (not row["becomes_late"], -row["delay_hours"], row["wo_number"]))
    exact = {result.metrics.get("solver_status") for result in (reference, quoted)} == {"OPTIMAL"}
    return {
        "planned_completion_hours": completion,
        "requested_due_hours": quote.due_date_hours,
        "on_time": completion <= quote.due_date_hours,
        "late_by_hours": round(max(0.0, completion - quote.due_date_hours), 2),
        "existing_orders": {
            "late_before": len(before_late),
            "late_after": len(after_late),
            "newly_late": len(after_late - before_late),
            "weighted_lateness_before": _weighted_lateness(existing, reference.completion_hours),
            "weighted_lateness_after": _weighted_lateness(existing, quoted.completion_hours),
            "delayed_count": len(delayed),
            "delayed": delayed,
        },
        "method": quoted.metrics.get("solver_status"),
        # Two time-limited searches can differ for reasons unrelated to the new order.
        "search_noise_possible": not exact,
        "reproducible": all(result.metrics.get("reproducible") for result in (reference, quoted)),
    }


def plan_fingerprint(result) -> str:
    """Identify a plan by what runs where and when, whatever goal or search produced it."""
    rows = sorted((op.work_order_id, op.stage, op.resource_id, op.start_hour, op.end_hour) for op in result.operations)
    return "sha256:" + sha256(repr(rows).encode()).hexdigest()


def objective_option(profile: str, result) -> dict:
    return {
        "profile": profile,
        "metrics": {name: result.metrics.get(name) for name in COMPARED_METRICS},
        "solver_status": result.metrics.get("solver_status"),
        "objective_value": result.metrics.get("objective_value"),
        "plan_fingerprint": plan_fingerprint(result),
        "reproducible": bool(result.metrics.get("reproducible")),
    }


def release_change(manifest_operations, operations, offset_hours: float, step_hours: float) -> dict:
    """Compare a proposed plan with the last released plan, operation by operation."""
    released = {(row["work_order_id"], row["stage"]): row for row in manifest_operations}
    proposed = {(op.work_order_id, op.stage): op for op in operations}
    unchanged = retimed = reassigned = 0
    moves = []
    for key, op in proposed.items():
        row = released.get(key)
        if row is None:
            continue
        released_start = row["start_hour"] - offset_hours
        shift = round(op.start_hour - released_start, 2)
        moved_resource = op.resource_id != row["resource_id"]
        if moved_resource:
            reassigned += 1
        elif abs(shift) >= step_hours:
            retimed += 1
        else:
            unchanged += 1
            continue
        moves.append({
            "wo_number": row["work_order_number"], "stage": op.stage,
            "released_resource_id": row["resource_id"], "proposed_resource_id": op.resource_id,
            "start_shift_hours": shift,
        })
    moves.sort(key=lambda row: (-abs(row["start_shift_hours"]), row["wo_number"], row["stage"]))
    return {
        "compared": unchanged + retimed + reassigned,
        "unchanged": unchanged,
        "retimed": retimed,
        "reassigned": reassigned,
        "added": len(proposed.keys() - released.keys()),
        "no_longer_planned": len(released.keys() - proposed.keys()),
        "largest_moves": moves[:MAX_LISTED],
    }


def adherence(release, events, now: datetime, tolerance_minutes: int) -> dict:
    """Planned versus recorded execution for one released schedule."""
    tolerance = timedelta(minutes=tolerance_minutes)
    origin = in_utc(release.planning_origin)
    now = in_utc(now)
    started_at: dict[str, datetime] = {}
    finished: dict[str, tuple[str, datetime]] = {}
    for event in sorted(events, key=lambda item: item.id):
        if event.status == "IN_PROGRESS":
            started_at.setdefault(event.operation_id, in_utc(event.occurred_at))
        else:
            finished[event.operation_id] = (event.status, in_utc(event.occurred_at))
    rows = []
    counts = {"operations": 0, "not_started": 0, "in_progress": 0, "completed": 0, "canceled": 0,
              "started_on_time": 0, "completed_on_time": 0, "overdue_to_start": 0}
    for operation in release.manifest["operations"]:
        counts["operations"] += 1
        planned_start = origin + timedelta(hours=operation["start_hour"])
        planned_end = origin + timedelta(hours=operation["end_hour"])
        start = started_at.get(operation["id"])
        status, end = finished.get(operation["id"], (None, None))
        if status == "CANCELED":
            state = "canceled"
        elif status == "COMPLETED":
            state = "completed"
        elif start is not None:
            state = "in_progress"
        else:
            state = "not_started"
        counts[state] += 1
        start_delay = round((start - planned_start).total_seconds() / 60) if start else None
        end_delay = round((end - planned_end).total_seconds() / 60) if status == "COMPLETED" else None
        if start is not None and start - planned_start <= tolerance:
            counts["started_on_time"] += 1
        if status == "COMPLETED" and end - planned_end <= tolerance:
            counts["completed_on_time"] += 1
        if state == "not_started" and now - planned_start > tolerance:
            counts["overdue_to_start"] += 1
        rows.append({
            "operation_id": operation["id"], "wo_number": operation["work_order_number"],
            "stage": operation["stage"], "resource_id": operation["resource_id"], "state": state,
            "planned_start": planned_start.isoformat(), "planned_end": planned_end.isoformat(),
            "start_delay_minutes": start_delay, "end_delay_minutes": end_delay,
        })
    rows.sort(key=lambda row: (
        -(row["end_delay_minutes"] if row["end_delay_minutes"] is not None else row["start_delay_minutes"] or 0),
        row["planned_start"], row["operation_id"],
    ))
    return {"tolerance_minutes": tolerance_minutes, "counts": counts, "operations": rows[:500],
            "total_operations": len(rows)}
