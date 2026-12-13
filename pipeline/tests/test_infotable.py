"""Information-table parsing, CUSIP normalization and aggregation."""

from __future__ import annotations

import pytest
from conftest import fixture

from capital_radar.infotable import Row, aggregate, normalize_cusip, parse_info_table


def test_parsing_does_not_depend_on_namespaces() -> None:
    prefixed = list(parse_info_table(fixture("infotable_prefixed.xml")))
    plain = list(parse_info_table(fixture("infotable_plain.xml")))
    assert prefixed == plain
    assert prefixed[0].issuer == "EXAMPLE RETAIL CO"
    assert prefixed[0].value_usd == 90_000
    assert prefixed[0].amount == 1_000


def test_fields_of_each_row() -> None:
    rows = list(parse_info_table(fixture("infotable_ns.xml")))
    assert len(rows) == 5
    call = rows[2]
    assert (call.put_call, call.share_type, call.title_of_class) == ("CALL", "SH", "CALL")
    note = rows[3]
    assert (note.share_type, note.amount) == ("PRN", 10_000)
    assert sum(r.value_usd for r in rows) == 1_251_500  # matches tableValueTotal


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("012345AB7", "012345AB7"),
        ("12345AB7", "012345AB7"),  # dropped leading zero restored
        ("99999z101", "99999Z101"),  # upper case
        ("77777710 4", "777777104"),  # stray space
        ("012345-AB-7", "012345AB7"),
        ("0123456789AB", "0123456789AB"),  # too long: kept for review, never cut
    ],
)
def test_normalize_cusip(raw: str, expected: str) -> None:
    assert normalize_cusip(raw) == expected


def test_aggregate_by_cusip_share_type_and_put_call() -> None:
    positions = aggregate(parse_info_table(fixture("infotable_ns.xml")))
    stock = positions[("012345AB7", "SH", "")]
    # Two rows for the same stock (one written without its leading zero) sum up.
    assert (stock.shares, stock.value_usd) == (6_000, 1_200_000)
    assert stock.is_stock
    call = positions[("012345AB7", "SH", "CALL")]
    assert call.shares == 200
    assert not call.is_stock  # options never count as stock buying
    note = positions[("99999Z101", "PRN", "")]
    assert not note.is_stock  # principal amounts never count as stock buying
    assert len(positions) == 4


def test_confidential_treatment_placeholder_row_is_not_a_position() -> None:
    placeholder = Row("NA", "NA", "000000000", 0, 0, "SH", "")
    assert aggregate([placeholder]) == {}
