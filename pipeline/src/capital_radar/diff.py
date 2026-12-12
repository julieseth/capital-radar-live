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

Corporate actions, which a 13F diff would otherwise show as trades:
- CUSIP change: within one institution, a position that disappears and one
  that appears in the same quarter are linked as one continuing position when
  their CUSIPs share the 6-character issuer code, or their issuer names match
  after normalization. Only an unambiguous match is linked.
- Likely acquisition: at least 75% of a stock's prior holders (and at least 4)
  exit it in the same quarter.
- Likely spin-off: a brand-new security (no tracked institution held it the
  quarter before) that at least 4 institutions open, where at least 75% of
  them held one parent stock the quarter before with new shares within 5% of
  a common ratio to their parent shares (a pro-rata distribution). An IPO has
  no such parent and an index addition is usually held by someone already, so
  both still count as buying.
Flagged acquisition and spin-off rows, like splits, are left out of buy and
sell counts and have no flow.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace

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

CUSIP_CHANGE = "cusip_change"
ACQUISITION = "acquisition"
SPIN_OFF = "spin_off"
_EXCLUDED_ACTIONS = frozenset({ACQUISITION, SPIN_OFF})

CORP_ACTION_SHARE = 0.75
CORP_ACTION_MIN_HOLDERS = 4
SPIN_RATIO_TOLERANCE = 0.05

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
    prev_cusip: str | None = None  # set when linked across a CUSIP change
    corp_action: str | None = None  # cusip_change, acquisition or spin_off

    @property
    def is_stock(self) -> bool:
        return self.share_type == "SH" and not self.put_call

    @property
    def is_trade(self) -> bool:
        """A stock row that may count as buying or selling."""
        return self.is_stock and not self.split_flag and self.corp_action not in _EXCLUDED_ACTIONS

    @property
    def counts_as_buy(self) -> bool:
        return self.is_trade and self.status in {NEW, INCREASED}

    @property
    def counts_as_sell(self) -> bool:
        return self.is_trade and self.status in {DECREASED, EXITED}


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


_NAME_NOISE = frozenset(
    [
        "THE",
        "INC",
        "CORP",
        "CORPORATION",
        "CO",
        "COMPANY",
        "LTD",
        "LIMITED",
        "PLC",
        "NV",
        "SA",
        "AG",
        "HOLDINGS",
        "HOLDING",
        "GROUP",
        "NEW",
        "COM",
        "CL",
        "CLASS",
        "SHS",
        "ORD",
    ]
)


def issuer_key(name: str) -> str:
    """Issuer name without punctuation, legal suffixes, share-class words or spaces.

    "Exxon Mobil Corp" and "ExxonMobil Holdings Corp" both become EXXONMOBIL;
    "Viper Energy Inc-Cl A" becomes VIPERENERGY.
    """
    words = re.sub(r"[^A-Z0-9]+", " ", name.upper()).split()
    kept = [
        w
        for i, w in enumerate(words)
        if w not in _NAME_NOISE and not (len(w) == 1 and i > 0 and words[i - 1] in {"CL", "CLASS"})
    ]
    return "".join(kept)


def _link_cusip_changes(
    prev: Mapping[Key, Position], curr: Mapping[Key, Position]
) -> dict[Key, Key]:
    """Map a vanished position's key to the new key that continues it."""
    gone = sorted(k for k in prev if k not in curr)
    added = sorted(k for k in curr if k not in prev)
    links: dict[Key, Key] = {}
    used: set[Key] = set()
    for old in gone:
        same_kind = [k for k in added if k[1:] == old[1:] and k not in used]
        by_code = [k for k in same_kind if k[0][:6] == old[0][:6]]
        name = issuer_key(prev[old].issuer)
        by_name = [k for k in same_kind if name and issuer_key(curr[k].issuer) == name]
        for tier in (by_code, by_name):
            if len(tier) == 1:
                links[old] = tier[0]
                used.add(tier[0])
                break
            if tier:
                break  # ambiguous: leave unlinked
    return links


def compare(prev: Mapping[Key, Position], curr: Mapping[Key, Position]) -> list[Change]:
    """Changes for every position held in either quarter, in key order."""
    links = _link_cusip_changes(prev, curr)
    linked_new = set(links.values())
    out: list[Change] = []
    for k in sorted(set(prev) | set(curr)):
        if k in links:
            change = compare_position(prev[k], curr[links[k]])
            out.append(replace(change, prev_cusip=k[0], corp_action=CUSIP_CHANGE))
        elif k not in linked_new:
            out.append(compare_position(prev.get(k), curr.get(k)))
    return out


def _excluded(change: Change, action: str) -> Change:
    return replace(change, corp_action=action, est_flow_usd=None)


def flag_corporate_actions(by_cik: Mapping[int, list[Change]]) -> dict[int, list[Change]]:
    """Flag likely acquisitions and spin-offs across all institutions of one quarter."""
    holders_prev: dict[str, set[int]] = defaultdict(set)
    exited: dict[str, set[int]] = defaultdict(set)
    opened: dict[str, set[int]] = defaultdict(set)
    prev_shares: dict[int, dict[str, int]] = defaultdict(dict)
    new_shares: dict[tuple[int, str], int] = {}
    for cik, changes in by_cik.items():
        for c in changes:
            if not c.is_stock or c.split_flag or c.corp_action:
                continue
            if c.prev_shares > 0:
                holders_prev[c.cusip].add(cik)
                prev_shares[cik][c.cusip] = c.prev_shares
            if c.status == EXITED:
                exited[c.cusip].add(cik)
            elif c.status == NEW:
                opened[c.cusip].add(cik)
                new_shares[(cik, c.cusip)] = c.curr_shares

    acquired = {
        cusip
        for cusip, holders in holders_prev.items()
        if len(holders) >= CORP_ACTION_MIN_HOLDERS
        and len(exited[cusip]) >= CORP_ACTION_SHARE * len(holders)
    }
    spun = {
        cusip
        for cusip, ciks in opened.items()
        if len(ciks) >= CORP_ACTION_MIN_HOLDERS
        and not holders_prev.get(cusip)
        and _has_parent(cusip, ciks, prev_shares, new_shares)
    }

    out: dict[int, list[Change]] = {}
    for cik, changes in by_cik.items():
        flagged: list[Change] = []
        for c in changes:
            if c.is_stock and not c.corp_action and c.status == EXITED and c.cusip in acquired:
                c = _excluded(c, ACQUISITION)
            elif c.is_stock and not c.corp_action and c.status == NEW and c.cusip in spun:
                c = _excluded(c, SPIN_OFF)
            flagged.append(c)
        out[cik] = flagged
    return out


def _has_parent(
    cusip: str,
    ciks: set[int],
    prev_shares: Mapping[int, Mapping[str, int]],
    new_shares: Mapping[tuple[int, str], int],
) -> bool:
    """Is there a stock the new holders all held, with shares in a constant ratio?"""
    need = CORP_ACTION_SHARE * len(ciks)
    common: dict[str, int] = defaultdict(int)
    for cik in ciks:
        for parent in prev_shares.get(cik, {}):
            common[parent] += 1
    for parent, count in common.items():
        if parent == cusip or count < need:
            continue
        ratios = [
            new_shares[(cik, cusip)] / prev_shares[cik][parent]
            for cik in ciks
            if parent in prev_shares.get(cik, {})
        ]
        median = statistics.median(ratios)
        close = sum(1 for r in ratios if abs(r - median) <= SPIN_RATIO_TOLERANCE * median)
        if median > 0 and close >= need:
            return True
    return False
