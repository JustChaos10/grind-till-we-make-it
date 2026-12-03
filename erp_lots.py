"""Capacity checks for opt-in splitting of new ERP orders."""

from hashlib import sha256

from domain import eligible_resources

MAX_LOTS_PER_ORDER = 100


def split_lots(wo_number, quantity, part, plants, resources, *, revision=""):
    capacities = []
    for stage, plant in plants.items():
        if stage not in {"Debinding", "Sintering"}:
            continue
        candidates = eligible_resources(resources, part, stage, plant=plant)
        if not candidates:
            raise ValueError(f"No active qualified {stage} resource is available at {plant}")
        capacities.append(max(resource.capacity_units for resource in candidates))
    if not capacities or quantity <= min(capacities):
        return []
    capacity = min(capacities)
    lot_count = (quantity + capacity - 1) // capacity
    if lot_count > MAX_LOTS_PER_ORDER:
        raise ValueError(f"Automatic splitting would exceed {MAX_LOTS_PER_ORDER} lots")
    digest = sha256((wo_number.casefold() + revision).encode("utf-8")).hexdigest()[:12]
    prefix = f"{wo_number[:20]}~{digest}-"
    return [
        (f"{prefix}{index + 1:03d}", min(capacity, quantity - index * capacity))
        for index in range(lot_count)
    ]
