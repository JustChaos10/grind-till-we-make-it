"""Plan dock and fleet capacity around fixed manufacturing operations."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from typing import Annotated

from ortools.sat.python import cp_model
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from domain import PlanningGrid
from plant_transfers import MAX_HANDLING_MINUTES

MAX_TRIPS = 500
PlantName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Capacity = Annotated[int, Field(ge=1, le=100)]
HandlingMinutes = Annotated[int, Field(ge=1, le=MAX_HANDLING_MINUTES)]
PositioningMinutes = Annotated[int, Field(ge=0, le=1440)]


class Closure(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def validate_range(self):
        if self.end <= self.start:
            raise ValueError("A transport closure must end after it starts")
        return self


class Dock(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plant: PlantName
    slots: Capacity
    closures: list[Closure] = Field(default_factory=list, max_length=100)


class Lane(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    origin: PlantName
    destination: PlantName
    vehicles: Capacity | None = None
    fleet: PlantName | None = None
    positioning_minutes: PositioningMinutes | None = None
    return_minutes: PositioningMinutes | None = None
    loading_minutes: HandlingMinutes
    unloading_minutes: HandlingMinutes
    closures: list[Closure] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_allocation(self):
        if self.fleet is None and self.vehicles is not None:
            if self.positioning_minutes is None and self.return_minutes is None:
                return self
        elif self.fleet is not None and self.vehicles is None:
            if self.positioning_minutes is not None and self.return_minutes is not None and not self.closures:
                return self
        raise ValueError("Use dedicated vehicles or a shared fleet. Put shared vehicle closures on the fleet.")


class Fleet(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: PlantName
    home_plant: PlantName
    vehicles: Capacity
    closures: list[Closure] = Field(default_factory=list, max_length=100)


class CapacityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    docks: list[Dock] = Field(min_length=2, max_length=100)
    lanes: list[Lane] = Field(min_length=1, max_length=256)
    fleets: list[Fleet] = Field(default_factory=list, max_length=100)


@dataclass(frozen=True)
class TransportCapacity:
    docks: dict[str, Dock]
    lanes: dict[tuple[str, str], Lane]
    fleets: dict[str, Fleet]


def configured_transport_capacity() -> TransportCapacity | None:
    raw = os.getenv("INDOFLOW_TRANSPORT_CAPACITY", "").strip()
    if not raw:
        return None
    try:
        config = CapacityConfig.model_validate_json(raw)
    except (ValidationError, ValueError) as exc:
        raise ValueError("INDOFLOW_TRANSPORT_CAPACITY requires valid docks, lanes, and fleets") from exc
    docks = {dock.plant.casefold(): dock for dock in config.docks}
    lanes = {(lane.origin.casefold(), lane.destination.casefold()): lane for lane in config.lanes}
    if len(docks) != len(config.docks) or len(lanes) != len(config.lanes):
        raise ValueError("Transport capacity requires unique dock plants and directional lanes")
    if any(origin == destination or origin not in docks or destination not in docks
           for origin, destination in lanes):
        raise ValueError("Each transport lane requires docks at two different plants")
    fleets = {fleet.name.casefold(): fleet for fleet in config.fleets}
    if len(fleets) != len(config.fleets):
        raise ValueError("Transport capacity requires unique fleet names")
    for lane in lanes.values():
        if lane.fleet is None:
            continue
        fleet = fleets.get(lane.fleet.casefold())
        if fleet is None:
            raise ValueError(f"Transport lane references unknown fleet {lane.fleet}")
        home = fleet.home_plant.casefold()
        if (lane.positioning_minutes == 0) != (home == lane.origin.casefold()) or (
            (lane.return_minutes == 0) != (home == lane.destination.casefold())
        ):
            raise ValueError("Shared fleet travel must be positive away from the depot and zero at the depot")
    return TransportCapacity(docks, lanes, fleets)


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
    loading_minutes: int = 0
    unloading_minutes: int = 0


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
        # The first operation has a move only while the lot still waits at the order's plant.
        origins = [(order.plant, 0.0), *((plant_by_resource.get(row.resource_id), row.end_hour) for row in route)]
        for (origin, available), following in zip(origins, route):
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
                grid.hours_to_ticks(available), grid.blackout_start_tick(following.start_hour),
                grid.hours_to_ticks(transfer["hours"]),
                transfer.get("loading_minutes", 0), transfer.get("unloading_minutes", 0),
            ))
            if len(trips) > MAX_TRIPS:
                raise ValueError(f"Transport preview supports up to {MAX_TRIPS} transfers per schedule")
    return sorted(trips, key=lambda trip: (trip.due, trip.order_id, trip.stage))


def closure_ticks(closures: list[Closure], origin: datetime | None, grid: PlanningGrid, horizon: int):
    if origin is None:
        return []
    step = timedelta(minutes=grid.step_minutes)
    merged: list[tuple[int, int]] = []
    for closure in sorted(closures, key=lambda item: item.start):
        start = max(0, (closure.start - origin) // step)
        end = min(horizon, -((origin - closure.end) // step))
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            previous_start, previous_end = merged[-1]
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return merged


def add_transport_capacity(model, intervals, slots, closures, origin, grid, horizon):
    unavailable = [model.new_fixed_size_interval_var(start, end - start, "closure")
                   for start, end in closure_ticks(closures, origin, grid, horizon)]
    model.add_cumulative(intervals + unavailable, [1] * len(intervals) + [slots] * len(unavailable), slots)


class TransportLedger:
    """Book trips one at a time, each at its earliest feasible start.

    Uses the same rules as ``plan_capacity``: a trip holds a vehicle from positioning
    to return, a dock slot at the origin while loading and one at the destination while
    unloading, and closures block a pool or dock completely. A plan built through the
    ledger therefore passes the independent capacity check.
    """

    def __init__(self, capacity: TransportCapacity, grid: PlanningGrid, origin: datetime | None, horizon: int):
        if origin is not None:
            if origin.utcoffset() is None:
                raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")
            origin = origin.astimezone(timezone.utc)
        self.capacity, self.grid, self.origin, self.horizon = capacity, grid, origin, horizon
        self.busy: dict[tuple, list[tuple[int, int]]] = defaultdict(list)
        self.trips = 0

    def check(self, origin_plant: str, destination_plant: str) -> None:
        """Raise ValueError when a move cannot be booked, before any trip is placed."""
        lane_key = (origin_plant.casefold(), destination_plant.casefold())
        lane = self.capacity.lanes.get(lane_key)
        if lane is None:
            raise ValueError(f"Configure transport capacity for {origin_plant} to {destination_plant}")
        pool = self.capacity.fleets[lane.fleet.casefold()] if lane.fleet is not None else lane
        if self.origin is None and (pool.closures or any(self.capacity.docks[key].closures for key in lane_key)):
            raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")

    def _closed(self, closures) -> list[tuple[int, int]]:
        return closure_ticks(closures, self.origin, self.grid, self.horizon)

    @staticmethod
    def _fits(busy, closed, start: int, end: int, limit: int) -> bool:
        if any(a < end and b > start for a, b in closed):
            return False
        overlapping = [(a, b) for a, b in busy if a < end and b > start]
        if len(overlapping) < limit:
            return True
        events = sorted([(max(a, start), 1) for a, _ in overlapping] + [(min(b, end), -1) for _, b in overlapping],
                        key=lambda item: (item[0], item[1]))
        load = 0
        for _, change in events:
            load += change
            if load >= limit:
                return False
        return True

    def reserve(self, origin_plant: str, destination_plant: str, ready: int, transit: int,
                loading_minutes: int = 0, unloading_minutes: int = 0) -> int:
        """Book the earliest trip leaving at or after ``ready``; return when unloading ends."""
        self.check(origin_plant, destination_plant)
        lane_key = (origin_plant.casefold(), destination_plant.casefold())
        lane = self.capacity.lanes[lane_key]
        fleet = self.capacity.fleets[lane.fleet.casefold()] if lane.fleet is not None else None
        pool = fleet or lane
        vehicle_key = ("vehicles", fleet.name.casefold()) if fleet else ("vehicles", *lane_key)
        pickup_key, delivery_key = ("dock", lane_key[0]), ("dock", lane_key[1])
        positioning = self.grid.minutes_to_ticks(lane.positioning_minutes or 0)
        returning = self.grid.minutes_to_ticks(lane.return_minutes or 0)
        loading = self.grid.minutes_to_ticks(max(lane.loading_minutes, loading_minutes))
        unloading = self.grid.minutes_to_ticks(max(lane.unloading_minutes, unloading_minutes))
        duration = loading + transit + unloading
        closed = {
            vehicle_key: self._closed(pool.closures),
            pickup_key: self._closed(self.capacity.docks[lane_key[0]].closures),
            delivery_key: self._closed(self.capacity.docks[lane_key[1]].closures),
        }
        earliest = max(ready, positioning)
        # The earliest feasible start is the ready time or the moment some booking or closure ends.
        offsets = {vehicle_key: positioning, pickup_key: 0, delivery_key: -(loading + transit)}
        candidates = {earliest}
        for key, offset in offsets.items():
            candidates.update(end + offset for _, end in self.busy[key] + closed[key])
        for start in sorted(candidate for candidate in candidates if candidate >= earliest):
            windows = (
                (vehicle_key, start - positioning, start + duration + returning, pool.vehicles),
                (pickup_key, start, start + loading, self.capacity.docks[lane_key[0]].slots),
                (delivery_key, start + loading + transit, start + duration, self.capacity.docks[lane_key[1]].slots),
            )
            if all(self._fits(self.busy[key], closed[key], a, b, limit) for key, a, b, limit in windows):
                for key, a, b, _ in windows:
                    self.busy[key].append((a, b))
                self.trips += 1
                return start + duration
        raise ValueError(f"No transport slot from {origin_plant} to {destination_plant} within the planning horizon")


@dataclass(frozen=True)
class TransferLeg:
    """One cross-plant move inside a manufacturing model, between two stage variables."""
    order_number: str
    stage: str
    origin: str
    destination: str
    transit: int
    loading_minutes: int
    unloading_minutes: int
    previous_end: object  # 0 for a move to the order's current stage that is still pending
    next_start: object


def add_joint_transfers(model, legs: list[TransferLeg], capacity: TransportCapacity, grid: PlanningGrid,
                        origin: datetime | None, horizon: int) -> int:
    """Add each transfer as a trip that holds a vehicle and dock slots between its two stages.

    Uses the same lane, dock, fleet and closure rules as ``plan_capacity``, so a plan
    the manufacturing model returns also passes the release-time check. Raises
    ValueError when a lane is not configured or closures lack a model hour zero.
    """
    missing = sorted({(leg.origin, leg.destination) for leg in legs
                      if (leg.origin.casefold(), leg.destination.casefold()) not in capacity.lanes})
    if missing:
        raise ValueError("Configure transport capacity for " + ", ".join(f"{a} to {b}" for a, b in missing))
    if len(legs) > MAX_TRIPS:
        raise ValueError(f"Joint transport planning supports up to {MAX_TRIPS} transfers")
    if origin is not None:
        if origin.utcoffset() is None:
            raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")
        origin = origin.astimezone(timezone.utc)
    # Check every leg before adding anything, so a refusal leaves the model untouched.
    for leg in legs:
        lane_key = (leg.origin.casefold(), leg.destination.casefold())
        lane = capacity.lanes[lane_key]
        pool = capacity.fleets[lane.fleet.casefold()] if lane.fleet is not None else lane
        if origin is None and (pool.closures or any(capacity.docks[key].closures for key in lane_key)):
            raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")
    dock_intervals = defaultdict(list)
    vehicle_intervals = defaultdict(list)
    vehicle_pools = {}
    for index, leg in enumerate(legs):
        lane_key = (leg.origin.casefold(), leg.destination.casefold())
        lane = capacity.lanes[lane_key]
        fleet = capacity.fleets[lane.fleet.casefold()] if lane.fleet is not None else None
        pool = fleet or lane
        positioning = grid.minutes_to_ticks(lane.positioning_minutes or 0)
        returning = grid.minutes_to_ticks(lane.return_minutes or 0)
        loading = grid.minutes_to_ticks(max(lane.loading_minutes, leg.loading_minutes))
        unloading = grid.minutes_to_ticks(max(lane.unloading_minutes, leg.unloading_minutes))
        duration = loading + leg.transit + unloading
        start = model.new_int_var(positioning, horizon, f"trip_{index}")
        model.add(start >= leg.previous_end)
        model.add(start + duration <= leg.next_start)
        vehicle_key = ("shared", fleet.name.casefold()) if fleet else ("dedicated", *lane_key)
        vehicle_pools[vehicle_key] = pool
        vehicle_intervals[vehicle_key].append(model.new_fixed_size_interval_var(
            start - positioning, positioning + duration + returning, f"trip_vehicle_{index}",
        ))
        dock_intervals[lane_key[0]].append(model.new_fixed_size_interval_var(start, loading, f"trip_pickup_{index}"))
        dock_intervals[lane_key[1]].append(model.new_fixed_size_interval_var(
            start + loading + leg.transit, unloading, f"trip_delivery_{index}",
        ))
    closure_horizon = horizon + max((grid.minutes_to_ticks(lane.return_minutes or 0)
                                     for lane in capacity.lanes.values()), default=0)
    for key, intervals in dock_intervals.items():
        dock = capacity.docks[key]
        add_transport_capacity(model, intervals, dock.slots, dock.closures, origin, grid, closure_horizon)
    for key, intervals in vehicle_intervals.items():
        pool = vehicle_pools[key]
        add_transport_capacity(model, intervals, pool.vehicles, pool.closures, origin, grid, closure_horizon)
    return len(legs)


def plan_capacity(
    trips: list[Trip], capacity: TransportCapacity, grid: PlanningGrid, origin: datetime | None = None,
) -> dict:
    model = cp_model.CpModel()
    dock_intervals = defaultdict(list)
    vehicle_intervals = defaultdict(list)
    vehicle_pools = {}
    timings = []
    missing_lanes = sorted({(trip.origin, trip.destination) for trip in trips
                            if (trip.origin.casefold(), trip.destination.casefold()) not in capacity.lanes})
    if missing_lanes:
        missing = ", ".join(f"{pickup} to {destination}" for pickup, destination in missing_lanes)
        raise ValueError(f"Configure transport capacity for {missing}")
    if origin is not None:
        if origin.utcoffset() is None:
            raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")
        origin = origin.astimezone(timezone.utc)
    latest_return = 0
    for index, trip in enumerate(trips):
        lane_key = (trip.origin.casefold(), trip.destination.casefold())
        lane = capacity.lanes[lane_key]
        fleet = capacity.fleets[lane.fleet.casefold()] if lane.fleet is not None else None
        pool = fleet or lane
        if origin is None and (pool.closures or any(capacity.docks[key].closures for key in lane_key)):
            raise ValueError("Transport closures need a saved, time-zone-aware model hour zero")
        positioning = grid.minutes_to_ticks(lane.positioning_minutes or 0)
        returning = grid.minutes_to_ticks(lane.return_minutes or 0)
        loading = grid.minutes_to_ticks(max(lane.loading_minutes, trip.loading_minutes))
        unloading = grid.minutes_to_ticks(max(lane.unloading_minutes, trip.unloading_minutes))
        duration = loading + trip.transit + unloading
        earliest_load = max(trip.available, positioning)
        if trip.due - duration < earliest_load:
            return {"status": "infeasible", "trips": [],
                    "detail": f"{trip.order_number} has too little time before {trip.stage} for its transfer."}
        start = model.new_int_var(earliest_load, trip.due - duration, f"start_{index}")
        vehicle_key = ("shared", fleet.name.casefold()) if fleet else ("dedicated", *lane_key)
        vehicle_pools[vehicle_key] = pool
        latest_return = max(latest_return, trip.due + returning)
        vehicle_intervals[vehicle_key].append(model.new_fixed_size_interval_var(
            start - positioning, positioning + duration + returning, f"vehicle_{index}",
        ))
        dock_intervals[lane_key[0]].append(model.new_fixed_size_interval_var(start, loading, f"pickup_{index}"))
        dock_intervals[lane_key[1]].append(model.new_fixed_size_interval_var(
            start + loading + trip.transit, unloading, f"delivery_{index}",
        ))
        timings.append((trip, start, loading, unloading, fleet, positioning, returning))
    for key, intervals in dock_intervals.items():
        dock = capacity.docks[key]
        add_transport_capacity(model, intervals, dock.slots, dock.closures, origin, grid, latest_return)
    for key, intervals in vehicle_intervals.items():
        pool = vehicle_pools[key]
        add_transport_capacity(model, intervals, pool.vehicles, pool.closures, origin, grid, latest_return)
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
    for trip, start, loading, unloading, fleet, positioning, returning in timings:
        pickup = solver.value(start)
        departure = pickup + loading
        arrival = departure + trip.transit
        row = {
            "work_order_id": trip.order_id, "work_order_number": trip.order_number, "stage": trip.stage,
            "origin": trip.origin, "destination": trip.destination,
            "load_start_hour": grid.ticks_to_hours(pickup), "depart_hour": grid.ticks_to_hours(departure),
            "arrive_hour": grid.ticks_to_hours(arrival), "unload_end_hour": grid.ticks_to_hours(arrival + unloading),
        }
        if fleet:
            row["fleet"] = {
                "name": fleet.name, "home_plant": fleet.home_plant,
                "start_hour": grid.ticks_to_hours(pickup - positioning),
                "return_hour": grid.ticks_to_hours(arrival + unloading + returning),
            }
        result.append(row)
    return {"status": "feasible", "trips": result, "detail": None}
