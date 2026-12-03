"""Plan dock and fleet capacity around fixed manufacturing operations."""

from collections import defaultdict
from dataclasses import dataclass
import os
from typing import Annotated

from ortools.sat.python import cp_model
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from domain import PlanningGrid

MAX_TRIPS = 500
PlantName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Capacity = Annotated[int, Field(ge=1, le=100)]
HandlingMinutes = Annotated[int, Field(ge=1, le=720)]


class Dock(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plant: PlantName
    slots: Capacity


class Lane(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    origin: PlantName
    destination: PlantName
    vehicles: Capacity
    loading_minutes: HandlingMinutes
    unloading_minutes: HandlingMinutes


class CapacityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    docks: list[Dock] = Field(min_length=2, max_length=100)
    lanes: list[Lane] = Field(min_length=1, max_length=256)


def configured_transport_capacity():
    raw = os.getenv("INDOFLOW_TRANSPORT_CAPACITY", "").strip()
    if not raw:
        return None
    try:
        config = CapacityConfig.model_validate_json(raw)
    except (ValidationError, ValueError) as exc:
        raise ValueError("INDOFLOW_TRANSPORT_CAPACITY requires valid docks and lanes") from exc
    docks = {dock.plant.casefold(): dock.slots for dock in config.docks}
    lanes = {(lane.origin.casefold(), lane.destination.casefold()): lane for lane in config.lanes}
    if len(docks) != len(config.docks) or len(lanes) != len(config.lanes):
        raise ValueError("Transport capacity requires unique dock plants and directional lanes")
    if any(origin == destination or origin not in docks or destination not in docks
           for origin, destination in lanes):
        raise ValueError("Each transport lane requires docks at two different plants")
    return docks, lanes


@dataclass(frozen=True)
class Trip:
    order_id: str
    order_number: str
    stage: str
    origin: str
    destination: str
    available: int
    due: int
    transit: int


def scheduled_trips(operations, resources, orders, grid: PlanningGrid) -> list[Trip]:
    plant_by_resource = {resource.id: resource.plant for resource in resources}
    cross_plant_orders = {order.id: order for order in orders if order.stage_transfers}
    by_order = defaultdict(list)
    for operation in operations:
        if operation.work_order_id in cross_plant_orders:
            by_order[operation.work_order_id].append(operation)
    trips = []
    for order_id, route in by_order.items():
        order = cross_plant_orders[order_id]
        route.sort(key=lambda row: (row.start_hour, row.end_hour))
        for previous, following in zip(route, route[1:]):
            origin = plant_by_resource.get(previous.resource_id)
            destination = plant_by_resource.get(following.resource_id)
            if not origin or not destination:
                raise ValueError("A scheduled resource has no plant in the original snapshot")
            transfer = order.stage_transfers.get(following.stage)
            if origin == destination and not transfer:
                continue
            if not transfer or origin == destination or transfer["plant"] != destination:
                raise ValueError("A saved transfer does not match the scheduled plants")
            trips.append(Trip(
                order_id, order.wo_number, following.stage, origin, destination,
                grid.hours_to_ticks(previous.end_hour), grid.blackout_start_tick(following.start_hour),
                grid.hours_to_ticks(transfer["hours"]),
            ))
            if len(trips) > MAX_TRIPS:
                raise ValueError(f"Transport preview supports up to {MAX_TRIPS} transfers per schedule")
    return sorted(trips, key=lambda trip: (trip.due, trip.order_id, trip.stage))


def plan_capacity(trips: list[Trip], capacity, grid: PlanningGrid) -> dict:
    docks, lanes = capacity
    model = cp_model.CpModel()
    dock_intervals = defaultdict(list)
    lane_intervals = defaultdict(list)
    timings = []
    missing_lanes = sorted({(trip.origin, trip.destination) for trip in trips
                            if (trip.origin.casefold(), trip.destination.casefold()) not in lanes})
    if missing_lanes:
        missing = ", ".join(f"{origin} to {destination}" for origin, destination in missing_lanes)
        raise ValueError(f"Configure transport capacity for {missing}")
    for index, trip in enumerate(trips):
        lane_key = (trip.origin.casefold(), trip.destination.casefold())
        lane = lanes[lane_key]
        loading = grid.minutes_to_ticks(lane.loading_minutes)
        unloading = grid.minutes_to_ticks(lane.unloading_minutes)
        duration = loading + trip.transit + unloading
        if trip.due - duration < trip.available:
            return {"status": "infeasible", "trips": [],
                    "detail": f"{trip.order_number} has too little time before {trip.stage} for loading, transit, and unloading."}
        start = model.new_int_var(trip.available, trip.due - duration, f"start_{index}")
        lane_intervals[lane_key].append(model.new_fixed_size_interval_var(start, duration, f"vehicle_{index}"))
        dock_intervals[lane_key[0]].append(model.new_fixed_size_interval_var(start, loading, f"pickup_{index}"))
        dock_intervals[lane_key[1]].append(model.new_fixed_size_interval_var(
            start + loading + trip.transit, unloading, f"delivery_{index}",
        ))
        timings.append((trip, start, loading, unloading))
    for key, intervals in dock_intervals.items():
        model.add_cumulative(intervals, [1] * len(intervals), docks[key])
    for key, intervals in lane_intervals.items():
        model.add_cumulative(intervals, [1] * len(intervals), lanes[key].vehicles)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 3.0
    solver.parameters.num_search_workers = 1
    status = solver.solve(model)
    if status == cp_model.INFEASIBLE:
        return {"status": "infeasible", "trips": [], "detail": "The transfers cannot fit the available fleet and docks."}
    if status == cp_model.UNKNOWN:
        return {"status": "inconclusive", "trips": [], "detail": "The capacity check reached its time limit."}
    if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
        raise RuntimeError("The transport capacity model failed validation")
    result = []
    for trip, start, loading, unloading in timings:
        pickup = solver.value(start)
        departure = pickup + loading
        arrival = departure + trip.transit
        result.append({
            "work_order_id": trip.order_id, "work_order_number": trip.order_number, "stage": trip.stage,
            "origin": trip.origin, "destination": trip.destination,
            "load_start_hour": grid.ticks_to_hours(pickup), "depart_hour": grid.ticks_to_hours(departure),
            "arrive_hour": grid.ticks_to_hours(arrival), "unload_end_hour": grid.ticks_to_hours(arrival + unloading),
        })
    return {"status": "feasible", "trips": result, "detail": None}
