"""Calendar-quarter helpers. A quarter is identified by its period end date."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from capital_radar.config import EARLIEST_PERIOD

_QUARTER_END = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}


class PeriodError(ValueError):
    """A period is not a quarter end, or is earlier than the supported range."""


@dataclass(frozen=True, order=True)
class Quarter:
    year: int
    q: int

    @classmethod
    def from_period(cls, period: date) -> Quarter:
        q = (period.month - 1) // 3 + 1
        if (period.month, period.day) != _QUARTER_END[q]:
            raise PeriodError(f"{period.isoformat()} is not a calendar quarter end")
        return cls(period.year, q)

    @classmethod
    def containing(cls, day: date) -> Quarter:
        return cls(day.year, (day.month - 1) // 3 + 1)

    @classmethod
    def parse(cls, label: str) -> Quarter:
        """Parse 'YYYY-Qn'."""
        year, _, q = label.upper().partition("-Q")
        return cls(int(year), int(q))

    @property
    def period(self) -> date:
        month, day = _QUARTER_END[self.q]
        return date(self.year, month, day)

    @property
    def label(self) -> str:
        return f"{self.year}-Q{self.q}"

    @property
    def filing_deadline(self) -> date:
        """13F-HR is due 45 days after quarter end."""
        return self.period + timedelta(days=45)

    def previous(self) -> Quarter:
        return Quarter(self.year - 1, 4) if self.q == 1 else Quarter(self.year, self.q - 1)

    def next(self) -> Quarter:
        return Quarter(self.year + 1, 1) if self.q == 4 else Quarter(self.year, self.q + 1)


def check_period(period: date) -> Quarter:
    """Validate a 13F period: a quarter end no earlier than Q4 2022."""
    quarter = Quarter.from_period(period)
    if period < EARLIEST_PERIOD:
        raise PeriodError(
            f"{period.isoformat()} is before {EARLIEST_PERIOD.isoformat()}; "
            "older 13F filings report values in thousands of dollars"
        )
    return quarter


def latest_reported_quarter(today: date) -> Quarter:
    """The newest quarter whose 13F deadline has passed."""
    quarter = Quarter.containing(today).previous()
    while quarter.filing_deadline >= today:
        quarter = quarter.previous()
    return quarter


def in_progress_quarter(today: date) -> Quarter | None:
    """The quarter that has ended but whose 13F deadline has not passed yet.

    Its filings arrive over the 45 days after quarter end, so the site shows it
    as "in progress" with however many institutions have filed so far.
    """
    ended = Quarter.containing(today).previous()
    return ended if ended.filing_deadline >= today else None


def display_quarters(n: int, today: date, *, in_progress: bool = True) -> list[Quarter]:
    """The last n reported quarters, oldest first, then the in-progress quarter if any."""
    newest = latest_reported_quarter(today)
    out = [newest]
    while len(out) < n:
        out.append(out[-1].previous())
    out.reverse()
    current = in_progress_quarter(today) if in_progress else None
    if current is not None:
        out.append(current)
    for quarter in out:
        check_period(quarter.period)
    return out


def fetch_quarters(n: int, today: date, *, in_progress: bool = True) -> list[Quarter]:
    """The display quarters plus one baseline quarter before them, oldest first.

    The baseline is fetched only so the oldest display quarter has a diff. It is
    dropped if it would fall before Q4 2022.
    """
    shown = display_quarters(n, today, in_progress=in_progress)
    baseline = shown[0].previous()
    if baseline.period >= EARLIEST_PERIOD:
        return [baseline, *shown]
    return shown
