"""Timestamp validation shared by plant observation imports and reports."""

from datetime import datetime, timezone
from typing import Annotated

from pydantic import BeforeValidator, WithJsonSchema


def parse_observed_time(value: object) -> datetime:
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value)
            # Real plant records only: later code adds operation hours, which overflows near year 9999.
            if timestamp.utcoffset() is not None and 1900 <= timestamp.year <= 2999:
                return timestamp.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    raise ValueError("Use an ISO 8601 timestamp with an explicit UTC offset or Z, in the years 1900 to 2999")


ObservedTime = Annotated[
    datetime,
    BeforeValidator(parse_observed_time),
    WithJsonSchema({"type": "string", "format": "date-time"}, mode="validation"),
]


def in_utc(timestamp: datetime) -> datetime:
    # SQLite drops the offset from DateTime values. All observations are stored in UTC.
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp.astimezone(timezone.utc)
