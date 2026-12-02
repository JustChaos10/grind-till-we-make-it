"""Validate transfer plans from ERP and factory master data."""

import json
import math

MAX_TRANSFER_HOURS = 168


def normalize_transfers(transfers, remaining_route, plant, known_plants):
    if not isinstance(transfers, dict):
        raise ValueError("stage_transfers must be a JSON object")
    stages = {stage.casefold(): stage for stage in remaining_route[1:]}
    plants = {name.casefold(): name for name in known_plants}
    normalized = {}
    for name, transfer in transfers.items():
        stage = stages.get(name.casefold()) if isinstance(name, str) else None
        if not stage or stage in normalized:
            raise ValueError("stage_transfers must name distinct future stages on the route")
        if not isinstance(transfer, dict) or set(transfer) != {"plant", "hours"}:
            raise ValueError("Each stage transfer must contain plant and hours")
        destination = transfer["plant"]
        destination = plants.get(destination.strip().casefold()) if isinstance(destination, str) else None
        if not destination:
            raise ValueError("Stage transfer destination must be a known plant")
        hours = transfer["hours"]
        if type(hours) not in {int, float} or not 0 < hours <= MAX_TRANSFER_HOURS or not math.isfinite(hours):
            raise ValueError(f"Stage transfer hours must be greater than zero and at most {MAX_TRANSFER_HOURS}")
        normalized[stage] = {"plant": destination, "hours": float(hours)}
    for stage in remaining_route[1:]:
        if stage in normalized:
            destination = normalized[stage]["plant"]
            if destination == plant:
                raise ValueError(f"Stage transfer for {stage} must change the plant")
            plant = destination
    return normalized or None


def erp_transfers(raw, remaining_route, plant, known_plants, existing_order):
    if raw:
        try:
            transfers = json.loads(raw, object_pairs_hook=_unique_object)
        except (ValueError, RecursionError) as exc:
            raise ValueError("stage_transfers must be a JSON object with unique keys") from exc
    else:
        existing = getattr(existing_order, "stage_transfers", None) or {}
        transfers = {stage: existing[stage] for stage in remaining_route[1:] if stage in existing}
    return normalize_transfers(transfers, remaining_route, plant, known_plants)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate transfer key")
    return result
