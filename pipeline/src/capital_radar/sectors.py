"""Sector for a ticker, from SEC data: ticker -> issuer CIK -> SIC code -> sector."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from importlib import resources
from typing import Any

COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
OTHER = "Other"


@dataclass(frozen=True)
class SicRange:
    low: int
    high: int
    sector: str


def load_ranges() -> list[SicRange]:
    raw = resources.files("capital_radar").joinpath("sic_sectors.json").read_text()
    return [SicRange(r["from"], r["to"], r["sector"]) for r in json.loads(raw)["ranges"]]


def sector_for_sic(sic: int | None, ranges: list[SicRange]) -> str:
    if sic is None:
        return OTHER
    for r in ranges:
        if r.low <= sic <= r.high:
            return r.sector
    return OTHER


def sec_ticker(ticker: str) -> str:
    """OpenFIGI writes share classes as BRK/B; SEC's ticker file uses BRK-B."""
    return ticker.upper().replace("/", "-").replace(".", "-").replace(" ", "-")


def ticker_to_cik(company_tickers: Mapping[str, Any]) -> dict[str, int]:
    return {
        str(row["ticker"]).upper(): int(row["cik_str"])
        for row in company_tickers.values()
        if isinstance(row, Mapping) and "ticker" in row and "cik_str" in row
    }


# Registration forms a spun-off company files to list its shares.
SPIN_OFF_FORMS = frozenset({"10-12B", "10-12B/A", "10-12G", "10-12G/A", "20FR12B", "20FR12B/A"})


def form10_date(submissions: Mapping[str, Any]) -> date | None:
    """Latest Form 10 / 20-F registration date in the issuer's recent filings."""
    recent = submissions.get("filings", {}).get("recent", {})
    dates = [
        d
        for f, d in zip(recent.get("form", []), recent.get("filingDate", []), strict=False)
        if f in SPIN_OFF_FORMS
    ]
    return date.fromisoformat(max(dates)) if dates else None


def sic_from_submissions(submissions: Mapping[str, Any]) -> int | None:
    value = submissions.get("sic")
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None
