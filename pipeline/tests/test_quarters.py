from __future__ import annotations

from datetime import date

import pytest

from capital_radar.quarters import (
    PeriodError,
    Quarter,
    check_period,
    display_quarters,
    fetch_quarters,
    in_progress_quarter,
    latest_reported_quarter,
)


def test_periods_before_q4_2022_are_refused() -> None:
    with pytest.raises(PeriodError, match="thousands"):
        check_period(date(2022, 9, 30))
    assert check_period(date(2022, 12, 31)) == Quarter(2022, 4)


def test_period_must_be_a_quarter_end() -> None:
    with pytest.raises(PeriodError):
        check_period(date(2026, 9, 29))


def test_latest_reported_quarter_waits_for_the_45_day_deadline() -> None:
    assert latest_reported_quarter(date(2026, 11, 14)) == Quarter(2026, 2)
    assert latest_reported_quarter(date(2026, 11, 15)) == Quarter(2026, 3)
    assert latest_reported_quarter(date(2026, 12, 12)) == Quarter(2026, 3)
    assert latest_reported_quarter(date(2027, 1, 5)) == Quarter(2026, 3)


def test_five_quarters_plus_baseline() -> None:
    today = date(2026, 12, 12)
    assert [q.label for q in display_quarters(5, today)] == [
        "2025-Q3",
        "2025-Q4",
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
    ]
    assert fetch_quarters(5, today)[0].label == "2025-Q2"


def test_history_never_reaches_before_q4_2022() -> None:
    today = date(2026, 12, 12)
    with pytest.raises(PeriodError):
        display_quarters(20, today)
    # 16 quarters is exactly Q4 2022 to Q3 2026; no baseline is added before it.
    quarters = fetch_quarters(16, today)
    assert quarters[0] == Quarter(2022, 4)
    assert len(quarters) == 16


def test_quarter_labels_round_trip() -> None:
    assert Quarter.parse("2026-Q3").period == date(2026, 9, 30)
    assert Quarter(2026, 1).previous() == Quarter(2025, 4)
    assert Quarter(2025, 4).next() == Quarter(2026, 1)


def test_in_progress_quarter_between_quarter_end_and_deadline() -> None:
    assert in_progress_quarter(date(2026, 12, 21)) is None
    assert in_progress_quarter(date(2026, 12, 31)) is None  # Q4 has not ended yet
    assert in_progress_quarter(date(2027, 1, 1)) == Quarter(2026, 4)
    assert in_progress_quarter(date(2027, 2, 14)) == Quarter(2026, 4)  # deadline day
    assert in_progress_quarter(date(2027, 2, 15)) is None


def test_in_progress_quarter_is_shown_after_the_reported_ones() -> None:
    today = date(2027, 1, 5)
    assert [q.label for q in display_quarters(5, today)] == [
        "2025-Q3",
        "2025-Q4",
        "2026-Q1",
        "2026-Q2",
        "2026-Q3",
        "2026-Q4",
    ]
    assert [q.label for q in display_quarters(2, today, in_progress=False)] == [
        "2026-Q2",
        "2026-Q3",
    ]
    assert fetch_quarters(5, today)[0].label == "2025-Q2"
    # Once the deadline passes, Q4 becomes the newest reported quarter.
    assert [q.label for q in display_quarters(2, date(2027, 2, 15))] == ["2026-Q3", "2026-Q4"]
