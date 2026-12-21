"""Pipeline steps: fetch filings, rebuild holdings, diff quarters, map securities."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from itertools import pairwise
from typing import Any

from capital_radar import db
from capital_radar.amendments import FiledTable, effective_rows
from capital_radar.diff import Change, compare, flag_corporate_actions
from capital_radar.edgar import filing as edgar_filing
from capital_radar.edgar.submissions import iter_holdings_filings, loads, submissions_url
from capital_radar.figi import FigiClient, FigiMatch
from capital_radar.http import NotFoundError, SecClient
from capital_radar.infotable import Position, Row, aggregate, parse_info_table
from capital_radar.quarters import PeriodError, Quarter, check_period
from capital_radar.sectors import (
    COMPANY_TICKERS_URL,
    form10_date,
    load_ranges,
    sec_ticker,
    sector_for_sic,
    sic_from_submissions,
    ticker_to_cik,
)
from capital_radar.watchlist import Institution

log = logging.getLogger(__name__)


def fetch_json(client: SecClient, url: str, max_age: float | None = None) -> Mapping[str, Any]:
    return loads(client.get(url, max_age=max_age))


def sync_institutions(conn: sqlite3.Connection, institutions: Iterable[Institution]) -> None:
    for inst in institutions:
        if inst.cik is None:
            continue
        conn.execute(
            "INSERT INTO institutions (cik, label, category, edgar_name) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (cik) DO UPDATE SET label = excluded.label, "
            "category = excluded.category, edgar_name = excluded.edgar_name",
            (inst.cik, inst.label, inst.category, inst.edgar_name),
        )
    conn.commit()


def fetch_filings(
    conn: sqlite3.Connection,
    client: SecClient,
    institutions: Iterable[Institution],
    quarters: Iterable[Quarter],
    *,
    fresh: bool = False,
) -> int:
    """Download every new 13F-HR / 13F-HR/A for the given quarters.

    Each filing is committed in its own transaction, and filings already in
    the database are skipped, so an interrupted backfill resumes where it
    stopped. With `fresh`, each filer's submissions list is downloaded again
    instead of read from the cache (scheduled runs: a filing was just seen in
    the index or feed). Returns the number of new filings stored.
    """
    max_age = 0.0 if fresh else None
    wanted = {q.period for q in quarters}
    known = {r[0] for r in conn.execute("SELECT accession FROM filings")}
    new = 0
    for inst in institutions:
        if inst.cik is None:
            continue
        refs = list(iter_holdings_filings(inst.cik, lambda u: fetch_json(client, u, max_age)))
        for ref in refs:
            if ref.accession in known:
                continue
            # The submissions API's reportDate is the quarter the filing covers.
            if ref.report_date is not None and ref.report_date not in wanted:
                continue
            base = edgar_filing.folder_url(ref.cik, ref.accession)
            try:
                names = edgar_filing.list_documents(client.get(f"{base}/index.json"))
                primary_xml, table_xml = edgar_filing.pick_documents(names, client.get, base)
            except (NotFoundError, edgar_filing.FilingError) as exc:
                log.warning("skipping %s: %s", ref.accession, exc)
                continue
            primary = edgar_filing.parse_primary_doc(primary_xml)
            period = ref.report_date or primary.period
            if period is None or period not in wanted:
                continue
            try:
                check_period(period)
            except PeriodError as exc:
                log.warning("skipping %s: %s", ref.accession, exc)
                continue
            rows = list(parse_info_table(table_xml)) if table_xml and primary.has_holdings else []
            _store_filing(
                conn, ref.accession, ref.cik, ref.form, period, ref.filed_date, primary, rows
            )
            known.add(ref.accession)
            new += 1
            log.info("stored %s %s %s (%d rows)", inst.label, ref.form, period, len(rows))
    return new


def _store_filing(
    conn: sqlite3.Connection,
    accession: str,
    cik: int,
    form: str,
    period: date,
    filed: date,
    primary: edgar_filing.PrimaryDoc,
    rows: list[Row],
) -> None:
    with conn:
        conn.execute(
            "INSERT INTO filings (accession, cik, form, period, filed_date, amendment_type, "
            "report_type, table_entry_total, table_value_total, row_count) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                accession,
                cik,
                form,
                period.isoformat(),
                filed.isoformat(),
                primary.amendment_type,
                primary.report_type,
                primary.table_entry_total,
                primary.table_value_total,
                len(rows),
            ),
        )
        conn.executemany(
            "INSERT INTO filing_rows (accession, seq, issuer, title_of_class, cusip, value_usd, "
            "amount, share_type, put_call) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    accession,
                    i,
                    r.issuer,
                    r.title_of_class,
                    r.cusip,
                    r.value_usd,
                    r.amount,
                    r.share_type,
                    r.put_call,
                )
                for i, r in enumerate(rows)
            ],
        )


def _holdings_filings(conn: sqlite3.Connection) -> dict[tuple[int, str], list[sqlite3.Row]]:
    """Filings that carry holdings, grouped by (cik, period). Notices are left out."""
    grouped: dict[tuple[int, str], list[sqlite3.Row]] = defaultdict(list)
    for f in conn.execute("SELECT * FROM filings ORDER BY accession"):
        if f["report_type"] and "NOTICE" in f["report_type"].upper():
            continue
        grouped[(f["cik"], f["period"])].append(f)
    return grouped


def _filed_table(conn: sqlite3.Connection, f: sqlite3.Row) -> FiledTable:
    rows = [
        Row(
            r["issuer"],
            r["title_of_class"],
            r["cusip"],
            r["value_usd"],
            r["amount"],
            r["share_type"],
            r["put_call"],
        )
        for r in conn.execute(
            "SELECT * FROM filing_rows WHERE accession = ? ORDER BY seq", (f["accession"],)
        )
    ]
    return FiledTable(
        accession=f["accession"],
        filed_date=date.fromisoformat(f["filed_date"]),
        form=f["form"],
        amendment_type=f["amendment_type"],
        rows=rows,
    )


def build_holdings(conn: sqlite3.Connection) -> int:
    """Recompute every (institution, quarter) position from stored filings.

    One (institution, quarter) is loaded at a time to keep memory small.
    """
    grouped = _holdings_filings(conn)
    count = 0
    with conn:
        conn.execute("DELETE FROM holdings")
        for (cik, period), filings in sorted(grouped.items()):
            tables = [_filed_table(conn, f) for f in filings]
            positions = aggregate(effective_rows(tables))
            conn.executemany(
                "INSERT INTO holdings (cik, period, cusip, share_type, put_call, issuer, "
                "title_of_class, shares, value_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        cik,
                        period,
                        p.cusip,
                        p.share_type,
                        p.put_call,
                        p.issuer,
                        p.title_of_class,
                        p.shares,
                        p.value_usd,
                    )
                    for p in positions.values()
                ],
            )
            count += len(positions)
    return count


def disclosed_periods(conn: sqlite3.Connection) -> set[tuple[int, str]]:
    """(cik, period) pairs whose filings disclose holdings worth more than $0.

    A quarter filed with only a placeholder table (whole portfolio under
    confidential treatment, typically published a year later as a NEW
    HOLDINGS amendment) is withheld, not empty: comparing against it would
    turn every position into a false exit or a false new position.
    """
    return {
        (r[0], r[1])
        for r in conn.execute(
            "SELECT cik, period FROM holdings GROUP BY cik, period HAVING SUM(value_usd) > 0"
        )
    }


def _positions(
    conn: sqlite3.Connection, cik: int, period: str
) -> dict[tuple[str, str, str], Position]:
    out: dict[tuple[str, str, str], Position] = {}
    for r in conn.execute("SELECT * FROM holdings WHERE cik = ? AND period = ?", (cik, period)):
        p = Position(
            r["cusip"],
            r["share_type"],
            r["put_call"],
            r["issuer"],
            r["title_of_class"],
            r["shares"],
            r["value_usd"],
        )
        out[p.key] = p
    return out


def compute_changes(conn: sqlite3.Connection, quarters: list[Quarter]) -> int:
    """Recompute changes for each quarter that has a previous quarter in range.

    An institution is compared only when it disclosed holdings for both
    quarters, so a missing, late or withheld filing never shows up as a wave
    of exits.
    """
    filed = disclosed_periods(conn)
    form10 = {
        r[0]: date.fromisoformat(r[1])
        for r in conn.execute(
            "SELECT cusip, form10_date FROM securities WHERE form10_date IS NOT NULL"
        )
    }
    count = 0
    with conn:
        conn.execute("DELETE FROM changes")
        for prev_q, curr_q in pairwise(quarters):
            prev_p, curr_p = prev_q.period.isoformat(), curr_q.period.isoformat()
            ciks = sorted(c for c, p in filed if p == curr_p and (c, prev_p) in filed)
            by_cik: dict[int, list[Change]] = {
                cik: compare(_positions(conn, cik, prev_p), _positions(conn, cik, curr_p))
                for cik in ciks
            }
            for cik, changes in sorted(
                flag_corporate_actions(by_cik, curr_q.period, form10).items()
            ):
                conn.executemany(
                    "INSERT INTO changes (cik, period, cusip, share_type, put_call, issuer, "
                    "status, prev_shares, curr_shares, prev_value_usd, curr_value_usd, pct_change, "
                    "est_flow_usd, split_flag, prev_cusip, corp_action) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            cik,
                            curr_p,
                            c.cusip,
                            c.share_type,
                            c.put_call,
                            c.issuer,
                            c.status,
                            c.prev_shares,
                            c.curr_shares,
                            c.prev_value_usd,
                            c.curr_value_usd,
                            c.pct_change,
                            c.est_flow_usd,
                            int(c.split_flag),
                            c.prev_cusip,
                            c.corp_action,
                        )
                        for c in changes
                    ],
                )
                count += len(changes)
    return count


def map_tickers(conn: sqlite3.Connection, figi: FigiClient) -> int:
    """Map every unmapped CUSIP held as shares. Each batch is committed."""
    pending = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT h.cusip FROM holdings h LEFT JOIN securities s ON s.cusip = h.cusip "
            "WHERE h.share_type = 'SH' AND s.figi_checked IS NULL ORDER BY h.cusip"
        )
    ]

    def store(batch: list[FigiMatch]) -> None:
        with conn:
            conn.executemany(
                "INSERT INTO securities (cusip, ticker, name, figi_checked) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (cusip) DO UPDATE SET ticker = excluded.ticker, "
                "name = excluded.name, figi_checked = excluded.figi_checked",
                [(m.cusip, m.ticker, m.name, db.now_iso()) for m in batch],
            )
        log.info("mapped %d CUSIPs", len(batch))

    if pending:
        figi.map_cusips(pending, store)
    return len(pending)


def refresh_sectors(conn: sqlite3.Connection) -> int:
    """Re-derive sectors from stored SIC codes, so edits to sic_sectors.json apply
    to securities checked earlier without another SEC request. Returns rows changed."""
    ranges = load_ranges()
    changed = 0
    with conn:
        for row in list(
            conn.execute(
                "SELECT cusip, sic, sector FROM securities WHERE sector_checked IS NOT NULL"
            )
        ):
            sector = sector_for_sic(row["sic"], ranges)
            if sector != row["sector"]:
                conn.execute(
                    "UPDATE securities SET sector = ? WHERE cusip = ?", (sector, row["cusip"])
                )
                changed += 1
    return changed


def map_sectors(conn: sqlite3.Connection, client: SecClient) -> int:
    """Sector for every ticker not yet checked, from the issuer's SEC SIC code."""
    refreshed = refresh_sectors(conn)
    if refreshed:
        log.info("re-derived %d sectors from stored SIC codes", refreshed)
    pending = list(
        conn.execute(
            "SELECT cusip, ticker FROM securities "
            "WHERE ticker IS NOT NULL AND sector_checked IS NULL"
        )
    )
    if not pending:
        return 0
    ranges = load_ranges()
    ciks = ticker_to_cik(json.loads(client.get(COMPANY_TICKERS_URL)))
    info_by_cik: dict[int, tuple[int | None, date | None]] = {}
    for row in pending:
        cik = ciks.get(sec_ticker(row["ticker"]))
        sic: int | None = None
        registered: date | None = None
        if cik is not None:
            if cik not in info_by_cik:
                try:
                    subs = fetch_json(client, submissions_url(cik))
                    info_by_cik[cik] = (sic_from_submissions(subs), form10_date(subs))
                except NotFoundError:
                    info_by_cik[cik] = (None, None)
            sic, registered = info_by_cik[cik]
        with conn:
            conn.execute(
                "UPDATE securities SET sic = ?, sector = ?, form10_date = ?, sector_checked = ? "
                "WHERE cusip = ?",
                (
                    sic,
                    sector_for_sic(sic, ranges),
                    registered.isoformat() if registered else None,
                    db.now_iso(),
                    row["cusip"],
                ),
            )
    return len(pending)
