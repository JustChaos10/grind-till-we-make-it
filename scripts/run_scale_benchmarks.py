"""Measure solver runtime and objective trade-offs on a deterministic factory-size ladder.

Generated orders include multiple SKUs, alloys, priorities and due dates. This
is a synthetic stress test, not a customer dataset or a performance prediction.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import random
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from baseline import schedule as baseline_schedule
from domain import OrderSpec
from seed import SEED, make_parts, make_resources
from solver import OBJECTIVE_WEIGHTS, solve
from validator import validate_schedule_rows


def _factory():
    rng = random.Random(SEED)
    parts = {part.id: part for part in make_parts(rng)}
    resources = make_resources()
    templates = [resource for resource in resources if resource.stage in {"Molding", "CNC Machining", "Finishing"}]
    for index in range(27):
        source = templates[index % len(templates)]
        resources.append(type(source)(
            id=f"SCALE-{index:02d}", name=f"SCALE-{index:02d}", plant=source.plant,
            stage=source.stage, capacity_units=source.capacity_units,
            alloy_compatibility=list(source.alloy_compatibility),
            recipe_compatibility=list(source.recipe_compatibility),
            setup_changeover_mins=source.setup_changeover_mins,
            blackout_windows=[], status="ACTIVE",
        ))
    for part in parts.values():
        part.tool_id = None
    return parts, resources


def _orders(count: int, parts: list, resources) -> list[OrderSpec]:
    furnaces = [resource for resource in resources if resource.stage == "Sintering"]
    orders = []
    for index in range(count):
        part = parts[(index * 17) % len(parts)]
        furnace = next(resource for resource in furnaces if
                       part.alloy_family in resource.alloy_compatibility and
                       part.sintering_recipe_id in resource.recipe_compatibility)
        orders.append(OrderSpec(
            id=f"scale-{index:04d}", wo_number=f"SCALE-WO-{index:04d}", part_id=part.id,
            quantity=1 + (index * 29) % 100,
            due_date_hours=-24.0 if index % 10 == 0 else float(36 + (index * 53) % 300),
            priority=1 + (index * 7) % 5, current_stage="Molding",
            wip_age_hours=float(index % 40), plant=furnace.plant,
        ))
    return orders


def _measure(result, orders, parts, resources, elapsed: float) -> dict:
    validation = validate_schedule_rows(result.operations, orders, list(parts.values()), resources)
    receipt = validation.as_dict()
    return {
        "mode": result.mode,
        "solver_status": result.metrics.get("solver_status"),
        "cp_sat_status": result.metrics.get("cp_sat_status"),
        "dispatch_policy": result.metrics.get("dispatch_policy"),
        "dispatch_candidates_evaluated": result.metrics.get("dispatch_candidates"),
        "elapsed_seconds": round(elapsed, 3),
        "late_orders": result.metrics["late_orders"],
        "weighted_tardiness_hours": result.metrics["weighted_tardiness_hours"],
        "avg_wip_age_hours": result.metrics["avg_wip_age_hours"],
        "makespan_hours": result.metrics["makespan_hours"],
        "operations": len(result.operations),
        "validation_passed": receipt["passed"],
        "validator_operations_checked": receipt["operations_checked"],
    }


def run(counts: Iterable[int], seconds: float) -> dict:
    parts, resources = _factory()
    runs = []
    for count in counts:
        orders = _orders(count, list(parts.values()), resources)
        started = perf_counter()
        baseline = baseline_schedule(orders, resources, parts)
        baseline_elapsed = perf_counter() - started
        entry = {
            "orders": count,
            "resources": len(resources),
            "scenario": "mixed SKUs, alloys, priorities and due dates; every tenth order is already 24 hours overdue",
            "fifo_reference": _measure(baseline, orders, parts, resources, baseline_elapsed),
            "objectives": {},
        }
        for profile in OBJECTIVE_WEIGHTS:
            started = perf_counter()
            result = solve(
                orders, resources, parts, time_limit_seconds=seconds,
                objective_profile=profile, deterministic=True,
            )
            measurement = _measure(result, orders, parts, resources, perf_counter() - started)
            measurement["late_order_delta_vs_fifo"] = measurement["late_orders"] - entry["fifo_reference"]["late_orders"]
            measurement["weighted_delay_delta_vs_fifo"] = round(
                measurement["weighted_tardiness_hours"] - entry["fifo_reference"]["weighted_tardiness_hours"], 2,
            )
            entry["objectives"][profile] = measurement
        runs.append(entry)
    return {
        "report_version": 1,
        "dataset_type": "generated synthetic stress test",
        "seed": SEED,
        "time_limit_seconds_per_objective": seconds,
        "factory_resources": len(resources),
        "solver_version": _ortools_version(),
        "validation": "Every returned result was independently checked against factory routes, qualifications, durations, capacity and resource conflicts.",
        "runs": runs,
    }


def _ortools_version() -> str:
    try:
        return version("ortools")
    except PackageNotFoundError:
        return "not installed"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", default="100,300,1000", help="Comma-separated order counts")
    parser.add_argument("--time-limit-seconds", type=float, default=5.0)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    try:
        counts = [int(value.strip()) for value in args.orders.split(",")]
    except ValueError:
        parser.error("--orders must be comma-separated positive integers")
    if not counts or any(value < 1 or value > 2000 for value in counts) or len(set(counts)) != len(counts):
        parser.error("order counts must be unique integers from 1 to 2000")
    if not 0.5 <= args.time_limit_seconds <= 60:
        parser.error("--time-limit-seconds must be between 0.5 and 60")
    rendered = json.dumps(run(counts, args.time_limit_seconds), indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
