"""Golden-file test for the JSON exports.

A small synthetic database (two institutions, three quarters) is exported and
compared file by file with tests/golden/. After an intended change to the
export format, regenerate with `uv run pytest --update-golden` and review the
diff.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from conftest import GOLDEN

from capital_radar import db
from capital_radar.export import export
from capital_radar.infotable import Row
from capital_radar.pipeline import build_holdings, compute_changes, sync_institutions
from capital_radar.quarters import Quarter
from capital_radar.watchlist import Institution

SOV, ENDOW, PENSION, WEALTH = 900010, 900030, 900020, 900040
BASELINE, Q2, Q3 = Quarter(2026, 1), Quarter(2026, 2), Quarter(2026, 3)

A, B, C, D, E = "AAAAAAAA1", "BBBBBBBB2", "CCCCCCCC3", "DDDDDDDD4", "EEEEEEEE5"


def sh(cusip: str, shares: int, value: int, put_call: str = "") -> Row:
    return Row(f"ISSUER {cusip[0]}", "COM", cusip, value, shares, "SH", put_call)


def prn(cusip: str, amount: int, value: int) -> Row:
    return Row(f"ISSUER {cusip[0]}", "NOTE", cusip, value, amount, "PRN", "")


def add_filing(
    conn: sqlite3.Connection,
    cik: int,
    seq: int,
    quarter: Quarter,
    filed: str,
    rows: list[Row],
    cover_value: int | None = None,
) -> None:
    """cover_value: the cover page's tableValueTotal; defaults to the rows' total."""
    accession = f"{cik:010d}-26-{seq:06d}"
    if cover_value is None:
        cover_value = sum(r.value_usd for r in rows)
    with conn:
        conn.execute(
            "INSERT INTO filings (accession, cik, form, period, filed_date, report_type, "
            "table_entry_total, table_value_total, row_count) "
            "VALUES (?, ?, '13F-HR', ?, ?, '13F HOLDINGS REPORT', ?, ?, ?)",
            (accession, cik, quarter.period.isoformat(), filed, len(rows), cover_value, len(rows)),
        )
        conn.executemany(
            "INSERT INTO filing_rows VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


def sample_db() -> sqlite3.Connection:
    conn = db.connect(":memory:")
    sync_institutions(
        conn,
        [
            Institution(
                "Example Sovereign Fund", "sovereign_wealth", "x", SOV, "EXAMPLE SOVEREIGN FUND"
            ),
            Institution("Example College", "endowment", "x", ENDOW, "TRUSTEES OF EXAMPLE COLLEGE"),
            Institution("Example Pension", "public_pension", "x", PENSION, "EXAMPLE PENSION"),
            Institution("Example Wealth Fund", "sovereign_wealth", "x", WEALTH, "EXAMPLE WEALTH"),
        ],
    )
    add_filing(
        conn,
        SOV,
        1,
        BASELINE,
        "2026-05-12",
        [sh(A, 1_000, 100_000), sh(B, 500, 50_000), sh(C, 100, 10_000)],
    )
    add_filing(conn, ENDOW, 1, BASELINE, "2026-05-14", [sh(A, 300, 30_000)])
    # Q2: A splits 2:1, B is sold out, C grows, D is new; the college adds to A.
    add_filing(
        conn,
        SOV,
        2,
        Q2,
        "2026-08-10",
        [sh(A, 2_000, 104_000), sh(C, 150, 18_000), sh(D, 10, 1_000)],
    )
    add_filing(conn, ENDOW, 2, Q2, "2026-08-13", [sh(A, 400, 41_600), prn(E, 5_000, 5_000)])
    # The pension withholds its whole Q2 table under confidential treatment
    # (one placeholder row), so neither Q2 nor Q3 may be compared for it.
    add_filing(conn, PENSION, 1, BASELINE, "2026-05-13", [sh(A, 50, 5_000), sh(B, 80, 8_000)])
    add_filing(conn, PENSION, 2, Q2, "2026-08-12", [Row("NA", "NA", "000000000", 0, 0, "SH", "")])
    add_filing(conn, PENSION, 3, Q3, "2026-11-04", [sh(A, 60, 3_300)])
    # The wealth fund's Q2 table holds only the placeholder row, but its cover
    # page reports $90,000 of holdings: the table is missing, not withheld.
    add_filing(conn, WEALTH, 1, BASELINE, "2026-05-11", [sh(B, 900, 90_000)])
    add_filing(
        conn,
        WEALTH,
        2,
        Q2,
        "2026-08-11",
        [Row("NA", "NA", "000000000", 0, 0, "SH", "")],
        cover_value=90_000,
    )
    # Q3: the college has not filed yet.
    add_filing(
        conn,
        SOV,
        3,
        Q3,
        "2026-11-03",
        [sh(A, 2_000, 110_000), sh(C, 150, 20_000), sh(D, 5, 600), sh(A, 100, 5_000, "CALL")],
    )
    with conn:
        conn.executemany(
            "INSERT INTO securities (cusip, ticker, name, sector, figi_checked) "
            "VALUES (?, ?, ?, ?, 'x')",
            [
                (A, "AAA", "ALPHA CORP", "Information Technology"),
                (B, "BBB", "BETA BANK", "Financials"),
                (C, None, None, None),  # unmapped: keyed by CUSIP
                (D, "DDD/B", "DELTA BIO", "Health Care"),
            ],
        )
    build_holdings(conn)
    compute_changes(conn, [BASELINE, Q2, Q3])
    return conn


def export_sample(out: Path) -> list[Path]:
    return export(sample_db(), [Q2, Q3], out, "2026-12-12T06:00:00+00:00")


def test_exports_match_golden_files(tmp_path: Path, update_golden: bool) -> None:
    out = tmp_path / "exports"
    written = export_sample(out)
    if update_golden:
        shutil.rmtree(GOLDEN, ignore_errors=True)
        shutil.copytree(out, GOLDEN)
    expected = sorted(p.relative_to(GOLDEN) for p in GOLDEN.rglob("*.json"))
    assert sorted(written) == expected
    for rel in expected:
        assert (out / rel).read_text() == (GOLDEN / rel).read_text(), rel


def test_export_is_deterministic(tmp_path: Path) -> None:
    export_sample(tmp_path / "a")
    export_sample(tmp_path / "b")
    for path in (tmp_path / "a").rglob("*.json"):
        assert path.read_bytes() == (tmp_path / "b" / path.relative_to(tmp_path / "a")).read_bytes()


def test_in_progress_quarter_is_listed_but_not_the_default(tmp_path: Path) -> None:
    export(sample_db(), [Q2, Q3], tmp_path, "2026-11-12T20:00:00+00:00", in_progress=Q3)
    meta = json.loads((tmp_path / "meta.json").read_text())
    assert meta["quarters"] == ["2026-Q2", "2026-Q3"]
    assert meta["latest_quarter"] == "2026-Q2"
    assert meta["in_progress_quarter"] == "2026-Q3"


def test_key_numbers(tmp_path: Path) -> None:
    out = tmp_path / "exports"
    export_sample(out)

    def load(rel: str) -> dict:  # type: ignore[type-arg]
        return json.loads((out / rel).read_text())  # type: ignore[no-any-return]

    overview = load("2026-Q2/overview.json")["headline"]
    # Buys: C increased, D new, the college's A; the split of A is not a buy. Sells: B exit.
    assert (overview["buys"], overview["sells"], overview["new_positions"], overview["exits"]) == (
        3,
        1,
        1,
        1,
    )
    # C: +50 x 120, D: +10 x 100, college A: +100 x 104, B: -500 x 100.
    assert overview["net_flow_usd"] == 6_000 + 1_000 + 10_400 - 50_000

    adds = load("2026-Q2/top_adds.json")["stocks"]
    alpha = next(s for s in adds if s["key"] == "AAA")
    assert (alpha["buyers"], alpha["split_adjusted"]) == (1, 1)
    assert alpha["buyer_mix"]["endowment"] == 1

    exits = load("2026-Q2/top_exits.json")["stocks"]
    assert [(s["key"], s["exits"]) for s in exits] == [("BBB", 1)]

    assert (out / "2026-Q2/stocks/CCCCCCCC3.json").exists()  # no ticker: keyed by CUSIP
    assert (out / "2026-Q2/stocks/DDD-B.json").exists()  # share-class slash made safe

    pension_q2 = load("2026-Q2/institutions/900020.json")
    assert (pension_q2["filed"], pension_q2["disclosed"], pension_q2["compared"]) == (
        True,
        False,
        False,
    )
    assert pension_q2["changes"] == []
    assert not pension_q2["table_missing"]  # withheld: the cover page totals are zero too

    wealth_q2 = load("2026-Q2/institutions/900040.json")
    assert (wealth_q2["disclosed"], wealth_q2["compared"], wealth_q2["table_missing"]) == (
        False,
        False,
        True,
    )
    wealth_filing = next(f for f in wealth_q2["filings"] if f["quarter"] == "2026-Q2")
    assert (wealth_filing["table_value_total"], wealth_filing["rows_value_usd"]) == (90_000, 0)
    assert wealth_filing["table_missing"]
    assert not load("2026-Q2/institutions/900010.json")["table_missing"]
    assert not load("2026-Q3/institutions/900020.json")["compared"]

    college_q3 = out / "2026-Q3/institutions/900030.json"
    assert not college_q3.exists()  # no Q3 filing, so no Q3 page and no false exits
    stocks_q2 = load("2026-Q2/stocks_index.json")["stocks"]
    values = [s["total_value_usd"] for s in stocks_q2]
    assert values == sorted(values, reverse=True)  # largest positions first
    for row in stocks_q2:  # the index repeats each stock page's totals
        page = load(f"2026-Q2/stocks/{row['key']}.json")
        assert {k: row[k] for k in page["totals"]} == page["totals"]
    insts_q2 = {r["cik"]: r for r in load("2026-Q2/institutions_index.json")["institutions"]}
    assert set(insts_q2) == {SOV, ENDOW, PENSION, WEALTH}
    assert insts_q2[WEALTH]["table_missing"]
    assert insts_q2[SOV]["headline"] == load("2026-Q2/institutions/900010.json")["headline"]
    assert insts_q2[SOV]["last_filed_date"] == "2026-08-10"

    meta = load("meta.json")
    assert meta["quarters"] == ["2026-Q2", "2026-Q3"]
