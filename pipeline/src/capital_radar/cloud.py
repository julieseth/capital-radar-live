"""`capital-radar cloud-run`: one scheduled run of the pipeline in Cloud Run.

1. Intraday runs outside filing season (or on weekends) stop at once, without
   touching EDGAR or the bucket.
2. Take the bucket lock, and download the database from the bucket. With no
   database yet, this is the first run: every institution is fetched in full.
3. Find new filings: the daily index (morning) or the latest-filings feed
   (intraday), kept to tracked institutions whose accession is not stored yet.
   Only those institutions are asked about their filings.
4. Publish when something changed: new filings, a different set of quarters
   (a new quarter has ended, or a deadline passed), or a new pipeline version.
   Otherwise only the run log in current.json is updated: rerunning a day
   changes no data.
5. Upload the database, guarded by its generation, and release the lock.

A failure is logged at ERROR (the alert), recorded in the run log, and leaves
the live release as it was.
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from capital_radar import db
from capital_radar.config import Settings
from capital_radar.edgar.latest import (
    Candidate,
    daily_index_url,
    feed_url,
    parse_daily_index,
    parse_feed,
    tracked_new,
)
from capital_radar.export import export
from capital_radar.figi import FigiClient
from capital_radar.http import NotFoundError, SecClient
from capital_radar.pipeline import (
    build_holdings,
    compute_changes,
    fetch_filings,
    map_sectors,
    map_tickers,
    sync_institutions,
)
from capital_radar.publish import (
    CURRENT,
    JSON,
    STATE_DB,
    BusyError,
    acquire_lock,
    add_run,
    collect_garbage,
    manifest_files,
    publish,
    read_json,
    update_current,
)
from capital_radar.quarters import display_quarters, fetch_quarters, in_progress_quarter
from capital_radar.season import eastern_today, intraday_due
from capital_radar.storage import Bucket
from capital_radar.watchlist import Institution

log = logging.getLogger(__name__)

Mode = Literal["daily", "intraday"]
DAILY_LOOKBACK_DAYS = 7
MAX_CATCH_UP_DAYS = 30
FEED_MAX_PAGES = 20
FEED_OVERLAP = timedelta(hours=2)


class AlertTestError(RuntimeError):
    """Raised on purpose by --fail-for-alert-test, to check that a failure alerts."""


@dataclass
class Outcome:
    status: str  # ok, idle or busy
    new_filings: int = 0
    published: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _last_ok(current: JSON | None, mode: str) -> datetime | None:
    for run in (current or {}).get("runs", []):
        if run.get("status") == "ok" and run.get("mode") == mode:
            return datetime.fromisoformat(str(run["started_at"]))
    return None


def daily_candidates(
    sec: SecClient, today: date, since: date | None
) -> tuple[list[Candidate], bool]:
    """13F filings in the daily indexes from `since` (at most a week back by
    default) through today. Returns (candidates, full): full is True when the
    last check is too long ago to catch up from indexes, so every institution
    must be checked instead."""
    if since is not None and (today - since).days > MAX_CATCH_UP_DAYS:
        return [], True
    start = today - timedelta(days=DAILY_LOOKBACK_DAYS)
    if since is not None and since < start:
        start = since
    out: list[Candidate] = []
    day = start
    while day <= today:
        if day.weekday() < 5:
            # Indexes for the last two days may still be appearing: never cached.
            max_age = 0.0 if (today - day).days <= 1 else None
            try:
                text = sec.get(daily_index_url(day), max_age=max_age).decode("latin-1")
            except NotFoundError:
                text = ""  # a holiday, or not published yet
            out.extend(parse_daily_index(text))
        day += timedelta(days=1)
    return out, False


def feed_candidates(sec: SecClient, since: datetime) -> list[Candidate]:
    """13F filings in the latest-filings feed, paging back until `since`."""
    out: list[Candidate] = []
    for page in range(FEED_MAX_PAGES):
        entries = parse_feed(sec.get(feed_url(page * 100), max_age=0))
        out.extend(e.candidate for e in entries)
        if len(entries) < 100 or entries[-1].updated < since:
            break
    return out


@dataclass
class CloudRun:
    settings: Settings
    bucket: Bucket
    sec: SecClient
    figi_factory: Callable[[], FigiClient]
    tracked: list[Institution]
    mode: Mode
    now: datetime
    version: str
    republish: bool = False
    fail_for_alert_test: bool = False

    def run(self) -> Outcome:
        if self.mode == "intraday" and not intraday_due(self.now) and not self.republish:
            log.info("intraday run outside filing season or on a weekend: nothing to do")
            return Outcome("idle")
        try:
            lock = acquire_lock(self.bucket, self.now, f"{self.mode} {self.now.isoformat()}")
        except BusyError as exc:
            log.warning("%s; this run stops without changes", exc)
            return Outcome("busy")
        started = self.now.astimezone(UTC).replace(microsecond=0).isoformat()
        record: dict[str, Any] = {"started_at": started, "mode": self.mode}
        try:
            outcome = self._work()
        except BaseException as exc:
            record.update(status="failed", error=type(exc).__name__, finished_at=_utc_now())
            log.error("pipeline run failed: %s: %s", type(exc).__name__, exc)
            try:
                update_current(self.bucket, lambda v: add_run(v, record))
            except Exception:  # the original failure matters more
                log.exception("could not record the failed run in %s", CURRENT)
            raise
        finally:
            lock.release()
        return outcome

    def _work(self) -> Outcome:
        current, _ = read_json(self.bucket, CURRENT)
        today = eastern_today(self.now)
        fetch_qs = fetch_quarters(self.settings.quarters, today)
        shown = display_quarters(self.settings.quarters, today)
        in_progress = in_progress_quarter(today)

        state = self.bucket.read(STATE_DB)
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        db_path = self.settings.db_path
        for suffix in ("", "-wal", "-shm"):
            db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)
        if state is not None:
            db_path.write_bytes(state.data)
        conn = db.connect(db_path)
        try:
            with db.run_record(conn, f"cloud-run {self.mode}") as counters:
                sync_institutions(conn, self.tracked)
                known = {r[0] for r in conn.execute("SELECT accession FROM filings")}
                institutions, reason = self._to_check(conn, current, today, known, state is None)
                log.info("checking %d institution(s): %s", len(institutions), reason)
                new = (
                    fetch_filings(conn, self.sec, institutions, fetch_qs, fresh=True)
                    if institutions
                    else 0
                )
                counters["new_filings"] = new
                if self.fail_for_alert_test:
                    raise AlertTestError("forced failure (--fail-for-alert-test)")

                labels = [q.label for q in shown]
                generated_at = ""
                why = _publish_reason(current, new, labels, self.version, self.republish)
                release = None
                if why:
                    log.info("publishing: %s", why)
                    build_holdings(conn)
                    figi = self.figi_factory()
                    try:
                        map_tickers(conn, figi)
                    finally:
                        figi.close()
                    map_sectors(conn, self.sec)
                    compute_changes(conn, fetch_qs)
                    generated_at = _utc_now()
                    export(conn, shown, self.settings.export_dir, generated_at, in_progress)
                    release = publish(
                        self.bucket,
                        self.settings.export_dir,
                        generated_at=generated_at,
                        forbidden=[self.settings.sec_user_agent.encode()],
                        previous=manifest_files(self.bucket, current),
                    )
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()

        finished = _utc_now()
        run_record: dict[str, Any] = {
            "started_at": self.now.astimezone(UTC).replace(microsecond=0).isoformat(),
            "finished_at": finished,
            "mode": self.mode,
            "status": "ok",
            "new_filings": new,
            "published": release.id if release else None,
        }

        def change(value: JSON) -> None:
            if release is not None:
                value.update(
                    release=release.id,
                    manifest=release.manifest,
                    generated_at=generated_at,
                    quarters=labels,
                    pipeline_version=self.version,
                )
            value["checked_at"] = finished
            add_run(value, run_record)

        # Switch the site first, then store the database. If storing fails, the
        # next run fetches the same filings again and publishes identical data.
        update_current(self.bucket, change)
        if release is not None or new:
            self.bucket.write(
                STATE_DB,
                db_path.read_bytes(),
                if_generation=state.generation if state else 0,
                content_type="application/vnd.sqlite3",
            )
        if self.mode == "daily" and self.now.astimezone(UTC).weekday() == 6:
            collect_garbage(self.bucket)
        if self.settings.export_dir.exists():
            shutil.rmtree(self.settings.export_dir)
        return Outcome("ok", new, release.id if release else None, {"reason": why or ""})

    def _to_check(
        self,
        conn: sqlite3.Connection,
        current: JSON | None,
        today: date,
        known: set[str],
        first: bool,
    ) -> tuple[list[Institution], str]:
        if first:
            return self.tracked, "first run: every institution"
        if self.republish:
            return self.tracked, "republish requested: every institution"
        if self.mode == "daily":
            last = _last_ok(current, "daily")
            since = eastern_today(last) if last else None
            candidates, full = daily_candidates(self.sec, today, since)
            if full:
                return self.tracked, "last daily run too long ago: every institution"
        else:
            last = _last_ok(current, "intraday") or _last_ok(current, "daily")
            since_dt = (last or self.now - timedelta(days=1)) - FEED_OVERLAP
            candidates = feed_candidates(self.sec, since_dt)
        ciks = {i.cik for i in self.tracked if i.cik is not None}
        found = tracked_new(candidates, ciks, known)
        wanted = {c.cik for c in found}
        names = ", ".join(sorted(c.accession for c in found)) or "none"
        return [i for i in self.tracked if i.cik in wanted], f"new accessions: {names}"


def _publish_reason(
    current: JSON | None, new: int, labels: list[str], version: str, republish: bool
) -> str | None:
    if republish:
        return "republish requested"
    if not current or not current.get("release"):
        return "no release published yet"
    if new:
        return f"{new} new filing(s)"
    if current.get("quarters") != labels:
        return f"quarters changed to {', '.join(labels)}"
    if current.get("pipeline_version") != version:
        return f"pipeline version changed to {version}"
    return None


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()
