"""13F information-table parsing and aggregation."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO

from defusedxml import ElementTree as SafeET

from capital_radar.xmlutil import local

SHARES = "SH"
PRINCIPAL = "PRN"

# Filers whose whole table is under confidential treatment submit one dummy
# row ("NA", CUSIP 000000000, value 0). It is not a position.
PLACEHOLDER_CUSIP = "000000000"


@dataclass(frozen=True)
class Row:
    issuer: str
    title_of_class: str
    cusip: str
    value_usd: int
    amount: int
    share_type: str  # SH or PRN
    put_call: str  # "", "PUT" or "CALL"

    @property
    def is_stock(self) -> bool:
        """Only plain share positions count as stock buying or selling."""
        return self.share_type == SHARES and not self.put_call


def normalize_cusip(raw: str) -> str:
    """Upper-case, strip spaces and dashes, and restore dropped leading zeros.

    Filers sometimes write CUSIPs with lower-case letters or without their
    leading zeros (037833100 written as 37833100). A CUSIP longer than 9
    characters is returned unchanged so it can be reported, not silently cut.
    """
    cusip = "".join(raw.split()).replace("-", "").upper()
    if 0 < len(cusip) < 9:
        cusip = cusip.rjust(9, "0")
    return cusip


def _number(value: str | None) -> int:
    if not value:
        return 0
    try:
        return int(Decimal(value.replace(",", "").strip()))
    except InvalidOperation:
        return 0


def _put_call(value: str | None) -> str:
    v = (value or "").strip().upper()
    return v if v in {"PUT", "CALL"} else ""


def parse_info_table(data: bytes) -> Iterator[Row]:
    """Stream rows from an information table without depending on namespaces."""
    fields: dict[str, str] = {}
    depth_in_row = False
    for event, elem in SafeET.iterparse(BytesIO(data), events=("start", "end")):
        name = local(elem.tag)
        if event == "start":
            if name == "infotable":
                fields = {}
                depth_in_row = True
            continue
        if not depth_in_row:
            continue
        if name == "infotable":
            depth_in_row = False
            yield Row(
                issuer=fields.get("nameofissuer", ""),
                title_of_class=fields.get("titleofclass", ""),
                cusip=normalize_cusip(fields.get("cusip", "")),
                value_usd=_number(fields.get("value")),
                amount=_number(fields.get("sshprnamt")),
                share_type=(fields.get("sshprnamttype") or SHARES).upper(),
                put_call=_put_call(fields.get("putcall")),
            )
            elem.clear()
        elif elem.text and elem.text.strip():
            fields.setdefault(name, elem.text.strip())


@dataclass(frozen=True)
class Position:
    cusip: str
    share_type: str
    put_call: str
    issuer: str
    title_of_class: str
    shares: int
    value_usd: int

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.cusip, self.share_type, self.put_call)

    @property
    def is_stock(self) -> bool:
        return self.share_type == SHARES and not self.put_call


def aggregate(rows: Iterable[Row]) -> dict[tuple[str, str, str], Position]:
    """Sum rows by (CUSIP, share type, put/call).

    Filers split one holding across many rows (one per sub-manager or voting
    authority); the aggregate is the institution's total position.
    """
    totals: dict[tuple[str, str, str], Position] = {}
    for row in rows:
        if row.cusip == PLACEHOLDER_CUSIP:
            continue
        key = (row.cusip, row.share_type, row.put_call)
        prev = totals.get(key)
        if prev is None:
            totals[key] = Position(
                row.cusip,
                row.share_type,
                row.put_call,
                row.issuer,
                row.title_of_class,
                row.amount,
                row.value_usd,
            )
        else:
            totals[key] = Position(
                prev.cusip,
                prev.share_type,
                prev.put_call,
                prev.issuer,
                prev.title_of_class,
                prev.shares + row.amount,
                prev.value_usd + row.value_usd,
            )
    return totals
