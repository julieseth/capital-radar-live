"""CUSIP-to-ticker mapping and SIC-based sectors."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import httpx

from capital_radar import db
from capital_radar.figi import FigiClient, FigiMatch, id_type, pick_listing
from capital_radar.http import RateLimiter
from capital_radar.pipeline import refresh_sectors
from capital_radar.sectors import (
    OTHER,
    form10_date,
    load_ranges,
    sec_ticker,
    sector_for_sic,
    sic_from_submissions,
    ticker_to_cik,
)


def test_figi_batches_and_keeps_unmapped_cusips() -> None:
    bodies: list[list[dict[str, str]]] = []
    headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        jobs = json.loads(request.content)
        bodies.append(jobs)
        headers.append(request.headers.get("X-OPENFIGI-APIKEY"))
        out: list[dict[str, object]] = []
        for job in jobs:
            if job["idValue"].startswith("0"):
                out.append(
                    {
                        "data": [
                            {"ticker": "XMPL", "exchCode": "LN", "name": "EXAMPLE (LONDON)"},
                            {"ticker": "XMPL", "exchCode": "US", "name": "EXAMPLE TECH INC"},
                        ]
                    }
                )
            else:
                out.append({"warning": "No identifier found."})
        return httpx.Response(200, json=out)

    no_wait = RateLimiter(1e9, clock=lambda: 0.0, sleep=lambda _s: None)
    client = FigiClient(None, transport=httpx.MockTransport(handler), limiter=no_wait)
    cusips = [f"{i:09d}" for i in range(15)] + ["99999Z101"]
    got: list[FigiMatch] = []
    client.map_cusips(cusips, got.extend)
    assert [len(b) for b in bodies] == [10, 6]  # keyless batches hold 10 jobs
    assert all(h is None for h in headers)
    assert got[0] == FigiMatch("000000000", "XMPL", "EXAMPLE TECH INC")
    assert got[-1] == FigiMatch("99999Z101", None, None)

    keyed = FigiClient("k", transport=httpx.MockTransport(handler), limiter=no_wait)
    assert keyed.batch_size == 100


def test_pick_listing_takes_only_us_listings() -> None:
    assert pick_listing([{"exchCode": "GR"}, {"exchCode": "US"}]) == {"exchCode": "US"}
    assert pick_listing([{"exchCode": "UN"}, {"exchCode": "US"}]) == {"exchCode": "US"}
    assert pick_listing([{"exchCode": "LN"}, {"exchCode": "UQ"}]) == {"exchCode": "UQ"}
    # A delisted US stock with only a London line (ticker like "EAGBP") stays unmapped.
    assert pick_listing([{"exchCode": "LN", "ticker": "EAGBP"}]) is None
    assert pick_listing([]) is None


def test_sic_ranges() -> None:
    ranges = load_ranges()
    assert sector_for_sic(2834, ranges) == "Health Care"  # pharmaceutical preparations
    assert sector_for_sic(2800, ranges) == "Materials"  # chemicals
    assert sector_for_sic(3674, ranges) == "Information Technology"  # semiconductors
    assert sector_for_sic(7372, ranges) == "Information Technology"  # prepackaged software
    assert sector_for_sic(6022, ranges) == "Financials"  # state commercial banks
    # Health insurers (Centene's SIC) follow GICS into Health Care, not Financials.
    assert sector_for_sic(6324, ranges) == "Health Care"
    assert sector_for_sic(6311, ranges) == "Financials"  # life insurance stays
    assert sector_for_sic(6798, ranges) == "Real Estate"  # REITs
    assert sector_for_sic(1311, ranges) == "Energy"  # crude petroleum and natural gas
    assert sector_for_sic(4911, ranges) == "Utilities"
    assert sector_for_sic(5961, ranges) == "Consumer Discretionary"  # catalog and mail-order
    assert sector_for_sic(9999, ranges) == OTHER
    assert sector_for_sic(None, ranges) == OTHER


def test_ticker_lookup_and_sic_parsing() -> None:
    table = ticker_to_cik({"0": {"cik_str": 900001, "ticker": "XMPL-B", "title": "Example"}})
    assert table[sec_ticker("XMPL/B")] == 900001
    assert sec_ticker("xmpl.b") == "XMPL-B"
    assert sic_from_submissions({"sic": "3674"}) == 3674
    assert sic_from_submissions({"sic": ""}) is None


def test_form10_date_is_the_latest_registration() -> None:
    subs = {
        "filings": {
            "recent": {
                "form": ["8-K", "10-12B/A", "10-12B", "S-1"],
                "filingDate": ["2026-07-01", "2026-06-08", "2026-03-03", "2025-01-02"],
            }
        }
    }
    assert form10_date(subs) == date(2026, 6, 8)
    assert (
        form10_date({"filings": {"recent": {"form": ["S-1"], "filingDate": ["2026-05-20"]}}})
        is None
    )


def test_refresh_sectors_applies_mapping_changes_without_sec_requests() -> None:
    conn = db.connect(":memory:")
    with conn:
        conn.executemany(
            "INSERT INTO securities (cusip, ticker, name, sector, sic, figi_checked, "
            "sector_checked) VALUES (?, ?, ?, ?, ?, 'x', ?)",
            [
                # Mapped before health insurers moved to Health Care.
                ("15135B101", "CNC", "CENTENE CORP", "Financials", 6324, "x"),
                ("000000AA0", "BNK", "A BANK", "Financials", 6022, "x"),
                # Not checked yet: map_sectors handles it, refresh leaves it alone.
                ("000000BB0", "NEW", "NEW CO", None, None, None),
            ],
        )
    assert refresh_sectors(conn) == 1
    sectors = dict(conn.execute("SELECT ticker, sector FROM securities").fetchall())
    assert sectors == {"CNC": "Health Care", "BNK": "Financials", "NEW": None}
    assert refresh_sectors(conn) == 0


def test_cins_numbers_are_sent_as_cins() -> None:
    # Real identifiers: Roivant (Bermuda) and SharkNinja (Cayman Islands) have CINS
    # numbers, which OpenFIGI does not find as ID_CUSIP.
    assert id_type("G76279101") == "ID_CINS"
    assert id_type("G8068L108") == "ID_CINS"
    assert id_type("037833100") == "ID_CUSIP"
    assert id_type("15135B101") == "ID_CUSIP"  # a letter later on does not matter

    def handler(request: httpx.Request) -> httpx.Response:
        out: list[dict[str, object]] = []
        for job in json.loads(request.content):
            if job["idType"] == "ID_CINS" and job["idValue"] == "G76279101":
                out.append({"data": [{"ticker": "ROIV", "exchCode": "US", "name": "ROIVANT"}]})
            else:
                out.append({"warning": "No identifier found."})
        return httpx.Response(200, json=out)

    no_wait = RateLimiter(1e9, clock=lambda: 0.0, sleep=lambda _s: None)
    client = FigiClient(None, transport=httpx.MockTransport(handler), limiter=no_wait)
    got: list[FigiMatch] = []
    client.map_cusips(["G76279101"], got.extend)
    assert got == [FigiMatch("G76279101", "ROIV", "ROIVANT")]


def test_migration_requeues_cins_numbers_without_a_ticker(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite"
    conn = db.connect(path)
    with conn:
        conn.executemany(
            "INSERT INTO securities (cusip, ticker, name, sector, figi_checked, sector_checked) "
            "VALUES (?, ?, ?, ?, 'x', 'x')",
            [
                ("G76279101", None, None, "Other"),  # CINS, missed: queue again
                ("G0750C108", "AXTA", "AXALTA", "Materials"),  # CINS, mapped: keep
                ("99999Z101", None, None, "Other"),  # CUSIP, genuinely unmapped: keep
            ],
        )
        conn.execute("PRAGMA user_version = 2")
    conn.close()
    conn = db.connect(path)
    checked = dict(conn.execute("SELECT cusip, figi_checked FROM securities").fetchall())
    assert checked == {"G76279101": None, "G0750C108": "x", "99999Z101": "x"}
    # Already at version 3: nothing is queued again.
    conn.execute("UPDATE securities SET figi_checked = 'y'")
    conn.commit()
    conn.close()
    conn = db.connect(path)
    assert {r[0] for r in conn.execute("SELECT figi_checked FROM securities")} == {"y"}
