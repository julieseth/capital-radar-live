"""Status, estimated flow and split rules."""

from __future__ import annotations

from datetime import date

import pytest

from capital_radar.diff import (
    DECREASED,
    EXITED,
    INCREASED,
    NEW,
    UNCHANGED,
    Change,
    classify,
    compare,
    compare_position,
    split_ratio,
)
from capital_radar.infotable import Position


def pos(
    shares: int, value: int, cusip: str = "AAAAAAAA1", put_call: str = "", kind: str = "SH"
) -> Position:
    return Position(cusip, kind, put_call, f"ISSUER {cusip}", "COM", shares, value)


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


# -- corporate actions ------------------------------------------------------

from capital_radar.diff import (  # noqa: E402
    ACQUISITION,
    CUSIP_CHANGE,
    SPIN_OFF,
    flag_corporate_actions,
    issuer_key,
)

PERIOD = date(2026, 6, 30)


def named(cusip: str, issuer: str, shares: int, value: int) -> Position:
    return Position(cusip, "SH", "", issuer, "COM", shares, value)


def test_issuer_key() -> None:
    assert issuer_key("Exxon Mobil Corp") == issuer_key("EXXONMOBIL HOLDINGS CORP")
    assert issuer_key("Viper Energy Inc") == issuer_key("Viper Energy Inc-Cl A")
    assert issuer_key("Carnival Corp") == issuer_key("Carnival Corp Ltd")
    assert issuer_key("ISSUER B") != issuer_key("ISSUER D")


def test_cusip_change_with_same_issuer_code_is_one_position() -> None:
    old = named("438516106", "HONEYWELL INTERNATIONAL INC", 1_000, 200_000)
    new = named("438516205", "HONEYWELL INTL INC NEW", 1_010, 205_000)
    spin = named("43849R105", "HONEYWELL AEROSPACE INC", 500, 40_000)
    changes = compare({old.key: old}, {new.key: new, spin.key: spin})
    by_cusip = {c.cusip: c for c in changes}
    assert set(by_cusip) == {"438516205", "43849R105"}  # no separate exit row
    linked = by_cusip["438516205"]
    assert (linked.prev_cusip, linked.corp_action) == ("438516106", CUSIP_CHANGE)
    assert (linked.prev_shares, linked.curr_shares, linked.status) == (1_000, 1_010, INCREASED)
    assert linked.counts_as_buy  # a real change in shares still counts
    assert by_cusip["43849R105"].status == NEW


def test_cusip_change_by_issuer_name() -> None:
    old = named("30231G102", "EXXON MOBIL CORP", 1_000, 110_000)
    new = named("30233Q108", "EXXONMOBIL HOLDINGS CORP", 1_000, 115_000)
    (change,) = compare({old.key: old}, {new.key: new})
    assert (change.cusip, change.prev_cusip, change.status) == ("30233Q108", "30231G102", UNCHANGED)
    assert not change.counts_as_buy
    assert not change.counts_as_sell


def test_ambiguous_cusip_change_is_not_linked() -> None:
    old = named("111111101", "EXAMPLE CORP", 100, 1_000)
    a = named("111111200", "EXAMPLE CORP CL A", 100, 1_000)
    b = named("111111300", "EXAMPLE CORP CL B", 100, 1_000)
    statuses = sorted(c.status for c in compare({old.key: old}, {a.key: a, b.key: b}))
    assert statuses == [EXITED, NEW, NEW]


def _quarter(rows: dict[int, tuple[dict[str, int], dict[str, int]]]) -> dict[int, list[Change]]:
    """cik -> (prev shares by cusip, curr shares by cusip), every share worth $10."""
    out = {}
    for cik, (prev, curr) in rows.items():
        p = {(c, "SH", ""): named(c, f"ISSUER {c}", s, 10 * s) for c, s in prev.items()}
        q = {(c, "SH", ""): named(c, f"ISSUER {c}", s, 10 * s) for c, s in curr.items()}
        out[cik] = compare(p, q)
    return out


def _status(flagged: dict[int, list[Change]], cik: int, cusip: str) -> tuple[str, str | None]:
    c = next(c for c in flagged[cik] if c.cusip == cusip)
    return c.status, c.corp_action


def test_acquisition_flags_mass_exits_only() -> None:
    # Five funds held TARGET; four exit it (80%), one sells part.
    rows = {cik: ({"TARGET001": 100, "OTHER0001": 50}, {"OTHER0001": 50}) for cik in range(1, 5)}
    rows[5] = ({"TARGET001": 100}, {"TARGET001": 60})
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {})
    assert _status(flagged, 1, "TARGET001") == (EXITED, ACQUISITION)
    exit_row = next(c for c in flagged[1] if c.cusip == "TARGET001")
    assert not exit_row.counts_as_sell
    assert exit_row.est_flow_usd is None
    assert _status(flagged, 5, "TARGET001") == (DECREASED, None)


def test_a_real_sale_by_few_holders_is_not_an_acquisition() -> None:
    rows: dict[int, tuple[dict[str, int], dict[str, int]]] = {
        cik: ({"SOLD00001": 100}, {}) for cik in range(1, 4)
    }  # only 3 holders
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {})
    assert _status(flagged, 1, "SOLD00001") == (EXITED, None)


def test_spin_off_needs_a_form_10_registration() -> None:
    # Five funds receive SPINCO; its issuer filed a Form 10 two months earlier.
    rows = {
        cik: ({"PARENT001": 400 * cik}, {"PARENT001": 400 * cik, "SPINCO001": 100 * cik})
        for cik in range(1, 6)
    }
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {"SPINCO001": date(2026, 4, 10)})
    for cik in range(1, 6):
        assert _status(flagged, cik, "SPINCO001") == (NEW, SPIN_OFF)
    row = next(c for c in flagged[1] if c.cusip == "SPINCO001")
    assert not row.counts_as_buy
    assert row.est_flow_usd is None


def test_old_form_10_does_not_make_a_spin_off() -> None:
    rows: dict[int, tuple[dict[str, int], dict[str, int]]] = {
        cik: ({}, {"OLDSPIN01": 100 * cik}) for cik in range(1, 6)
    }
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {"OLDSPIN01": date(2024, 1, 5)})
    assert _status(flagged, 1, "OLDSPIN01") == (NEW, None)


def test_ipo_bought_by_many_is_still_buying() -> None:
    # An IPO registers on Form S-1, so it has no Form 10 date.
    rows = {
        cik: ({"PARENT001": 1_000}, {"PARENT001": 1_000, "IPOCO0001": 50 * cik})
        for cik in range(1, 6)
    }
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {})
    assert _status(flagged, 1, "IPOCO0001") == (NEW, None)
    assert next(c for c in flagged[1] if c.cusip == "IPOCO0001").counts_as_buy


def test_security_already_held_is_never_a_spin_off() -> None:
    rows: dict[int, tuple[dict[str, int], dict[str, int]]] = {
        cik: ({}, {"ADDED0001": 100 * cik}) for cik in range(1, 6)
    }
    rows[6] = ({"ADDED0001": 50}, {"ADDED0001": 50})
    flagged = flag_corporate_actions(_quarter(rows), PERIOD, {"ADDED0001": date(2026, 5, 1)})
    assert _status(flagged, 1, "ADDED0001") == (NEW, None)
