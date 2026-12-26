"""Validate transfer plans from ERP and factory master data."""

import json
import math
import os

MAX_TRANSFER_HOURS = 168
MAX_HANDLING_MINUTES = 720


def configured_transfer_lanes():
    raw = os.getenv("INDOFLOW_APPROVED_TRANSFER_LANES", "").strip()
    if not raw:
        return {}
    try:
        records = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Approved transfer lanes must be a JSON array with unique keys") from exc
    if not isinstance(records, list) or len(records) > 256:
        raise ValueError("Configure at most 256 approved transfer lanes")
    lanes = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != {"from", "to", "minutes"}:
            raise ValueError("Approved lanes require from, to, and minutes")
        origin, destination, minutes = (record[key] for key in ("from", "to", "minutes"))
        if any(not isinstance(plant, str) or not plant.strip() for plant in (origin, destination)):
            raise ValueError("Approved lanes require named origin and destination plants")
        endpoints = (origin.strip().casefold(), destination.strip().casefold())
        if endpoints in lanes or endpoints[0] == endpoints[1]:
            raise ValueError("Approved lanes must be distinct and connect different plants")
        if type(minutes) is not int or not 0 < minutes <= MAX_TRANSFER_HOURS * 60:
            raise ValueError("Approved lane minutes must be a whole number from 1 to 10080")
        lanes[endpoints] = minutes
    return lanes


def normalize_transfers(transfers, remaining_route, plant, known_plants, *, allow_pending=False):
    """Check a transfer plan. ``allow_pending`` accepts a move to the current stage that has not happened yet."""
    if not isinstance(transfers, dict):
        raise ValueError("stage_transfers must be a JSON object")
    ahead = remaining_route if allow_pending else remaining_route[1:]
    stages = {stage.casefold(): stage for stage in ahead}
    plants = {name.casefold(): name for name in known_plants}
    normalized = {}
    for name, transfer in transfers.items():
        stage = stages.get(name.casefold()) if isinstance(name, str) else None
        if not stage or stage in normalized:
            raise ValueError("stage_transfers must name distinct future stages on the route")
        required = {"plant", "hours"}
        handling_fields = ("loading_minutes", "unloading_minutes")
        if not isinstance(transfer, dict) or not required <= transfer.keys() <= required.union(handling_fields):
            raise ValueError("Each stage transfer requires plant and hours, with optional loading and unloading minutes")
        destination = transfer["plant"]
        destination = plants.get(destination.strip().casefold()) if isinstance(destination, str) else None
        if not destination:
            raise ValueError("Stage transfer destination must be a known plant")
        hours = transfer["hours"]
        if type(hours) not in {int, float} or not 0 < hours <= MAX_TRANSFER_HOURS or not math.isfinite(hours):
            raise ValueError(f"Stage transfer hours must be greater than zero and at most {MAX_TRANSFER_HOURS}")
        normalized[stage] = {"plant": destination, "hours": float(hours)}
        for field in handling_fields:
            if field in transfer:
                value = transfer[field]
                if type(value) is not int or not 1 <= value <= MAX_HANDLING_MINUTES:
                    raise ValueError(f"Stage transfer {field} must be a whole number from 1 to {MAX_HANDLING_MINUTES}")
                normalized[stage][field] = value
    for stage in ahead:
        if stage in normalized:
            destination = normalized[stage]["plant"]
            if destination == plant:
                raise ValueError(f"Stage transfer for {stage} must change the plant")
            plant = destination
    return normalized or None


def erp_transfers(raw, remaining_route, plant, known_plants, existing_order, *, waiting=False):
    """The order's transfer plan after an ERP row. ``waiting`` marks a lot that has not left for its current stage."""
    existing = getattr(existing_order, "stage_transfers", None) or {}
    if raw:
        try:
            transfers = json.loads(raw, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError) as exc:
            raise ValueError("stage_transfers must be a JSON object with unique keys") from exc
        current = remaining_route[0]
        if waiting and transfers and isinstance(transfers, dict) and current.casefold() not in {
                name.casefold() for name in transfers}:
            # The column names future stages, so a new plan for them keeps the move that is still waiting.
            transfers = {current: existing[current], **transfers}
    else:
        ahead = remaining_route if waiting else remaining_route[1:]
        transfers = {stage: existing[stage] for stage in ahead if stage in existing}
    return normalize_transfers(transfers, remaining_route, plant, known_plants, allow_pending=waiting)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate transfer key")
    return result
