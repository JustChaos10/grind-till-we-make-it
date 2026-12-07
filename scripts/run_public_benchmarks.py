"""Run IndoFlow against public manufacturing and scheduling datasets.

The adapters preserve source observations and list every modeling assumption in
the JSON report. They are benchmarks, not predictions about any customer's plant.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from importlib.metadata import PackageNotFoundError, version
import json
import statistics
import subprocess
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

INJECTION_SOURCE = "https://data.mendeley.com/datasets/gtnb4j7bfx/1"
INJECTION_SHA256 = "b231af5d49c0a258b5625d6e2ab2c324c233017c5c010e326a3ca485387ecc9f"
TEXTILE_SOURCE = "https://zenodo.org/records/15487235"
TEXTILE_ARCHIVE_MD5 = "64008b541a8207b2ad04d985bfc6d7aa"
TEXTILE_INSTANCE = "Dataset/Data_i100_f5_k10"
OBJECTIVES = ("balanced", "due_dates", "earlier_completion", "on_time_delivery")


def _verify(path: Path, expected: str, algorithm: str) -> str:
    digest = hashlib.new(algorithm, path.read_bytes()).hexdigest()
    if digest != expected:
        raise ValueError(f"{path.name} checksum mismatch: expected {expected}, got {digest}")
    return digest


def _validate_result(result, orders, parts, resources) -> dict:
    from validator import validate_schedule_rows

    receipt = validate_schedule_rows(result.operations, orders, list(parts.values()), resources)
    return receipt.as_dict()


def _summary(result, orders, parts, resources) -> dict:
    receipt = _validate_result(result, orders, parts, resources)
    return {
        "mode": result.mode,
        "solver_status": result.metrics.get("solver_status"),
        "late_orders": result.metrics["late_orders"],
        "weighted_tardiness_hours": result.metrics["weighted_tardiness_hours"],
        "makespan_hours": result.metrics["makespan_hours"],
        "avg_wip_age_hours": result.metrics["avg_wip_age_hours"],
        "objective_value": result.metrics.get("objective_value"),
        "operations": len(result.operations),
        "validation": {
            "passed": receipt["passed"],
            "operations_checked": receipt["operations_checked"],
            "orders_checked": receipt["orders_checked"],
            "rule_families_checked": [
                family["id"] for family in receipt["rule_families"] if family["checked"]
            ],
        },
    }


def _compare(orders, parts, resources, seconds: float) -> dict:
    from baseline import schedule as fifo
    from solver import solve

    reference = fifo(orders, resources, parts)
    result = {
        "fifo_reference": _summary(reference, orders, parts, resources),
        "objectives": {},
    }
    for profile in OBJECTIVES:
        plan = solve(
            orders, resources, parts, time_limit_seconds=seconds, objective_profile=profile,
        )
        result["objectives"][profile] = _summary(plan, orders, parts, resources)
    return result


def _load_injection_dataset(path: Path, date: str, due_hours: float, seconds: float) -> dict:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("Install openpyxl to read the public Mendeley workbook: python -m pip install openpyxl") from exc

    from domain import OrderSpec
    from models import Part, Resource

    digest = _verify(path, INJECTION_SHA256, "sha256")
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    iterator = sheet.iter_rows(values_only=True)
    headers = [str(value).strip() if value is not None else "" for value in next(iterator)]
    positions = {name: index for index, name in enumerate(headers)}
    required = (
        "Fecha_registro", "Maquina", "Nombre_producto", "Producto_rechazados",
        "Produccion_total", "Cavidades_molde", "Tiempo_ciclo",
    )
    missing = sorted(set(required) - positions.keys())
    if missing:
        workbook.close()
        raise ValueError(f"Workbook is missing required columns: {', '.join(missing)}")

    injection_rows = []
    cycles_by_product: dict[str, list[float]] = {}
    machine_pairs: dict[str, set[str]] = {}
    for row in iterator:
        if not row or not row[positions["Maquina"]]:
            continue
        machine = str(row[positions["Maquina"]]).strip().upper()
        if not machine.startswith("I-"):
            continue
        try:
            day = row[positions["Fecha_registro"]].date().isoformat()
            product = str(row[positions["Nombre_producto"]]).strip()
            rejects = int(row[positions["Producto_rechazados"]] or 0)
            produced = int(row[positions["Produccion_total"]] or 0)
            cavities = float(row[positions["Cavidades_molde"]])
            cycle_seconds = float(row[positions["Tiempo_ciclo"]])
        except (AttributeError, TypeError, ValueError):
            continue
        if not product or produced <= 0 or cavities <= 0 or cycle_seconds <= 0 or rejects < 0:
            continue
        product_id = "P-" + hashlib.sha256(product.encode("utf-8")).hexdigest()[:16]
        cycles_by_product.setdefault(product_id, []).append(cycle_seconds / cavities / 60.0)
        machine_pairs.setdefault(product_id, set()).add(machine)
        injection_rows.append((day, machine, product_id, product, produced, rejects))
    workbook.close()

    selected = [row for row in injection_rows if row[0] == date]
    if not selected:
        available = sorted({row[0] for row in injection_rows})
        raise ValueError(f"No valid injection orders on {date}; available range is {available[0]} to {available[-1]}")

    selected_products = {row[2] for row in selected}
    parts = {
        product_id: Part(
            id=product_id,
            sku_code=product_id,
            name=next(row[3] for row in selected if row[2] == product_id)[:160],
            segment="Public plastic injection benchmark",
            alloy_family=product_id,
            sintering_recipe_id="NOT-USED",
            cycle_times_mins={"Molding": statistics.median(cycles_by_product[product_id])},
            requires_machining=False,
            process_route=["Molding"],
        )
        for product_id in sorted(selected_products)
    }
    machines = sorted({row[1] for row in injection_rows})
    resources = [
        Resource(
            id=f"INJ-{machine}",
            name=f"Public injection machine {machine}",
            plant="Public-Injection",
            stage="Molding",
            capacity_units=1,
            alloy_compatibility=sorted(
                product_id for product_id, eligible in machine_pairs.items() if machine in eligible
            ),
            recipe_compatibility=[],
            setup_changeover_mins=0,
            blackout_windows=[],
            status="ACTIVE",
        )
        for machine in machines
    ]
    orders = [
        OrderSpec(
            id=f"PUBLIC-INJ-{index:04d}",
            wo_number=f"PUBLIC-INJ-{index:04d}",
            part_id=product_id,
            quantity=produced,
            due_date_hours=due_hours,
            priority=3,
            current_stage="Molding",
            wip_age_hours=0,
            plant="Public-Injection",
        )
        for index, (_day, _machine, product_id, _name, produced, _rejects) in enumerate(selected, 1)
    ]
    compared = _compare(orders, parts, resources, seconds)
    total_units = sum(row[4] for row in selected)
    rejected_units = sum(row[5] for row in selected)
    return {
        "dataset": "Industrial plastic injection molding production orders",
        "source": INJECTION_SOURCE,
        "license": "CC BY 4.0; cite the dataset creator",
        "file_sha256": digest,
        "observed": {
            "cohort_date": date,
            "valid_injection_rows_in_source": len(injection_rows),
            "historical_products": len(cycles_by_product),
            "historical_injection_machines": len(machines),
            "cohort_orders": len(orders),
            "cohort_units": total_units,
            "cohort_rejects": rejected_units,
            "cohort_reject_rate_pct": round(100 * rejected_units / max(total_units, 1), 3),
        },
        "model_scope": "Molding only; this dataset is plastic injection molding, not metal injection molding.",
        "assumptions": [
            "All selected-day orders are available at model hour zero.",
            f"Every order is assigned the scenario due date {due_hours:g} hours after model hour zero; source due dates are absent.",
            "Priority is fixed at 3 because customer priority is absent.",
            "Molding cycle time is the historical median seconds-per-cavity for that product.",
            "Machine eligibility is inferred from observed product-machine pairs.",
            "No physical mold ID, setup duration, shift calendar, outage, or downstream route is inferred.",
            "Reject counts are reported as source observations but are not used to alter scheduled quantities.",
        ],
        "comparison": compared,
    }


def _textile_file(archive: Path, filename: str) -> list[dict[str, str]]:
    member = f"{TEXTILE_INSTANCE}/{filename}.csv"
    content = subprocess.run(
        ["tar.exe", "-xOf", str(archive), member],
        check=True,
        capture_output=True,
        encoding="utf-8-sig",
    ).stdout
    return list(csv.DictReader(content.splitlines()))


def _load_textile_dataset(path: Path, seconds: float) -> dict:
    from domain import OrderSpec
    from models import Part, Resource

    digest = _verify(path, TEXTILE_ARCHIVE_MD5, "md5")
    families = _textile_file(path, "families")
    machines = _textile_file(path, "machine_capacity")
    jobs = _textile_file(path, "jobs")
    setups = _textile_file(path, "setup")
    if (len(jobs), len(families), len(machines), len(setups)) != (100, 5, 10, 25):
        raise ValueError("Unexpected public textile instance shape; expected 100 jobs, 5 families, 10 machines, 25 setup pairs")
    # IndoFlow uses one fixed family-change setup per resource. Using the maximum
    # observed pair setup is conservative; it is not the dataset's exact matrix.
    setup_minutes = max(float(row["setup_value"]) for row in setups)
    parts_by_family = {
        row["family_id"]: Part(
            id=f"TEXTILE-F{row['family_id']}",
            sku_code=f"TEXTILE-F{row['family_id']}",
            name=f"Public textile family {row['family_id']}",
            segment="Public textile scheduling benchmark",
            alloy_family="PUBLIC-TEXTILE",
            sintering_recipe_id="NOT-USED",
            cycle_times_mins={"Finishing": float(row["processing_time"])},
            requires_machining=False,
            process_route=["Finishing"],
        )
        for row in families
    }
    parts = {part.id: part for part in parts_by_family.values()}
    resources = [
        Resource(
            id=f"TEXTILE-M{row['machine_id']}",
            name=f"Public textile machine {row['machine_id']}",
            plant="Public-Textile",
            stage="Finishing",
            capacity_units=int(row["capacity"]),
            alloy_compatibility=["PUBLIC-TEXTILE"],
            recipe_compatibility=[],
            setup_changeover_mins=int(setup_minutes),
            blackout_windows=[],
            status="ACTIVE",
        )
        for row in machines
    ]
    orders = [
        OrderSpec(
            id=f"TEXTILE-J{row['job_id']}",
            wo_number=f"TEXTILE-J{row['job_id']}",
            part_id=parts_by_family[row["family"]].id,
            quantity=1,
            due_date_hours=float(row["due_date"]) / 60.0,
            priority=1,
            current_stage="Finishing",
            wip_age_hours=0,
            plant="Public-Textile",
        )
        for row in jobs
    ]
    return {
        "dataset": "Real industrial textile scheduling instance (adapted one-stage model)",
        "source": TEXTILE_SOURCE,
        "file_md5": digest,
        "observed": {"jobs": len(orders), "families": len(parts), "machines": len(resources)},
        "model_scope": "One-stage Finishing schedule; not MIM.",
        "assumptions": [
            "The source processing times and due-date numbers are converted from minutes to model hours.",
            "The source weight field is not interpreted as production quantity; each job is one scheduling unit.",
            f"Family-change setup is set to {setup_minutes:g} minutes for every change, the maximum observed family-pair value, because this model supports one setup value per machine rather than the source's direction-specific matrix.",
            "No shifts, outages, or other manufacturing stages are added.",
        ],
        "comparison": _compare(orders, parts, resources, seconds),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--injection-xlsx", type=Path, help="Mendeley Data workbook; do not commit the raw file")
    parser.add_argument("--injection-date", default="2023-11-30")
    parser.add_argument("--injection-due-hours", type=float, default=24.0)
    parser.add_argument("--textile-rar", type=Path, help="Zenodo Dataset.rar; do not commit the raw archive")
    parser.add_argument("--time-limit-seconds", type=float, default=3.0)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    if args.injection_xlsx is None and args.textile_rar is None:
        parser.error("provide --injection-xlsx and/or --textile-rar")
    if not 0.1 <= args.time_limit_seconds <= 60:
        parser.error("--time-limit-seconds must be between 0.1 and 60")
    report = {
        "report_version": 1,
        "benchmark_command": "scripts/run_public_benchmarks.py",
        "time_limit_seconds_per_objective": args.time_limit_seconds,
        "environment": {"python": sys.version.split()[0]},
        "benchmarks": [],
    }
    try:
        report["environment"]["ortools"] = version("ortools")
    except PackageNotFoundError:
        report["environment"]["ortools"] = "not installed"
    if args.injection_xlsx:
        report["benchmarks"].append(_load_injection_dataset(
            args.injection_xlsx, args.injection_date, args.injection_due_hours, args.time_limit_seconds,
        ))
    if args.textile_rar:
        report["benchmarks"].append(_load_textile_dataset(args.textile_rar, args.time_limit_seconds))
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
