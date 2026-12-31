"""Times are stored in UTC and shown in this computer's own time zone."""

from __future__ import annotations

import datetime as dt

UTC = dt.timezone.utc


def to_local(moment: dt.datetime) -> dt.datetime:
    return moment.astimezone()


def from_local(day: dt.date, time: dt.time) -> dt.datetime:
    """A wall-clock time on this computer, as UTC."""
    return dt.datetime.combine(day, time).astimezone(UTC)


def show_time(moment: dt.datetime) -> str:
    local = to_local(moment)
    hour = local.hour % 12 or 12
    return f"{local:%a} {local:%Y-%m-%d} {hour}:{local:%M} {'AM' if local.hour < 12 else 'PM'}"


def show_date(moment: dt.datetime) -> str:
    return f"{to_local(moment):%Y-%m-%d}"


def stamp(moment: dt.datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(value: str) -> dt.datetime:
    return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
