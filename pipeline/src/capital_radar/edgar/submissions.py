"""SEC submissions API (`data.sec.gov/submissions/CIK##########.json`)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from capital_radar.edgar.form_index import HOLDINGS_FORMS

SUBMISSIONS_BASE = "https://data.sec.gov/submissions/"


@dataclass(frozen=True)
class FilingRef:
    cik: int
    accession: str
    form: str
    filed_date: date
    report_date: date | None


def submissions_url(cik: int) -> str:
    return f"{SUBMISSIONS_BASE}CIK{cik:010d}.json"


def _rows(block: Mapping[str, Any]) -> Iterator[dict[str, str]]:
    keys = ("accessionNumber", "form", "filingDate", "reportDate")
    columns = [block.get(k, []) for k in keys]
    for values in zip(*columns, strict=False):
        yield dict(zip(keys, values, strict=True))


def _parse_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def iter_holdings_filings(
    cik: int, fetch_json: Callable[[str], Mapping[str, Any]]
) -> Iterator[FilingRef]:
    """Every 13F-HR and 13F-HR/A filing of a filer, including older pages.

    13F-NT notices hold no positions and are skipped.
    """
    root = fetch_json(submissions_url(cik))
    filings = root.get("filings", {})
    blocks: list[Mapping[str, Any]] = [filings.get("recent", {})]
    for page in filings.get("files", []):
        blocks.append(fetch_json(SUBMISSIONS_BASE + page["name"]))
    seen: set[str] = set()
    for block in blocks:
        for row in _rows(block):
            if row["form"] not in HOLDINGS_FORMS or row["accessionNumber"] in seen:
                continue
            seen.add(row["accessionNumber"])
            yield FilingRef(
                cik=cik,
                accession=row["accessionNumber"],
                form=row["form"],
                filed_date=date.fromisoformat(row["filingDate"]),
                report_date=_parse_date(row.get("reportDate")),
            )


def loads(data: bytes) -> Mapping[str, Any]:
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value
