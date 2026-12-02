"""Timestamp validation shared by plant observation imports and reports."""

from datetime import datetime, timezone
from typing import Annotated

from pydantic import BeforeValidator, WithJsonSchema


def parse_observed_time(value: object) -> datetime:
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value)
            if timestamp.utcoffset() is not None:
                return timestamp.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    raise ValueError("Use an ISO 8601 timestamp with an explicit UTC offset or Z")


ObservedTime = Annotated[
    datetime,
    BeforeValidator(parse_observed_time),
    WithJsonSchema({"type": "string", "format": "date-time"}, mode="validation"),
]


def in_utc(timestamp: datetime) -> datetime:
    # SQLite drops the offset from DateTime values. All observations are stored in UTC.
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)
