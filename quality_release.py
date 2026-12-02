"""Site policy for releasing ERP work orders from a quality hold."""

from datetime import timezone
import os

from fastapi import HTTPException

from domain import factory_code
from factory_import import parse_timestamp


def configured_release_codes() -> frozenset[str]:
    value = os.getenv("INDOFLOW_QUALITY_RELEASE_CODES", "").strip()
    if not value:
        return frozenset()
    codes = [factory_code(item.strip(), 64) for item in value.split(",")]
    if any(code is None for code in codes) or len(set(codes)) != len(codes):
        raise RuntimeError("INDOFLOW_QUALITY_RELEASE_CODES requires unique comma-separated factory codes")
    return frozenset(code for code in codes if code is not None)


def pending_hold(order) -> bool:
    return order is not None and (order.status == "QUALITY_HOLD" or order.quality_hold_since is not None)


def release_evidence(row, order, status, source_timestamp, approved_codes):
    """Return evidence for an approved hold exit, or no event for other status changes."""
    if not approved_codes or not pending_hold(order) or status in {
        "QUALITY_HOLD", "CANCELLED",
    }:
        return None
    code = factory_code(row.get("quality_release_code"), 64)
    if code not in approved_codes:
        raise ValueError("Exiting QUALITY_HOLD requires an approved quality_release_code")
    try:
        release_time = parse_timestamp(row.get("quality_released_at"), "quality_released_at")
    except HTTPException as exc:
        raise ValueError(exc.detail) from exc
    if release_time is None or source_timestamp is None:
        raise ValueError("Exiting QUALITY_HOLD requires quality_released_at and X-Source-Timestamp")
    if release_time > source_timestamp:
        raise ValueError("quality_released_at must be at or before X-Source-Timestamp")
    hold_since = order.quality_hold_since
    if hold_since is not None and hold_since.tzinfo is None:
        hold_since = hold_since.replace(tzinfo=timezone.utc)
    if hold_since is not None and release_time <= hold_since:
        raise ValueError("quality_released_at must be after the recorded quality hold")
    return code, release_time
