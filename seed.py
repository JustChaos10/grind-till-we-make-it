"""Deterministic, idempotent synthetic MIM factory datasets.

Every record is synthetic. Plant names are neutral labels and must never be
replaced with a real customer's site names.

Two profiles exist:

* ``standard``: 150 orders, used by the test suite and the legacy demo.
* ``compact``: the founder-demo profile described in ``make_compact_work_orders``.
"""

from __future__ import annotations

import asyncio
import os
import random
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete

from database import SessionLocal, init_db
from domain import ALLOYS, DEFAULT_STAGES, DISCRETE_STAGES, SEGMENTS, default_route
from models import (
    FactoryMasterChange, FactorySnapshot, Part, PlanDecision, ProductionEvent, PublishedSchedule,
    QualityInspection, QualityRelease, Resource, ResourceUtilizationWindow,
    ScheduleDispatch, ScheduleExecutionEvent, ScheduleLifecycleEvent, ScheduleVersion,
    ScheduledOperation, SolveRequest,
    StageQueueVisit, WorkOrder, WorkOrderLotSplit, WorkOrderTransferChange,
)

SEED = 20261118
COMPACT_SEED = 20261203
PLANT_A = "Plant-A"
PLANT_B = "Plant-B"
SEED_PROFILES = ("standard", "compact")
RECIPES = {
    "MIM-17-4PH": "R-17-4PH-H900",
    "MIM-316L": "R-316L-VAC",
    "MIM-4605": "R-4605-CARB",
    "Ti-6Al-4V": "R-TI64-HIP",
}


def make_resources() -> list[Resource]:
    all_alloys = list(ALLOYS)
    resources: list[Resource] = []
    definitions = [
        (PLANT_A, "Molding", [("M-1", all_alloys), ("M-2", all_alloys)]),
        (PLANT_B, "Molding", [("M-3", all_alloys), ("M-4", all_alloys)]),
        (PLANT_A, "Debinding", [("D-1", all_alloys), ("D-2", all_alloys)]),
        (PLANT_B, "Debinding", [("D-3", all_alloys)]),
        (PLANT_A, "Sintering", [("F-1", ["MIM-17-4PH", "MIM-316L"]), ("F-2", ["MIM-17-4PH", "MIM-316L"])]),
        (PLANT_B, "Sintering", [("F-3", ["MIM-4605", "Ti-6Al-4V"]), ("F-4", ["MIM-4605", "Ti-6Al-4V"])]),
        (PLANT_A, "CNC Machining", [("CNC-1", all_alloys), ("CNC-2", all_alloys)]),
        (PLANT_B, "CNC Machining", [("CNC-3", all_alloys), ("CNC-4", all_alloys)]),
        (PLANT_A, "Finishing", [("FIN-1", all_alloys), ("FIN-2", all_alloys)]),
        (PLANT_B, "Finishing", [("FIN-3", all_alloys)]),
    ]
    for plant, stage, entries in definitions:
        for name, alloys in entries:
            if stage == "Sintering":
                recipes = [RECIPES[item] for item in alloys]
                capacity = 360 if plant == PLANT_A else 300
                setup = 0
            elif stage == "CNC Machining":
                recipes = []
                capacity = 1
                setup = {"CNC-1": 100, "CNC-2": 125, "CNC-3": 145, "CNC-4": 110}[name]
            elif stage == "Debinding":
                recipes = []
                capacity = {"D-1": 240, "D-2": 220, "D-3": 200}[name]
                setup = 15
            else:
                recipes = []
                capacity = 1
                setup = 10 if stage == "Molding" else 25
            resources.append(Resource(
                id=name,
                name=name,
                plant=plant,
                stage=stage,
                capacity_units=capacity,
                alloy_compatibility=alloys,
                recipe_compatibility=recipes,
                setup_changeover_mins=setup,
                status="ACTIVE",
            ))
    assert len(resources) == 18
    return resources


def make_parts(rng: random.Random) -> list[Part]:
    parts: list[Part] = []
    per_unit_cycles = {
        "Molding": (1.0, 2.8),
        "CNC Machining": (2.0, 5.0),
        "Finishing": (0.7, 2.2),
    }
    batch_cycles = {
        "Debinding": (300, 510),
        "Sintering": (390, 720),
    }
    for i in range(50):
        alloy = ALLOYS[i % len(ALLOYS)]
        segment = SEGMENTS[(i * 3 + i // 4) % len(SEGMENTS)]
        machining = not (segment == "ECM" and i % 4 == 0)
        cycles = {
            stage: round(rng.uniform(*per_unit_cycles[stage]), 2)
            for stage in ("Molding", "CNC Machining", "Finishing")
        }
        cycles.update({stage: rng.randint(*batch_cycles[stage]) for stage in batch_cycles})
        parts.append(Part(
            id=f"part-{i + 1:03d}",
            sku_code=f"IF-{segment[:3].upper()}-{i + 1:03d}",
            name=f"{segment} precision component {i + 1:02d}",
            segment=segment,
            alloy_family=alloy,
            sintering_recipe_id=RECIPES[alloy],
            cycle_times_mins=cycles,
            requires_machining=machining,
        ))
    return parts


def make_work_orders(parts: list[Part], rng: random.Random, resources: list[Resource] | None = None) -> list[WorkOrder]:
    stage_weights = [0.34, 0.20, 0.19, 0.18, 0.09]
    orders: list[WorkOrder] = []
    for i in range(150):
        part = parts[rng.randrange(len(parts))]
        current_stage = rng.choices(DEFAULT_STAGES, weights=stage_weights, k=1)[0]
        priority = rng.choices([1, 2, 3, 4, 5], weights=[0.08, 0.14, 0.38, 0.27, 0.13], k=1)[0]
        due = rng.randint(40, 210)
        if part.segment in ("Aerospace", "Medical") and priority >= 4:
            due = rng.randint(28, 105)
        age = round(rng.uniform(0, 62), 1)
        status = "LATE_RISK" if due < 72 or (age > 42 and priority >= 4) else "QUEUED"
        plant = None
        if resources is not None:
            compatible_furnace = next(
                resource for resource in resources
                if resource.stage == "Sintering"
                and part.alloy_family in (resource.alloy_compatibility or [])
                and (not resource.recipe_compatibility or part.sintering_recipe_id in resource.recipe_compatibility)
            )
            plant = compatible_furnace.plant
        orders.append(WorkOrder(
            id=f"wo-{i + 1:04d}",
            wo_number=f"WO-26-{i + 1:04d}",
            part_id=part.id,
            plant=plant,
            quantity=rng.randint(18, 75),
            due_date_hours=float(due),
            priority=priority,
            current_stage=current_stage,
            status=status,
            wip_age_hours=age,
        ))
    return orders


COMPACT_ORDER_COUNT = 40
COMPACT_FLOW_FACTOR = (2.5, 7.0)
COMPACT_CLOSURES = {"F-2": [[48.0, 60.0]], "CNC-3": [[24.0, 32.0]]}
COMPACT_HOLD_INDEXES = (4, 11, 19)


def _remaining_work_hours(part: Part, quantity: int, route: tuple[str, ...], current_stage: str) -> float:
    hours = 0.0
    for stage in route[route.index(current_stage):]:
        cycle = float(part.cycle_times_mins[stage])
        hours += (cycle * quantity if stage in DISCRETE_STAGES else cycle) / 60
    return hours


def make_compact_resources() -> list[Resource]:
    """The standard 18-resource layout with two planned maintenance closures."""
    resources = make_resources()
    for resource in resources:
        resource.blackout_windows = [list(window) for window in COMPACT_CLOSURES.get(resource.id, [])]
    return resources


def make_compact_work_orders(parts: list[Part], rng: random.Random, resources: list[Resource]) -> list[WorkOrder]:
    """Founder-demo orders. All values are illustrative and come from no plant.

    Size: ``COMPACT_ORDER_COUNT`` is the largest multiple of ten for which the
    exact CP-SAT model still returned a schedule with half of its 1.8 s search
    limit on the development machine (measured 2026-12-03: 40 did, 50 fell back
    to the heuristic). The rule keeps the demo on the exact solver, which packs
    furnace batches, on a slower presentation laptop. It was not chosen by
    comparing lateness results.

    Due dates: remaining route work content multiplied by a flow factor drawn
    uniformly from ``COMPACT_FLOW_FACTOR``. Three orders are quality holds, one
    order is locked to its molding press for in-progress work, and one order
    moves to the other plant for CNC machining.
    """
    furnaces = [resource for resource in resources if resource.stage == "Sintering"]
    orders: list[WorkOrder] = []
    for index in range(COMPACT_ORDER_COUNT):
        part = parts[rng.randrange(len(parts))]
        plant = next(resource.plant for resource in furnaces if part.alloy_family in resource.alloy_compatibility)
        route = default_route(part.requires_machining)
        stage = rng.choices(DEFAULT_STAGES, weights=[0.5, 0.15, 0.15, 0.1, 0.1])[0]
        if stage not in route:
            stage = route[0]
        quantity = rng.randint(18, 75)
        priority = rng.choices([1, 2, 3, 4, 5], weights=[0.08, 0.14, 0.38, 0.27, 0.13])[0]
        due = round(_remaining_work_hours(part, quantity, route, stage) * rng.uniform(*COMPACT_FLOW_FACTOR), 1)
        orders.append(WorkOrder(
            id=f"wo-{index + 1:04d}",
            wo_number=f"WO-DEMO-{index + 1:03d}",
            part_id=part.id,
            plant=plant,
            quantity=quantity,
            due_date_hours=due,
            priority=priority,
            current_stage=stage,
            status="QUEUED",
            wip_age_hours=round(rng.uniform(0, 48), 1),
            locked_until_hour=0.0,
        ))
    for index in COMPACT_HOLD_INDEXES:
        orders[index].status = "QUALITY_HOLD"
        # Within the order's own work-in-progress age, so the two never contradict each other.
        orders[index].quality_hold_since = datetime.now(timezone.utc) - timedelta(
            hours=round(orders[index].wip_age_hours / 2, 1),
        )
    parts_by_id = {part.id: part for part in parts}
    locked = next(order for order in orders if order.status == "QUEUED" and order.current_stage == "Molding")
    locked.locked_resource_id = next(
        resource.id for resource in resources if resource.stage == "Molding" and resource.plant == locked.plant
    )
    locked.locked_until_hour = 3.0
    locked.status = "IN_PROGRESS"
    moved = next(
        order for order in orders
        if order.status == "QUEUED" and order.current_stage == "Molding" and order.plant == PLANT_A
        and order.locked_resource_id is None and parts_by_id[order.part_id].requires_machining
    )
    moved.stage_transfers = {"CNC Machining": {"plant": PLANT_B, "hours": 2.0}}
    return orders


async def seed_database(*, only_safe: bool = False, profile: str = "standard") -> dict[str, int] | None:
    if os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError("Demo seeding is disabled in production")
    if profile not in SEED_PROFILES:
        raise ValueError(f"Unknown seed profile {profile}")

    from factory_import import ImportBatch, dataset_metadata, finish_batch, lock_factory

    await init_db()
    async with SessionLocal() as session:
        await lock_factory(session, write=True)
        if only_safe and not (await dataset_metadata(session))["seed_safe"]:
            return None
        for model in (
            SolveRequest, PlanDecision, ProductionEvent, ScheduleExecutionEvent, ScheduleDispatch, ScheduledOperation,
            ScheduleLifecycleEvent,
            ScheduleVersion, FactorySnapshot,
            StageQueueVisit, ResourceUtilizationWindow, QualityInspection, QualityRelease,
            WorkOrderLotSplit, WorkOrderTransferChange, FactoryMasterChange, PublishedSchedule,
            WorkOrder, Part, Resource, ImportBatch,
        ):
            await session.execute(delete(model))
        if profile == "compact":
            rng = random.Random(COMPACT_SEED)
            parts = make_parts(rng)
            resources = make_compact_resources()
            orders = make_compact_work_orders(parts, rng, resources)
        else:
            rng = random.Random(SEED)
            resources = make_resources()
            parts = make_parts(rng)
            orders = make_work_orders(parts, rng, resources)
        session.add_all(resources + parts + orders)
        # The marker ID carries the profile; dataset metadata reads it back.
        marker = ImportBatch(
            id=f"demo-{profile}-{uuid.uuid4()}", source="demo_seed", received_at=datetime.now(timezone.utc),
        )
        finish_batch(session, marker, len(orders), 0, 0, [])
        await session.commit()
    return {"resources": len(resources), "parts": len(parts), "work_orders": len(orders)}


if __name__ == "__main__":
    print(asyncio.run(seed_database()))
