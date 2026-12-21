"""Fetch -> holdings -> changes, end to end against a fake EDGAR."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from conftest import fixture

from capital_radar import db
from capital_radar.http import RateLimiter, SecClient
from capital_radar.pipeline import (
    build_holdings,
    compute_changes,
    fetch_filings,
    sync_institutions,
)
from capital_radar.quarters import Quarter
from capital_radar.watchlist import Institution

CIK = 900010
QUARTERS = [Quarter(2026, 2), Quarter(2026, 3)]
ORIGINAL_Q3 = "000090001026000008"
AMENDMENT_Q3 = "000090001026000009"
ORIGINAL_Q2 = "000090001026000003"


def fake_edgar(requests: list[str]) -> httpx.MockTransport:
    return httpx.MockTransport(edgar_handler(requests))


def edgar_handler(requests: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    tables = {
        ORIGINAL_Q3: "infotable_ns.xml",
        AMENDMENT_Q3: "infotable_prefixed.xml",
        ORIGINAL_Q2: "infotable_plain.xml",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requests.append(url)
        if url.endswith("CIK0000900010.json"):
            return httpx.Response(200, content=fixture("submissions.json"))
        if url.endswith("CIK0000900010-submissions-001.json"):
            return httpx.Response(200, content=fixture("submissions-001.json"))
        folder, name = url.rsplit("/", 2)[-2:]
        if folder not in tables:
            return httpx.Response(404)
        if name == "index.json":
            return httpx.Response(200, content=fixture("filing_index.json"))
        if name == "aaa_cover_letter.xml":
            return httpx.Response(200, content=fixture("cover_letter.xml"))
        if name == "primary_doc.xml":
            doc = "primary_doc_amendment.xml" if folder == AMENDMENT_Q3 else "primary_doc.xml"
            return httpx.Response(200, content=fixture(doc))
        if name == "Form13F_Sept2026.xml":
            return httpx.Response(200, content=fixture(tables[folder]))
        return httpx.Response(404)

    return handler


@pytest.fixture
def conn() -> sqlite3.Connection:
    connection = db.connect(":memory:")
    sync_institutions(
        connection, [Institution("Example Sovereign Fund", "sovereign_wealth", "x", cik=CIK)]
    )
    return connection


def run_fetch(conn: sqlite3.Connection, cache: Path, requests: list[str]) -> int:
    no_wait = RateLimiter(1e9, clock=lambda: 0.0, sleep=lambda _s: None)
    with SecClient(
        "Test test@example.com", cache, transport=fake_edgar(requests), limiter=no_wait
    ) as client:
        inst = Institution("Example Sovereign Fund", "sovereign_wealth", "x", cik=CIK)
        return fetch_filings(conn, client, [inst], QUARTERS)


def test_fetch_stores_only_holdings_filings_in_range(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    assert run_fetch(conn, tmp_path, []) == 3
    rows = conn.execute(
        "SELECT accession, form, period, amendment_type, row_count FROM filings ORDER BY accession"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("0000900010-26-000003", "13F-HR", "2026-06-30", None, 1),
        ("0000900010-26-000008", "13F-HR", "2026-09-30", None, 5),
        ("0000900010-26-000009", "13F-HR/A", "2026-09-30", "NEW HOLDINGS", 1),
    ]


def test_rerun_is_idempotent_and_resumes_from_cache(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    run_fetch(conn, tmp_path, [])
    build_holdings(conn)
    compute_changes(conn, QUARTERS)
    before = [tuple(r) for r in conn.execute("SELECT * FROM changes ORDER BY cusip, put_call")]

    requests: list[str] = []
    assert run_fetch(conn, tmp_path, requests) == 0
    # Only the submissions files are read again (and they are still fresh in the cache).
    assert requests == []
    build_holdings(conn)
    compute_changes(conn, QUARTERS)
    after = [tuple(r) for r in conn.execute("SELECT * FROM changes ORDER BY cusip, put_call")]
    assert before == after


def test_interrupted_backfill_resumes(conn: sqlite3.Connection, tmp_path: Path) -> None:
    run_fetch(conn, tmp_path, [])
    with conn:
        conn.execute("DELETE FROM filing_rows WHERE accession = '0000900010-26-000009'")
        conn.execute("DELETE FROM filings WHERE accession = '0000900010-26-000009'")
    requests: list[str] = []
    assert run_fetch(conn, tmp_path, requests) == 1
    assert requests == []  # everything came from the disk cache


def test_holdings_and_changes(conn: sqlite3.Connection, tmp_path: Path) -> None:
    run_fetch(conn, tmp_path, [])
    build_holdings(conn)
    compute_changes(conn, QUARTERS)
    q3 = {
        (r["cusip"], r["share_type"], r["put_call"]): (r["shares"], r["value_usd"])
        for r in conn.execute("SELECT * FROM holdings WHERE period = '2026-09-30'")
    }
    assert q3 == {
        ("012345AB7", "SH", ""): (6_000, 1_200_000),
        ("012345AB7", "SH", "CALL"): (200, 40_000),
        ("99999Z101", "PRN", ""): (10_000, 10_000),
        ("777777104", "SH", ""): (30, 1_500),
        ("88888C103", "SH", ""): (1_000, 90_000),  # added by the NEW HOLDINGS amendment
    }
    changes = {
        (r["cusip"], r["put_call"]): (r["status"], r["est_flow_usd"])
        for r in conn.execute("SELECT * FROM changes WHERE period = '2026-09-30'")
    }
    assert changes[("88888C103", "")] == ("unchanged", 0)
    assert changes[("012345AB7", "")] == ("new", 1_200_000)
    assert changes[("012345AB7", "CALL")] == ("new", None)
    assert (
        conn.execute("SELECT COUNT(*) FROM changes WHERE period = '2026-06-30'").fetchone()[0] == 0
    )


def test_no_diff_without_a_filing_for_the_previous_quarter(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    run_fetch(conn, tmp_path, [])
    with conn:
        conn.execute("DELETE FROM filing_rows WHERE accession = '0000900010-26-000003'")
        conn.execute("DELETE FROM filings WHERE accession = '0000900010-26-000003'")
    build_holdings(conn)
    assert compute_changes(conn, QUARTERS) == 0


def test_runs_table_records_failures(conn: sqlite3.Connection) -> None:
    def failing_run() -> None:
        with db.run_record(conn, "fetch") as run:
            run["new_filings"] = 2
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        failing_run()
    row = conn.execute("SELECT status, error, new_filings FROM runs").fetchone()
    assert tuple(row) == ("failed", "RuntimeError: boom", 2)
    assert json.dumps(dict(row))  # plain values only
