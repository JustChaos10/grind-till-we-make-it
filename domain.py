"""Shared scheduling constants and small domain helpers."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from heapq import heappop, heappush
from operator import itemgetter

DEFAULT_STAGES = ("Molding", "Debinding", "Sintering", "CNC Machining", "Finishing")
INSPECTION_STAGE = "Quality Inspection"
STAGES = (*DEFAULT_STAGES, INSPECTION_STAGE)
DISCRETE_STAGES = frozenset({"Molding", "CNC Machining", "Finishing", INSPECTION_STAGE})
SITE_STAGE_PREFIX = "Site: "
SEGMENTS = ("Aerospace", "Medical", "Automotive", "ECM")
ALLOYS = ("MIM-17-4PH", "MIM-316L", "MIM-4605", "Ti-6Al-4V")
TICKS_PER_HOUR = 4  # 15-minute calendar input resolution
MAX_PLANNING_HOURS = 1000
TERMINAL_ORDER_STATUSES = frozenset({"COMPLETED", "CANCELLED"})
UNSCHEDULABLE_ORDER_STATUSES = TERMINAL_ORDER_STATUSES | {"QUALITY_HOLD"}
ORDER_STATUSES = UNSCHEDULABLE_ORDER_STATUSES | {"QUEUED", "IN_PROGRESS", "LATE_RISK"}


def factory_code(value, maximum: int, known=()) -> str | None:
    """Normalize a factory identifier, preserving the established spelling of known codes."""
    if not isinstance(value, str) or len(value) > maximum or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        return None
    aliases = {code.casefold(): code for code in known}
    return aliases.get(value.casefold(), value.upper())


def stage_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.casefold().startswith("site:"):
        code = factory_code(value[5:].strip(), 32 - len(SITE_STAGE_PREFIX))
        return f"{SITE_STAGE_PREFIX}{code}" if code else None
    normalized = value.casefold().replace("_", " ")
    return next((stage for stage in STAGES if stage.casefold() == normalized), None)


def is_site_stage(stage: str) -> bool:
    return stage.startswith(SITE_STAGE_PREFIX) and stage_name(stage) == stage


def is_discrete_stage(stage: str) -> bool:
    return stage in DISCRETE_STAGES or is_site_stage(stage)


def validate_route(route: tuple[str, ...]) -> None:
    if not route or any(not stage or stage_name(stage) != stage for stage in route):
        raise ValueError("process_route must contain known manufacturing stages or Site: CODE stages")
    standard = tuple(stage for stage in route if stage in STAGES)
    if len(set(route)) != len(route) or tuple(sorted(standard, key=STAGES.index)) != standard:
        raise ValueError("process_route stages must be unique and standard stages must follow manufacturing order")


@dataclass(frozen=True)
class OrderSpec:
    id: str
    wo_number: str
    part_id: str
    quantity: int
    due_date_hours: float
    priority: int
    current_stage: str
    wip_age_hours: float
    status: str = "QUEUED"
    locked_resource_id: str | None = None
    locked_until_hour: float = 0.0
    plant: str | None = None
    stage_transfers: dict[str, dict] | None = None


@dataclass
class OperationResult:
    work_order_id: str
    resource_id: str
    stage: str
    start_hour: float
    end_hour: float
    batch_id: str | None = None
    is_late: bool = False
    delay_reason: str | None = None
    # Producers can identify distinct route operations that share a stage.
    operation_key: str | None = None


def stage_index(stage: str) -> int:
    try:
        return STAGES.index(stage)
    except ValueError as exc:
        raise ValueError(f"Unknown manufacturing stage: {stage}") from exc


def default_route(requires_machining: bool) -> tuple[str, ...]:
    return tuple(stage for stage in DEFAULT_STAGES if requires_machining or stage != "CNC Machining")


def route_for(order: OrderSpec, requires_machining: bool, process_route=None) -> tuple[str, ...]:
    """Resolve a part's ordered route and return the remaining stages.

    An explicit route supports application-specific operations. Existing
    records retain the legacy route implied by ``requires_machining``.
    """
    if process_route is None:
        route = default_route(requires_machining)
    else:
        route = tuple(process_route)
        validate_route(route)
    if order.current_stage not in route:
        raise ValueError(
            f"Current stage {order.current_stage} is not present in the part's process route"
        )
    return route[route.index(order.current_stage):]


def merge_windows(windows) -> list[tuple[int, int]]:
    """Join overlapping or touching (start, end) windows, earliest first."""
    merged: list[tuple[int, int]] = []
    for start, end in sorted(window for window in windows if window[1] > window[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


@dataclass(frozen=True)
class PlanningGrid:
    step_minutes: int = 15

    def __post_init__(self):
        if type(self.step_minutes) is not int or self.step_minutes not in (1, 5, 15):
            raise ValueError("The planning step must be 1, 5, or 15 minutes")

    @property
    def ticks_per_hour(self) -> int:
        return 60 // self.step_minutes

    @property
    def tick_tolerance(self) -> float:
        # Serialized hours round to nine decimal places.
        return max(1e-8, self.ticks_per_hour * 5.1e-10)

    def hours_to_ticks(self, hours: float) -> int:
        return math.ceil(hours * self.ticks_per_hour - self.tick_tolerance)

    def minutes_to_ticks(self, minutes: float) -> int:
        return math.ceil(minutes / self.step_minutes - 1e-9)

    def ticks_to_hours(self, ticks: int) -> float:
        return round(ticks / self.ticks_per_hour, 9)

    def includes_hour(self, hour: float) -> bool:
        ticks = hour * self.ticks_per_hour
        return abs(ticks - round(ticks)) <= self.tick_tolerance

    def blackout_start_tick(self, hour: float) -> int:
        return math.floor(hour * self.ticks_per_hour + self.tick_tolerance)

    def due_tick(self, hour: float) -> int:
        """The last step that still meets a due hour; rounding up would hide late orders."""
        return math.floor(hour * self.ticks_per_hour + self.tick_tolerance)

    def closed_ticks(self, resource) -> list[tuple[int, int]]:
        """A resource's closures on this grid, disjoint and earliest first."""
        return merge_windows(
            (self.blackout_start_tick(float(start)), self.hours_to_ticks(float(end)))
            for start, end in getattr(resource, "blackout_windows", None) or []
        )

    def next_open_tick(self, start: int, duration: int, resource) -> int:
        converted = getattr(resource, "grid", None) is self
        closed = resource.closed_ticks if converted else self.closed_ticks(resource)
        if not closed:
            return start
        for index in range(bisect_right(closed, start, key=itemgetter(1)), len(closed)):
            closed_from, closed_until = closed[index]
            if start + duration <= closed_from:
                break
            start = closed_until
        return start


DEFAULT_PLANNING_GRID = PlanningGrid()


def continuous_feed(resource) -> int | None:
    return getattr(resource, "continuous_feed_mins", None)


CONTINUOUS_STAGES = ("Debinding", "Sintering")


def continuous_recipe(part, stage: str) -> str | None:
    if stage == "Debinding":
        return getattr(part, "debinding_recipe_id", None)
    if stage == "Sintering":
        return part.sintering_recipe_id
    return None


def continuous_recipe_allowed(resource, recipe: str | None) -> bool:
    recipes = resource.recipe_compatibility or []
    setup = resource.setup_changeover_mins
    return recipe is not None and recipe in recipes and (setup == 0 if len(recipes) == 1 else 0 < setup <= 60_000)


class _PlanningCopy:
    """A plain copy of a database row: one plan reads these fields millions of times."""

    __slots__ = ()

    def __getattr__(self, name):
        # Only runs for a field that was not copied. AttributeError would let
        # getattr(row, name, default) hide it.
        if name.startswith("__"):
            raise AttributeError(name)
        raise TypeError(f"{type(self).__name__} has no field {name}: copy it from the database row first")


@dataclass(frozen=True, slots=True, eq=False)
class PlanningPart(_PlanningCopy):
    id: str
    alloy_family: str
    sintering_recipe_id: str
    debinding_recipe_id: str | None
    cycle_times_mins: dict[str, float]
    requires_machining: bool
    process_route: list[str] | None
    tool_id: str | None


@dataclass(frozen=True, slots=True, eq=False)
class PlanningResource(_PlanningCopy):
    id: str
    name: str
    plant: str | None
    stage: str
    status: str
    capacity_units: int
    alloy_compatibility: list[str]
    recipe_compatibility: list[str]
    setup_changeover_mins: int
    continuous_feed_mins: int | None
    blackout_windows: list[list[float]] | None
    # The closures converted once: a shift calendar has about 40, read for every trial start.
    grid: PlanningGrid
    closed_ticks: list[tuple[int, int]]


def planning_part(part) -> PlanningPart:
    return PlanningPart(
        id=part.id, alloy_family=part.alloy_family, sintering_recipe_id=part.sintering_recipe_id,
        debinding_recipe_id=getattr(part, "debinding_recipe_id", None), cycle_times_mins=part.cycle_times_mins,
        requires_machining=part.requires_machining, process_route=getattr(part, "process_route", None),
        tool_id=part.tool_id,
    )


def planning_resource(resource, grid: PlanningGrid) -> PlanningResource:
    return PlanningResource(
        id=resource.id, name=resource.name, plant=resource.plant, stage=resource.stage, status=resource.status,
        capacity_units=resource.capacity_units, alloy_compatibility=resource.alloy_compatibility,
        recipe_compatibility=resource.recipe_compatibility, setup_changeover_mins=resource.setup_changeover_mins,
        continuous_feed_mins=continuous_feed(resource), blackout_windows=getattr(resource, "blackout_windows", None),
        grid=grid, closed_ticks=grid.closed_ticks(resource),
    )


class ContinuousFurnaceLane:
    """Track lot occupancy and recipe changes on one furnace lane."""

    def __init__(self, resource, grid: PlanningGrid):
        self.resource = resource
        self.grid = grid
        self.cadence = grid.minutes_to_ticks(resource.continuous_feed_mins)
        self.next_feed = 0
        self.load = 0
        self.exits: list[tuple[int, int]] = []
        self.residence_ticks = 0
        self.last_exit = 0
        self.active_recipe: str | None = None

    def next_start(self, ready: int, duration: int, quantity: int, recipe: str) -> int:
        earliest = max(ready, self.next_feed)
        if self.active_recipe is not None and recipe != self.active_recipe:
            setup = self.grid.minutes_to_ticks(self.resource.setup_changeover_mins)
            setup_start = max(self.last_exit, earliest - setup)
            return self.grid.next_open_tick(setup_start, setup + duration, self.resource) + setup
        if duration != self.residence_ticks:
            earliest = max(earliest, self.last_exit)
        start = self.grid.next_open_tick(earliest, duration, self.resource)
        if self.load + quantity <= self.resource.capacity_units:
            return start
        remaining = self.load
        for end, units in sorted(self.exits):
            remaining -= units
            if remaining + quantity <= self.resource.capacity_units:
                return self.grid.next_open_tick(max(start, end), duration, self.resource)
        raise ValueError("The lot exceeds the continuous furnace capacity")

    def reserve(self, start: int, end: int, quantity: int, recipe: str) -> None:
        while self.exits and self.exits[0][0] <= start:
            self.load -= heappop(self.exits)[1]
        heappush(self.exits, (end, quantity))
        self.load += quantity
        self.next_feed = start + self.cadence
        self.residence_ticks = end - start
        self.last_exit = end
        self.active_recipe = recipe


def stage_plants(plant, route, transfers):
    locations = {}
    for stage in route:
        transfer = (transfers or {}).get(stage)
        if transfer:
            plant = transfer["plant"]
        locations[stage] = plant
    return locations


def transfer_ticks(order, stage: str, grid: PlanningGrid = DEFAULT_PLANNING_GRID) -> int:
    transfer = (getattr(order, "stage_transfers", None) or {}).get(stage)
    if not transfer:
        return 0
    return (grid.hours_to_ticks(transfer["hours"])
            + grid.minutes_to_ticks(transfer.get("loading_minutes", 0))
            + grid.minutes_to_ticks(transfer.get("unloading_minutes", 0)))


def duration_ticks(order: OrderSpec, part, stage: str, grid: PlanningGrid = DEFAULT_PLANNING_GRID) -> int:
    """Return run duration rounded up to the planning grid.

    Discrete stages use per-part minutes. Debinding and sintering use fixed
    batch or lot cycles.
    """
    cycle_mins = float(part.cycle_times_mins[stage])
    if is_discrete_stage(stage):
        cycle_mins *= order.quantity
    return max(1, grid.minutes_to_ticks(cycle_mins))


def eligible_resources(
    resources,
    part,
    stage: str,
    *,
    plant: str | None = None,
    quantity: int | None = None,
    active_only: bool = True,
):
    compatible = []
    for resource in resources:
        if resource.stage != stage:
            continue
        if plant is not None and resource.plant != plant:
            continue
        if active_only and resource.status != "ACTIVE":
            continue
        if part.alloy_family not in (resource.alloy_compatibility or []):
            continue
        if stage == "Sintering":
            recipes = resource.recipe_compatibility or []
            if recipes and part.sintering_recipe_id not in recipes:
                continue
        if continuous_feed(resource) is not None and not continuous_recipe_allowed(
            resource, continuous_recipe(part, stage)
        ):
            continue
        if stage in ("Debinding", "Sintering") and quantity is not None and resource.capacity_units < quantity:
            continue
        compatible.append(resource)
    return compatible
