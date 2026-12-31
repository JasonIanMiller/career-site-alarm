"""The three checks each weekday, in this computer's own time zone."""

from __future__ import annotations

import datetime as dt

from .clock import from_local, to_local

TIMES = (dt.time(8, 45), dt.time(12, 30), dt.time(16, 0))      # tools\create_task.ps1 has the same three
DAILY = dt.time(16, 0)                    # this one always sends a notice
_EARLY = dt.timedelta(minutes=2)          # a task may start a moment before its time


def latest_slot(now: dt.datetime) -> dt.datetime:
    """The most recent check time that has come due, as UTC."""
    moment = now + _EARLY
    day = to_local(moment).date()
    while True:
        if day.weekday() < 5:
            for time in reversed(TIMES):
                slot = from_local(day, time)
                if slot <= moment:
                    return slot
        day -= dt.timedelta(days=1)


def is_daily(slot: dt.datetime) -> bool:
    return to_local(slot).time() == DAILY


def missed_daily(last: dt.datetime, current: dt.datetime) -> list[dt.datetime]:
    """4:00 PM checks strictly between two slots."""
    missed, day = [], to_local(last).date()
    while day <= to_local(current).date():
        slot = from_local(day, DAILY)
        if day.weekday() < 5 and last < slot < current:
            missed.append(slot)
        day += dt.timedelta(days=1)
    return missed
