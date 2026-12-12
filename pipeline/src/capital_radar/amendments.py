"""Combine an institution's filings for one quarter into its effective holdings."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from capital_radar.edgar.filing import NEW_HOLDINGS, RESTATEMENT
from capital_radar.infotable import Row


@dataclass(frozen=True)
class FiledTable:
    accession: str
    filed_date: date
    form: str  # 13F-HR or 13F-HR/A
    amendment_type: str | None
    rows: Sequence[Row]


def effective_rows(filings: Iterable[FiledTable]) -> list[Row]:
    """Apply filings in filing order.

    An original 13F-HR, or an amendment marked RESTATEMENT, replaces everything
    filed before it. An amendment marked NEW HOLDINGS adds its rows. An
    amendment that states no type is treated as a restatement, because a full
    report is the only safe reading of it; such filings are rare.
    """
    ordered = sorted(filings, key=lambda f: (f.filed_date, f.accession))
    rows: list[Row] = []
    for filing in ordered:
        if filing.form == "13F-HR/A" and filing.amendment_type == NEW_HOLDINGS:
            rows.extend(filing.rows)
        elif filing.form == "13F-HR" or filing.amendment_type in {RESTATEMENT, None}:
            rows = list(filing.rows)
    return rows
