"""Status, estimated flow and split rules."""

from __future__ import annotations

import pytest

from capital_radar.diff import (
    DECREASED,
    EXITED,
    INCREASED,
    NEW,
    UNCHANGED,
    classify,
    compare,
    compare_position,
    split_ratio,
)
from capital_radar.infotable import Position


def pos(
    shares: int, value: int, cusip: str = "AAAAAAAA1", put_call: str = "", kind: str = "SH"
) -> Position:
    return Position(cusip, kind, put_call, "ISSUER", "COM", shares, value)


@pytest.mark.parametrize(
    ("prev", "curr", "status"),
    [
        (0, 100, NEW),
        (100, 0, EXITED),
        (1000, 1004, UNCHANGED),  # +0.4%
        (1000, 996, UNCHANGED),  # -0.4%
        (1000, 1005, INCREASED),  # +0.5% exactly is a change
        (1000, 995, DECREASED),
        (1000, 1000, UNCHANGED),
    ],
)
def test_status_and_half_percent_threshold(prev: int, curr: int, status: str) -> None:
    assert classify(prev, curr)[0] == status


def test_pct_change() -> None:
    assert classify(1000, 1500) == (INCREASED, 0.5)
    assert classify(0, 10) == (NEW, None)
    assert classify(10, 0) == (EXITED, -1.0)


def test_flow_uses_current_quarter_implied_price() -> None:
    # 100 -> 150 shares; current price 6000/150 = 40.
    change = compare_position(pos(100, 3_000), pos(150, 6_000))
    assert change.status == INCREASED
    assert change.est_flow_usd == 50 * 40
    assert change.counts_as_buy


def test_flow_for_new_and_exit() -> None:
    new = compare_position(None, pos(10, 500))
    assert (new.status, new.est_flow_usd) == (NEW, 500)
    exited = compare_position(pos(10, 700), None)  # no current price: use the previous one
    assert (exited.status, exited.est_flow_usd) == (EXITED, -700)
    assert exited.counts_as_sell


@pytest.mark.parametrize(
    ("prev", "curr", "k"),
    [
        (100, 200, 2),
        (100, 300, 3),
        (100, 1000, 10),
        (1000, 100, 10),
        (100, 201, 2),
        (100, 150, None),
        (100, 100, None),
    ],
)
def test_split_ratio(prev: int, curr: int, k: int | None) -> None:
    assert split_ratio(prev, curr) == k


def test_two_for_one_split_is_flagged_and_not_counted() -> None:
    change = compare_position(pos(1_000, 100_000), pos(2_000, 104_000))
    assert change.split_flag
    assert change.status == INCREASED  # the raw status is kept for transparency
    assert not change.counts_as_buy
    assert change.est_flow_usd is None


def test_reverse_split_is_flagged() -> None:
    change = compare_position(pos(10_000, 50_000), pos(1_000, 47_000))
    assert change.split_flag
    assert not change.counts_as_sell


def test_doubling_with_value_doubling_is_a_real_buy() -> None:
    change = compare_position(pos(1_000, 100_000), pos(2_000, 210_000))
    assert not change.split_flag
    assert change.counts_as_buy


def test_options_and_principal_never_count_as_stock_buying() -> None:
    call = compare_position(None, pos(500, 9_000, put_call="CALL"))
    note = compare_position(pos(1_000, 1_000, kind="PRN"), pos(5_000, 5_000, kind="PRN"))
    for change in (call, note):
        assert not change.counts_as_buy
        assert change.est_flow_usd is None


def test_compare_covers_both_quarters() -> None:
    prev = {p.key: p for p in [pos(10, 100, "AAAAAAAA1"), pos(10, 100, "BBBBBBBB2")]}
    curr = {p.key: p for p in [pos(10, 100, "BBBBBBBB2"), pos(5, 50, "CCCCCCCC3")]}
    statuses = {c.cusip: c.status for c in compare(prev, curr)}
    assert statuses == {"AAAAAAAA1": EXITED, "BBBBBBBB2": UNCHANGED, "CCCCCCCC3": NEW}
