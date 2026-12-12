"""Amendments: RESTATEMENT replaces, NEW HOLDINGS adds, applied in filing order."""

from __future__ import annotations

from datetime import date

from capital_radar.amendments import FiledTable, effective_rows
from capital_radar.edgar.filing import NEW_HOLDINGS, RESTATEMENT
from capital_radar.infotable import Row, aggregate


def row(cusip: str, shares: int, value: int) -> Row:
    return Row("ISSUER " + cusip, "COM", cusip, value, shares, "SH", "")


ORIGINAL = FiledTable(
    "0000000001-26-000001",
    date(2026, 11, 10),
    "13F-HR",
    None,
    [row("AAAAAAAA1", 100, 1_000), row("BBBBBBBB2", 50, 500)],
)


def test_restatement_replaces_the_original() -> None:
    restated = FiledTable(
        "0000000001-26-000002",
        date(2026, 11, 20),
        "13F-HR/A",
        RESTATEMENT,
        [row("AAAAAAAA1", 120, 1_200)],
    )
    assert effective_rows([ORIGINAL, restated]) == [row("AAAAAAAA1", 120, 1_200)]


def test_new_holdings_adds_to_the_original() -> None:
    added = FiledTable(
        "0000000001-26-000003",
        date(2026, 12, 1),
        "13F-HR/A",
        NEW_HOLDINGS,
        [row("CCCCCCCC3", 10, 90)],
    )
    rows = effective_rows([ORIGINAL, added])
    assert [r.cusip for r in rows] == ["AAAAAAAA1", "BBBBBBBB2", "CCCCCCCC3"]


def test_new_holdings_for_a_cusip_already_held_sums_up() -> None:
    added = FiledTable(
        "0000000001-26-000003",
        date(2026, 12, 1),
        "13F-HR/A",
        NEW_HOLDINGS,
        [row("AAAAAAAA1", 5, 50)],
    )
    positions = aggregate(effective_rows([ORIGINAL, added]))
    assert positions[("AAAAAAAA1", "SH", "")].shares == 105


def test_amendments_apply_in_filing_order_whatever_order_they_arrive() -> None:
    added = FiledTable(
        "0000000001-26-000003",
        date(2026, 11, 15),
        "13F-HR/A",
        NEW_HOLDINGS,
        [row("CCCCCCCC3", 10, 90)],
    )
    restated = FiledTable(
        "0000000001-26-000004",
        date(2026, 11, 30),
        "13F-HR/A",
        RESTATEMENT,
        [row("DDDDDDDD4", 7, 70)],
    )
    # The restatement came last, so it wipes out both the original and the addition.
    for order in (
        [ORIGINAL, added, restated],
        [restated, added, ORIGINAL],
        [added, restated, ORIGINAL],
    ):
        assert effective_rows(order) == [row("DDDDDDDD4", 7, 70)]

    later_add = FiledTable(
        "0000000001-26-000005",
        date(2026, 12, 5),
        "13F-HR/A",
        NEW_HOLDINGS,
        [row("EEEEEEEE5", 1, 9)],
    )
    rows = effective_rows([later_add, restated, ORIGINAL, added])
    assert [r.cusip for r in rows] == ["DDDDDDDD4", "EEEEEEEE5"]
