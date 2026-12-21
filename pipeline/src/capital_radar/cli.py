"""Command line: `capital-radar resolve | fetch | diff | export | run | snapshot | cloud-run`."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from capital_radar import db, watchlist
from capital_radar.cloud import CloudRun
from capital_radar.config import ConfigError, Settings, load_settings
from capital_radar.edgar.form_index import IndexEntry, form_index_url, parse_form_index
from capital_radar.export import export
from capital_radar.figi import FigiClient
from capital_radar.http import SecClient
from capital_radar.pipeline import (
    build_holdings,
    compute_changes,
    fetch_filings,
    map_sectors,
    map_tickers,
    sync_institutions,
)
from capital_radar.quarters import (
    Quarter,
    display_quarters,
    fetch_quarters,
    in_progress_quarter,
    latest_reported_quarter,
)
from capital_radar.resolve import collect_filers, format_table, resolve
from capital_radar.snapshot import SnapshotError
from capital_radar.snapshot import build as build_snapshot
from capital_radar.storage import open_bucket

log = logging.getLogger("capital_radar")


def _client(settings: Settings) -> SecClient:
    return SecClient(settings.sec_user_agent, settings.cache_dir)


def cmd_resolve(settings: Settings, args: argparse.Namespace) -> int:
    path: Path = args.watchlist
    institutions = watchlist.load(path)
    newest = latest_reported_quarter(args.today)
    # Filings for the newest quarter are filed in the calendar quarter after it.
    index_quarters = [newest, newest.next()]
    with _client(settings) as client:
        entries: list[IndexEntry] = []
        for q in index_quarters:
            text = client.get(form_index_url(q)).decode("latin-1")
            entries.extend(parse_form_index(text.splitlines()))
    results = resolve(institutions, collect_filers(entries))
    labels = ", ".join(f"{q.year} QTR{q.q}" for q in index_quarters)
    print(f"13F-HR filers from the EDGAR full index ({labels})\n")
    print(format_table(results))
    if args.write:
        changed = 0
        for r in results:
            match = r.match
            if r.status == "resolved" and match is not None:
                r.institution.cik = match.cik
                r.institution.edgar_name = sorted(match.names)[0]
                changed += 1
        watchlist.save(institutions, path)
        print(f"\nWrote {changed} newly resolved CIK(s) to {path}")
    return 0


def _quarters(settings: Settings, args: argparse.Namespace) -> tuple[list[Quarter], list[Quarter]]:
    n = args.quarters or settings.quarters
    return fetch_quarters(n, args.today), display_quarters(n, args.today)


def cmd_fetch(settings: Settings, args: argparse.Namespace) -> int:
    fetch_qs, _ = _quarters(settings, args)
    tracked = watchlist.resolved(watchlist.load(args.watchlist))
    conn = db.connect(settings.db_path)
    with db.run_record(conn, "fetch") as run, _client(settings) as client:
        sync_institutions(conn, tracked)
        run["new_filings"] = fetch_filings(conn, client, tracked, fetch_qs)
        print(f"new filings: {run['new_filings']}  (SEC requests: {client.network_requests})")
    return 0


def _rebuild(conn: sqlite3.Connection, fetch_qs: list[Quarter]) -> None:
    positions = build_holdings(conn)
    changes = compute_changes(conn, fetch_qs)
    print(f"holdings: {positions}  changes: {changes}")


def cmd_diff(settings: Settings, args: argparse.Namespace) -> int:
    fetch_qs, _ = _quarters(settings, args)
    conn = db.connect(settings.db_path)
    with db.run_record(conn, "diff"):
        _rebuild(conn, fetch_qs)
    return 0


def _map(settings: Settings, conn: sqlite3.Connection, client: SecClient) -> None:
    figi = FigiClient(settings.openfigi_api_key)
    try:
        mapped = map_tickers(conn, figi)
    finally:
        figi.close()
    sectors = map_sectors(conn, client)
    unmapped = conn.execute(
        "SELECT COUNT(*) FROM securities WHERE figi_checked IS NOT NULL AND ticker IS NULL"
    ).fetchone()[0]
    print(f"CUSIPs mapped now: {mapped}  sectors set now: {sectors}  without ticker: {unmapped}")


def cmd_export(settings: Settings, args: argparse.Namespace) -> int:
    _, shown = _quarters(settings, args)
    conn = db.connect(settings.db_path)
    with db.run_record(conn, "export"):
        files = export(
            conn, shown, settings.export_dir, db.now_iso(), in_progress_quarter(args.today)
        )
    print(f"wrote {len(files)} files to {settings.export_dir}")
    return 0


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    started = time.monotonic()
    fetch_qs, shown = _quarters(settings, args)
    tracked = watchlist.resolved(watchlist.load(args.watchlist))
    if not tracked:
        print("No resolved institutions in the watchlist; run `resolve --write` first.")
        return 1
    conn = db.connect(settings.db_path)
    with db.run_record(conn, "run") as run, _client(settings) as client:
        sync_institutions(conn, tracked)
        run["new_filings"] = fetch_filings(conn, client, tracked, fetch_qs)
        print(f"new filings: {run['new_filings']}")
        build_holdings(conn)
        # Ticker, sector and Form 10 data feed the corporate-action rules, so
        # securities are mapped before changes are computed.
        _map(settings, conn, client)
        print(f"changes: {compute_changes(conn, fetch_qs)}")
        files = export(
            conn, shown, settings.export_dir, db.now_iso(), in_progress_quarter(args.today)
        )
        print(
            f"wrote {len(files)} files to {settings.export_dir} "
            f"({', '.join(q.label for q in shown)}; baseline {fetch_qs[0].label}) "
            f"in {time.monotonic() - started:.0f}s, SEC requests: {client.network_requests}"
        )
    return 0


def cmd_snapshot(settings: Settings, args: argparse.Namespace) -> int:
    """Package the exports for the website (a GitHub release asset)."""
    try:
        snap = build_snapshot(settings.export_dir, args.out, settings.sec_user_agent)
    except SnapshotError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {snap.path} ({snap.files} files, {snap.size:,} bytes)")
    print(f"sha256 {snap.sha256}")
    return 0


def cmd_cloud_run(settings: Settings, args: argparse.Namespace) -> int:
    """One scheduled run in the cloud (or against a local folder as the bucket)."""
    if not settings.data_bucket:
        print("error: DATA_BUCKET must be set (gs://<bucket> or a local folder)", file=sys.stderr)
        return 2
    tracked = watchlist.resolved(watchlist.load(args.watchlist))
    with _client(settings) as client:
        job = CloudRun(
            settings=settings,
            bucket=open_bucket(settings.data_bucket),
            sec=client,
            figi_factory=lambda: FigiClient(settings.openfigi_api_key),
            tracked=tracked,
            mode=args.mode,
            now=datetime.now(UTC),
            version=os.environ.get("PIPELINE_VERSION", "dev"),
            republish=args.republish,
            fail_for_alert_test=args.fail_for_alert_test,
        )
        outcome = job.run()
        log.warning(
            "run finished: %s, new filings %d, published %s, SEC requests %d",
            outcome.status,
            outcome.new_filings,
            outcome.published or "nothing",
            client.network_requests,
        )
    return 0


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the `severity` field Cloud Logging reads."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="capital-radar", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true", help="log every filing")
    parser.add_argument(
        "--watchlist", type=Path, default=watchlist.DEFAULT_PATH, help="watchlist.json path"
    )
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=date.today(),
        help="pretend today is this date (YYYY-MM-DD); decides which quarters are complete",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("resolve", help="match watchlist names to CIKs from the EDGAR full index")
    p.add_argument("--write", action="store_true", help="save unique matches to the watchlist")
    p.set_defaults(func=cmd_resolve)

    for name, func, text in (
        ("fetch", cmd_fetch, "download new 13F filings into SQLite"),
        ("diff", cmd_diff, "rebuild holdings and quarter-over-quarter changes"),
        ("export", cmd_export, "write the static JSON exports"),
        ("run", cmd_run, "fetch, diff, map tickers and sectors, and export"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument(
            "--quarters", type=int, default=None, help="quarters to show (default QUARTERS)"
        )
        p.set_defaults(func=func)

    p = sub.add_parser("cloud-run", help="one scheduled run: check EDGAR, publish to DATA_BUCKET")
    p.add_argument("--mode", choices=("daily", "intraday"), required=True)
    p.add_argument(
        "--republish", action="store_true", help="check every institution and publish anyway"
    )
    p.add_argument(
        "--fail-for-alert-test",
        action="store_true",
        help="fail on purpose after checking EDGAR, to test the failure alert",
    )
    p.set_defaults(func=cmd_cloud_run)

    p = sub.add_parser("snapshot", help="package the JSON exports for the website, checked")
    p.add_argument("--out", type=Path, default=Path("exports.tar.gz"), help="tarball to write")
    p.set_defaults(func=cmd_snapshot)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    level = logging.INFO if args.verbose else logging.WARNING
    if os.environ.get("LOG_FORMAT") == "json":
        # In Cloud Run: what each run checked and published, but not every HTTP request.
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logging.basicConfig(level=logging.INFO, handlers=[handler])
        logging.getLogger("httpx").setLevel(logging.WARNING)
    else:
        logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result: int = args.func(settings, args)
    return result


if __name__ == "__main__":
    sys.exit(main())
