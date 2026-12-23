"""Explain whether the current factory snapshot is suitable for planning."""

from __future__ import annotations

from collections import Counter

from domain import UNSCHEDULABLE_ORDER_STATUSES, default_route
from factory_validation import FactoryDataError, validate_factory_data


def factory_readiness(resources, parts, work_orders, dataset_type: str) -> dict:
    active_resources = [resource for resource in resources if resource.status == "ACTIVE"]
    schedulable = [
        order for order in work_orders
        if order.status.upper() not in UNSCHEDULABLE_ORDER_STATUSES
    ]
    issues = []

    def add(level, key, title, detail, next_step, affected_count=0):
        issues.append({
            "level": level, "key": key, "title": title, "detail": detail,
            "next_step": next_step, "affected_count": affected_count,
        })

    if not resources or not parts or not work_orders:
        add("blocker", "empty_factory", "Factory data is incomplete",
            "Planning needs machines, part routes and work orders.",
            "Import the machines, the part routes and the open work orders.")
    else:
        try:
            validate_factory_data(resources, parts, work_orders)
        except (FactoryDataError, TypeError, ValueError) as exc:
            add("blocker", "factory_validation", "Factory data fails planning checks", str(exc),
                "Correct the named factory or work-order record, then import it again.")

    if not active_resources and schedulable:
        add("blocker", "no_active_resources", "No active machines can be scheduled",
            "There are open orders, but no machine in the list is active.",
            "Confirm machine status and import the approved machine list.", len(schedulable))

    active_with_calendars = sum(bool(resource.calendar_coverage) for resource in active_resources)
    if active_resources and active_with_calendars < len(active_resources):
        missing = len(active_resources) - active_with_calendars
        add("warning", "calendar_coverage", "Shift and maintenance coverage is incomplete",
            f"{missing} of {len(active_resources)} active resources {'has' if missing == 1 else 'have'} "
            "no imported calendar coverage. "
            "The schedule may treat off-shift time as available.",
            "Import approved shifts, holidays and maintenance windows for each machine.", missing)

    molding_parts = [
        part for part in parts
        if "Molding" in (part.process_route or default_route(part.requires_machining))
    ]
    with_tool = sum(bool(part.tool_id and part.tool_id.strip()) for part in molding_parts)
    if molding_parts and with_tool < len(molding_parts):
        missing = len(molding_parts) - with_tool
        add("warning", "mold_identity", "Physical mold identity is missing",
            f"{missing} of {len(molding_parts)} molding SKUs {'does' if missing == 1 else 'do'} not identify a "
            f"physical tool. A plan cannot see that two jobs need the same mold for {'that SKU' if missing == 1 else 'those SKUs'}.",
            "Add the approved tool number to each molding SKU before relying on the order of jobs on a mold.", missing)

    active_down = sum(resource.status == "DOWN" for resource in resources)
    if active_down:
        add("info", "resources_down", "Known machine outages are included",
            f"{active_down} {'resource is' if active_down == 1 else 'resources are'} marked down and excluded "
            "from new schedules.",
            "Confirm the status reflects the current floor state.", active_down)

    if dataset_type in {"synthetic", "mixed"}:
        add("warning", "synthetic_records", "Synthetic records are present",
            "Some or all current factory records are illustrative demo data.",
            "Do not use these records for operating decisions or savings claims.")
    elif dataset_type == "unknown":
        add("warning", "source_unverified", "Record source is not established",
            "There is no recorded ERP import or demo label that says where these records came from.",
            "Check where the records came from, and when, before using results.")

    status = "blocked" if any(item["level"] == "blocker" for item in issues) else (
        "review" if any(item["level"] == "warning" for item in issues) else "ready"
    )
    by_stage = Counter(order.current_stage for order in schedulable)
    return {
        "status": status,
        "dataset_type": dataset_type,
        "counts": {
            "resources": len(resources), "active_resources": len(active_resources),
            "parts": len(parts), "work_orders": len(work_orders),
            "schedulable_work_orders": len(schedulable),
            "excluded_work_orders": len(work_orders) - len(schedulable),
            "orders_by_current_stage": dict(sorted(by_stage.items())),
            "resources_with_calendar_coverage": active_with_calendars,
            "molding_parts": len(molding_parts),
            "molding_parts_with_tool_id": with_tool,
        },
        "checks": issues,
        "interpretation": "Readiness describes input coverage and consistency. It does not prove the schedule matches actual factory performance.",
    }
