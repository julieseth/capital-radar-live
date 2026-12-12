"""Quarter-over-quarter position changes.

Rules:
- Status is new, increased, decreased, exited or unchanged. A share change
  smaller than 0.5% of the previous position counts as unchanged.
- Estimated dollar flow = share change x the quarter-end price implied by the
  filing (value / shares). The current quarter's price is used; for an exit,
  which has no current price, the previous quarter's.
- A likely stock split is flagged when shares change by a clean ratio (2:1,
  3:1, 10:1, or the reverse) while the value barely moves. Flagged rows are left
  out of buy and sell counts and have no flow.
- Options (put/call) and principal amounts (PRN) are compared too, but never
  count as stock buying: they get no flow.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from capital_radar.infotable import Position

UNCHANGED_THRESHOLD = 0.005
SPLIT_RATIO_TOLERANCE = 0.01
SPLIT_VALUE_RATIO_MIN = 0.8
SPLIT_VALUE_RATIO_MAX = 1.25

NEW = "new"
INCREASED = "increased"
DECREASED = "decreased"
EXITED = "exited"
UNCHANGED = "unchanged"

Key = tuple[str, str, str]


@dataclass(frozen=True)
class Change:
    cusip: str
    share_type: str
    put_call: str
    issuer: str
    status: str
    prev_shares: int
    curr_shares: int
    prev_value_usd: int
    curr_value_usd: int
    pct_change: float | None
    est_flow_usd: int | None
    split_flag: bool

    @property
    def is_stock(self) -> bool:
        return self.share_type == "SH" and not self.put_call

    @property
    def counts_as_buy(self) -> bool:
        return self.is_stock and not self.split_flag and self.status in {NEW, INCREASED}

    @property
    def counts_as_sell(self) -> bool:
        return self.is_stock and not self.split_flag and self.status in {DECREASED, EXITED}


def split_ratio(prev_shares: int, curr_shares: int) -> int | None:
    """k for a clean k:1 (or 1:k) share ratio with k >= 2, else None."""
    if prev_shares <= 0 or curr_shares <= 0:
        return None
    ratio = curr_shares / prev_shares
    if ratio < 1:
        ratio = 1 / ratio
    k = round(ratio)
    if k >= 2 and abs(ratio - k) / k <= SPLIT_RATIO_TOLERANCE:
        return k
    return None


def is_likely_split(prev: Position, curr: Position) -> bool:
    if split_ratio(prev.shares, curr.shares) is None or prev.value_usd <= 0:
        return False
    value_ratio = curr.value_usd / prev.value_usd
    return SPLIT_VALUE_RATIO_MIN <= value_ratio <= SPLIT_VALUE_RATIO_MAX


def classify(prev_shares: int, curr_shares: int) -> tuple[str, float | None]:
    if prev_shares <= 0 and curr_shares > 0:
        return NEW, None
    if curr_shares <= 0:
        return (EXITED, -1.0) if prev_shares > 0 else (UNCHANGED, None)
    pct = (curr_shares - prev_shares) / prev_shares
    if abs(pct) < UNCHANGED_THRESHOLD:
        return UNCHANGED, pct
    return (INCREASED if pct > 0 else DECREASED), pct


def _price(position: Position | None) -> float | None:
    if position is None or position.shares <= 0:
        return None
    return position.value_usd / position.shares


def compare_position(prev: Position | None, curr: Position | None) -> Change:
    base = curr or prev
    assert base is not None
    prev_shares = prev.shares if prev else 0
    curr_shares = curr.shares if curr else 0
    status, pct = classify(prev_shares, curr_shares)
    split = prev is not None and curr is not None and is_likely_split(prev, curr)
    flow: int | None = None
    if base.is_stock and not split:
        price = _price(curr) if curr is not None and curr.shares > 0 else _price(prev)
        if price is not None:
            flow = round((curr_shares - prev_shares) * price)
    return Change(
        cusip=base.cusip,
        share_type=base.share_type,
        put_call=base.put_call,
        issuer=(curr or prev or base).issuer,
        status=status,
        prev_shares=prev_shares,
        curr_shares=curr_shares,
        prev_value_usd=prev.value_usd if prev else 0,
        curr_value_usd=curr.value_usd if curr else 0,
        pct_change=pct,
        est_flow_usd=flow,
        split_flag=split,
    )


def compare(prev: Mapping[Key, Position], curr: Mapping[Key, Position]) -> list[Change]:
    """Changes for every position held in either quarter, in key order."""
    return [compare_position(prev.get(k), curr.get(k)) for k in sorted(set(prev) | set(curr))]
