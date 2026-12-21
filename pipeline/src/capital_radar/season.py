"""When the pipeline checks EDGAR.

The morning run checks every day. Intraday runs (every 2 hours) only do work
on weekdays in filing season: the three weeks before each 13F deadline. A
deadline that falls on a weekend or holiday moves to the next business day, so
the window stays open for 3 days after it.

The scheduler starts intraday runs every day, all year, and this module
decides whether there is anything to do. That keeps the rule in tested code
and gives the "no successful run" alert a steady heartbeat.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
DEADLINES = ((2, 14), (5, 15), (8, 14), (11, 14))
SEASON_DAYS_BEFORE = 21
DAYS_AFTER_DEADLINE = 3


def deadlines(year: int) -> list[date]:
    return [date(year, month, day) for month, day in DEADLINES]


def in_filing_season(day: date) -> bool:
    return any(
        d - timedelta(days=SEASON_DAYS_BEFORE) <= day <= d + timedelta(days=DAYS_AFTER_DEADLINE)
        for d in deadlines(day.year)
    )


def intraday_due(now: datetime) -> bool:
    """Whether an intraday run should check EDGAR at this moment."""
    local = now.astimezone(EASTERN)
    return local.weekday() < 5 and in_filing_season(local.date())


def eastern_today(now: datetime) -> date:
    return now.astimezone(EASTERN).date()
