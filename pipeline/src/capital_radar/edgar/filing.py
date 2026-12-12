"""One 13F filing folder: its index, primary document and information table."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from capital_radar import xmlutil

ARCHIVES = "https://www.sec.gov/Archives/edgar/data"

RESTATEMENT = "RESTATEMENT"
NEW_HOLDINGS = "NEW HOLDINGS"


class FilingError(RuntimeError):
    """A filing folder is missing a required document."""


@dataclass(frozen=True)
class PrimaryDoc:
    report_type: str | None
    period: date | None
    is_amendment: bool
    amendment_type: str | None
    table_entry_total: int | None
    table_value_total: int | None

    @property
    def has_holdings(self) -> bool:
        """Notices point to another manager's report and hold no positions."""
        return self.report_type is None or "NOTICE" not in self.report_type.upper()


def folder_url(cik: int, accession: str) -> str:
    return f"{ARCHIVES}/{cik}/{accession.replace('-', '')}"


def list_documents(index_json: bytes) -> list[str]:
    data = json.loads(index_json)
    items = data.get("directory", {}).get("item", [])
    return [str(item["name"]) for item in items if "name" in item]


def _parse_period(value: str | None) -> date | None:
    if not value:
        return None
    for fmt in ("%m-%d-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(Decimal(value.replace(",", "")))
    except InvalidOperation:
        return None


def parse_primary_doc(data: bytes) -> PrimaryDoc:
    root = xmlutil.parse(data)
    amendment = xmlutil.text(root, "isAmendment")
    amendment_type = xmlutil.text(root, "amendmentType")
    return PrimaryDoc(
        report_type=xmlutil.text(root, "reportType"),
        period=_parse_period(xmlutil.text(root, "reportCalendarOrQuarter")),
        is_amendment=(amendment or "").lower() in {"true", "y", "yes", "1"},
        amendment_type=amendment_type.upper() if amendment_type else None,
        table_entry_total=_int(xmlutil.text(root, "tableEntryTotal")),
        table_value_total=_int(xmlutil.text(root, "tableValueTotal")),
    )


def pick_documents(
    names: list[str], fetch: Callable[[str], bytes], base_url: str
) -> tuple[bytes, bytes | None]:
    """Return (primary_doc.xml, information table) chosen by content, not file name.

    The primary document is the XML whose root is `edgarSubmission`; the
    information table is the XML whose root is `informationTable`.
    """
    primary: bytes | None = None
    table: bytes | None = None
    xml_names = sorted(
        (n for n in names if n.lower().endswith(".xml")),
        key=lambda n: (n.lower() != "primary_doc.xml", n),
    )
    for name in xml_names:
        data = fetch(f"{base_url}/{name}")
        kind = xmlutil.root_name(data)
        if kind == "edgarsubmission" and primary is None:
            primary = data
        elif kind == "informationtable" and table is None:
            table = data
        if primary is not None and table is not None:
            break
    if primary is None:
        raise FilingError(f"{base_url}: no primary document")
    return primary, table
