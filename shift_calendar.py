"""Expand local working shifts into blackout windows on the planning clock."""
from datetime import datetime, timedelta, timezone
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from domain import TICKS_PER_HOUR

SLOT = timedelta(hours=1 / TICKS_PER_HOUR)
SLOTS_PER_DAY = 24 * TICKS_PER_HOUR
SLOTS_PER_WEEK = 7 * SLOTS_PER_DAY
MAX_COVERAGE = timedelta(hours=1000)
ShiftTime = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):(?:00|15|30|45)$")]
ShiftEnd = Annotated[str, StringConstraints(pattern=r"^(?:(?:[01][0-9]|2[0-3]):(?:00|15|30|45)|24:00)$")]


class CalendarInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class WeeklyShift(CalendarInput):
    weekday: Annotated[int, Field(ge=0, le=6)]
    start: ShiftTime
    end: ShiftEnd

    @model_validator(mode="after")
    def check_duration(self):
        if self.start == self.end:
            raise ValueError("A shift needs a positive duration. Use 00:00 to 24:00 for a full day")
        return self


class CalendarClosure(CalendarInput):
    start: AwareDatetime
    end: AwareDatetime


class CalendarRange(CalendarInput):
    model_hour_zero: AwareDatetime
    coverage_end: AwareDatetime


class ShiftRules(CalendarInput):
    timezone: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    shifts: Annotated[list[WeeklyShift], Field(max_length=56)]
    closures: Annotated[list[CalendarClosure], Field(max_length=128)] = Field(default_factory=list)


class ShiftCalendar(CalendarRange, ShiftRules):
    pass


class ResourceShiftRules(ShiftRules):
    resource_id: Annotated[str, StringConstraints(min_length=1, max_length=80)]


class CalendarImport(CalendarRange):
    rows: Annotated[list[ResourceShiftRules], Field(min_length=1, max_length=500)]


def quarter_hour_index(value: str) -> int:
    hour, minute = map(int, value.split(":"))
    return hour * TICKS_PER_HOUR + minute * TICKS_PER_HOUR // 60


def utc_quarter_hour(value: datetime) -> datetime:
    try:
        utc = value.astimezone(timezone.utc)
    except OverflowError:
        raise ValueError("Calendar timestamp is outside the supported range") from None
    if utc.minute % 15 or utc.second or utc.microsecond:
        raise ValueError("Calendar timestamps must use 15-minute boundaries in UTC")
    return utc


def expand_shift_calendar(calendar: ShiftCalendar) -> dict:
    """Apply shifts in local time and closures in UTC over a finite range."""
    try:
        zone = ZoneInfo(calendar.timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("timezone must be a known IANA time zone") from None

    origin = utc_quarter_hour(calendar.model_hour_zero)
    end = utc_quarter_hour(calendar.coverage_end)
    if not timedelta(0) < end - origin <= MAX_COVERAGE:
        raise ValueError("coverage_end must be after model_hour_zero and within 1000 hours")
    slot_count = (end - origin) // SLOT
    working_week = [False] * SLOTS_PER_WEEK
    for shift in calendar.shifts:
        start_slot = quarter_hour_index(shift.start)
        end_slot = quarter_hour_index(shift.end)
        if end_slot < start_slot:
            end_slot += SLOTS_PER_DAY
        day_offset = shift.weekday * SLOTS_PER_DAY
        for slot in range(day_offset + start_slot, day_offset + end_slot):
            working_week[slot % SLOTS_PER_WEEK] = True

    available = []
    for slot in range(slot_count):
        try:
            local = (origin + slot * SLOT).astimezone(zone)
        except OverflowError:
            raise ValueError("Calendar timestamp is outside the supported range") from None
        if local.minute % 15 or local.second or local.microsecond:
            raise ValueError("The time zone uses offsets outside 15-minute boundaries in this range")
        local_slot = local.weekday() * SLOTS_PER_DAY + local.hour * TICKS_PER_HOUR + local.minute // 15
        available.append(working_week[local_slot])

    for closure in calendar.closures:
        start, stop = utc_quarter_hour(closure.start), utc_quarter_hour(closure.end)
        if not origin <= start < stop <= end:
            raise ValueError("Each closure must have a positive duration within the preview range")
        first_slot = (start - origin) // SLOT
        stop_slot = (stop - origin) // SLOT
        available[first_slot:stop_slot] = [False] * (stop_slot - first_slot)

    windows = []
    blackout_start = None
    for slot, working in enumerate([*available, True]):
        if not working and blackout_start is None:
            blackout_start = slot
        elif working and blackout_start is not None:
            windows.append([blackout_start / TICKS_PER_HOUR, slot / TICKS_PER_HOUR])
            blackout_start = None

    return {"timezone": calendar.timezone, "model_hour_zero": origin.isoformat(),
            "coverage_end": end.isoformat(), "coverage_hours": slot_count / TICKS_PER_HOUR,
            "available_hours": sum(available) / TICKS_PER_HOUR, "blackout_windows": windows}
