"""SQLite storage."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS institutions (
    cik         INTEGER PRIMARY KEY,
    label       TEXT NOT NULL,
    category    TEXT NOT NULL,
    edgar_name  TEXT
);

CREATE TABLE IF NOT EXISTS filings (
    accession          TEXT PRIMARY KEY,
    cik                INTEGER NOT NULL,
    form               TEXT NOT NULL,
    period             TEXT NOT NULL,
    filed_date         TEXT NOT NULL,
    amendment_type     TEXT,
    report_type        TEXT,
    table_entry_total  INTEGER,
    table_value_total  INTEGER,
    row_count          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS filings_cik_period ON filings (cik, period);

-- Rows exactly as filed (CUSIP normalized), kept so amendments can be
-- re-applied without downloading anything again.
CREATE TABLE IF NOT EXISTS filing_rows (
    accession       TEXT NOT NULL REFERENCES filings (accession),
    seq             INTEGER NOT NULL,
    issuer          TEXT NOT NULL,
    title_of_class  TEXT NOT NULL,
    cusip           TEXT NOT NULL,
    value_usd       INTEGER NOT NULL,
    amount          INTEGER NOT NULL,
    share_type      TEXT NOT NULL,
    put_call        TEXT NOT NULL,
    PRIMARY KEY (accession, seq)
);

CREATE TABLE IF NOT EXISTS holdings (
    cik             INTEGER NOT NULL,
    period          TEXT NOT NULL,
    cusip           TEXT NOT NULL,
    share_type      TEXT NOT NULL,
    put_call        TEXT NOT NULL,
    issuer          TEXT NOT NULL,
    title_of_class  TEXT NOT NULL,
    shares          INTEGER NOT NULL,
    value_usd       INTEGER NOT NULL,
    PRIMARY KEY (cik, period, cusip, share_type, put_call)
);

CREATE TABLE IF NOT EXISTS changes (
    cik             INTEGER NOT NULL,
    period          TEXT NOT NULL,
    cusip           TEXT NOT NULL,
    share_type      TEXT NOT NULL,
    put_call        TEXT NOT NULL,
    issuer          TEXT NOT NULL,
    status          TEXT NOT NULL,
    prev_shares     INTEGER NOT NULL,
    curr_shares     INTEGER NOT NULL,
    prev_value_usd  INTEGER NOT NULL,
    curr_value_usd  INTEGER NOT NULL,
    pct_change      REAL,
    est_flow_usd    INTEGER,
    split_flag      INTEGER NOT NULL,
    prev_cusip      TEXT,
    corp_action     TEXT,
    PRIMARY KEY (cik, period, cusip, share_type, put_call)
);

CREATE TABLE IF NOT EXISTS securities (
    cusip          TEXT PRIMARY KEY,
    ticker         TEXT,
    name           TEXT,
    sector         TEXT,
    sic            INTEGER,
    form10_date    TEXT,
    figi_checked   TEXT,
    sector_checked TEXT
);

CREATE TABLE IF NOT EXISTS summaries (
    scope       TEXT NOT NULL,
    key         TEXT NOT NULL,
    period      TEXT NOT NULL,
    text        TEXT NOT NULL,
    model       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (scope, key, period)
);

CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    command      TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    new_filings  INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL,
    error        TEXT
);
"""


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def connect(path: Path | str) -> sqlite3.Connection:
    if isinstance(path, Path):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.executescript(SCHEMA)
    _migrate(conn, version)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return conn


def _migrate(conn: sqlite3.Connection, version: int) -> None:
    """Bring a database created by an older release up to SCHEMA_VERSION."""
    # 1 -> 2: columns added after the first release.
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(changes)")}
    for name in ("prev_cusip", "corp_action"):
        if name not in columns:
            conn.execute(f"ALTER TABLE changes ADD COLUMN {name} TEXT")
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(securities)")}
    if "form10_date" not in columns:
        conn.execute("ALTER TABLE securities ADD COLUMN form10_date TEXT")
    # 2 -> 3: CINS numbers (CUSIPs of non-US issuers, which start with a letter)
    # were sent to OpenFIGI as ID_CUSIP and found nothing. Queue them again.
    if version < 3:
        conn.execute(
            "UPDATE securities SET figi_checked = NULL, sector_checked = NULL "
            "WHERE ticker IS NULL AND substr(cusip, 1, 1) BETWEEN 'A' AND 'Z'"
        )
    conn.commit()


@contextmanager
def run_record(conn: sqlite3.Connection, command: str) -> Iterator[dict[str, int]]:
    """Record a pipeline run; the caller sets counters['new_filings']."""
    cur = conn.execute(
        "INSERT INTO runs (command, started_at, status) VALUES (?, ?, 'running')",
        (command, now_iso()),
    )
    conn.commit()
    run_id = cur.lastrowid
    counters = {"new_filings": 0}
    try:
        yield counters
    except BaseException as exc:
        conn.rollback()
        conn.execute(
            "UPDATE runs SET finished_at = ?, status = 'failed', error = ?, new_filings = ? "
            "WHERE id = ?",
            (now_iso(), f"{type(exc).__name__}: {exc}"[:2000], counters["new_filings"], run_id),
        )
        conn.commit()
        raise
    conn.execute(
        "UPDATE runs SET finished_at = ?, status = 'ok', new_filings = ? WHERE id = ?",
        (now_iso(), counters["new_filings"], run_id),
    )
    conn.commit()
