"""EDGAR quarterly full index (`full-index/YYYY/QTRn/form.idx`)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date

from capital_radar.quarters import Quarter

HOLDINGS_FORMS = frozenset({"13F-HR", "13F-HR/A"})

# The full index writes dates as YYYY-MM-DD, the daily index as YYYYMMDD.
_TAIL = re.compile(r"\s+(\d{1,10})\s+(\d{4}-?\d{2}-?\d{2})\s+(\S+)\s*$")


@dataclass(frozen=True)
class IndexEntry:
    form: str
    company: str
    cik: int
    filed: date
    path: str


def _date(value: str) -> date:
    digits = value.replace("-", "")
    return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def form_index_url(quarter: Quarter) -> str:
    return f"https://www.sec.gov/Archives/edgar/full-index/{quarter.year}/QTR{quarter.q}/form.idx"


def parse_form_index(
    lines: Iterable[str], forms: frozenset[str] = HOLDINGS_FORMS
) -> Iterator[IndexEntry]:
    """Yield rows whose form type is in `forms`. Header lines are skipped."""
    in_body = False
    for line in lines:
        if not in_body:
            in_body = line.startswith("-----")
            continue
        form, _, rest = line.partition(" ")
        if form not in forms:
            continue
        match = _TAIL.search(rest)
        if match is None:
            continue
        yield IndexEntry(
            form=form,
            company=rest[: match.start()].strip(),
            cik=int(match.group(1)),
            filed=_date(match.group(2)),
            path=match.group(3),
        )
