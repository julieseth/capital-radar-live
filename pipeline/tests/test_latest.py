"""Finding new filings: the daily index, the latest-filings feed, and filing season."""

from __future__ import annotations

from datetime import UTC, date, datetime

from conftest import fixture

from capital_radar.edgar.latest import (
    Candidate,
    daily_index_url,
    feed_url,
    parse_daily_index,
    parse_feed,
    tracked_new,
)
from capital_radar.season import in_filing_season, intraday_due


def test_daily_index_keeps_13f_holdings_reports_and_skips_notices() -> None:
    # A real EDGAR daily index (Dec 18, 2026), cut to its header and 13F rows.
    rows = list(parse_daily_index(fixture("daily_form.20261218.idx").decode("latin-1")))
    assert len(rows) == 14  # 12 x 13F-HR and 2 x 13F-HR/A; the 4 13F-NT rows are skipped
    assert rows[0] == Candidate(2170193, "0002170193-26-000001", "13F-HR")
    assert rows[-1] == Candidate(1027796, "0001027796-26-000067", "13F-HR/A")
    assert {r.form for r in rows} == {"13F-HR", "13F-HR/A"}


def test_daily_index_url_uses_the_calendar_quarter_folder() -> None:
    assert daily_index_url(date(2027, 2, 3)) == (
        "https://www.sec.gov/Archives/edgar/daily-index/2027/QTR1/form.20270203.idx"
    )


def test_feed_entries_give_filer_cik_accession_and_time() -> None:
    # A real latest-filings feed page for type=13F-HR (Dec 20, 2026).
    entries = parse_feed(fixture("latest_13f.atom"))
    assert len(entries) == 23
    first = entries[0]
    assert first.candidate == Candidate(2170159, "0002085853-26-001437", "13F-HR")
    assert first.updated == datetime.fromisoformat("2026-12-18T13:00:54-05:00")
    assert sum(e.candidate.form == "13F-HR/A" for e in entries) == 8
    assert entries == sorted(entries, key=lambda e: e.updated, reverse=True)


def test_feed_url_pages_by_100() -> None:
    assert "start=200&count=100" in feed_url(200)
    assert "type=13F-HR" in feed_url()


def test_only_new_filings_of_tracked_institutions_count() -> None:
    candidates = [
        Candidate(1, "a", "13F-HR"),
        Candidate(2, "b", "13F-HR"),
        Candidate(1, "c", "13F-HR/A"),
        Candidate(1, "c", "13F-HR/A"),  # listed twice: counted once
    ]
    assert tracked_new(candidates, tracked=[1], known=["a"]) == [Candidate(1, "c", "13F-HR/A")]


def test_filing_season_is_the_three_weeks_before_each_deadline() -> None:
    assert not in_filing_season(date(2027, 1, 23))
    assert in_filing_season(date(2027, 1, 24))  # 21 days before Feb 14
    assert in_filing_season(date(2027, 2, 14))
    assert in_filing_season(date(2027, 2, 17))  # a weekend or holiday deadline moves
    assert not in_filing_season(date(2027, 2, 18))
    assert in_filing_season(date(2027, 5, 1))
    assert in_filing_season(date(2026, 8, 10))
    assert in_filing_season(date(2026, 11, 14))
    assert not in_filing_season(date(2026, 12, 21))


def test_intraday_runs_only_on_weekdays_in_season_new_york_time() -> None:
    # Thu Feb 4, 2027, 20:00 in New York is already Friday in UTC; both are weekdays.
    assert intraday_due(datetime(2027, 2, 5, 1, 0, tzinfo=UTC))
    # Sat Feb 6, 2027 in New York.
    assert not intraday_due(datetime(2027, 2, 6, 15, 0, tzinfo=UTC))
    # Sun Jan 24 03:00 UTC is still Sat Jan 23 in New York: before the season.
    assert not intraday_due(datetime(2027, 1, 24, 3, 0, tzinfo=UTC))
    assert not intraday_due(datetime(2026, 12, 21, 15, 0, tzinfo=UTC))
