"""The scheduled cloud run, end to end against a fake EDGAR and a folder bucket."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import fixture
from test_pipeline import CIK, edgar_handler

from capital_radar.cloud import AlertTestError, CloudRun, Mode
from capital_radar.config import Settings
from capital_radar.figi import FigiClient
from capital_radar.http import RateLimiter, SecClient
from capital_radar.publish import (
    CURRENT,
    LOCK,
    OBJECTS,
    RELEASES,
    STATE_DB,
    BusyError,
    acquire_lock,
    collect_garbage,
    publish,
    read_json,
    update_current,
)
from capital_radar.snapshot import SnapshotError
from capital_radar.storage import Blob, ConflictError, LocalBucket
from capital_radar.watchlist import Institution

AMENDMENT = "0000900010-26-000009"
# Mon Dec 21, 2026, 11:00 New York time: out of filing season, Q3 2026 reported.
MORNING = datetime(2026, 12, 21, 16, 0, tzinfo=UTC)
# Thu Nov 12, 2026, 15:00 New York time: in season, Q3 2026 still in progress.
IN_SEASON = datetime(2026, 11, 12, 20, 0, tzinfo=UTC)
NO_WAIT = RateLimiter(1e9, clock=lambda: 0.0, sleep=lambda _s: None)
INSTITUTION = Institution("Example Sovereign Fund", "sovereign_wealth", "x", cik=CIK)


class Edgar:
    """The Phase 1 fake EDGAR, plus a daily index, a feed, and a filing that can
    be held back until it is "filed"."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.hidden: set[str] = {AMENDMENT}
        self.daily: list[str] = []  # accessions listed in every daily index
        self.feed: list[str] = []  # accessions at the top of the feed
        self._base = edgar_handler(self.requests)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/daily-index/" in url:
            self.requests.append(url)
            if not self.daily:
                return httpx.Response(404)
            text = fixture("daily_form.20261218.idx").decode("latin-1")
            for acc in self.daily:
                text += (
                    f"13F-HR/A         EXAMPLE SOVEREIGN FUND{' ' * 40}{CIK}     20261120"
                    f"    edgar/data/{CIK}/{acc}.txt\n"
                )
            return httpx.Response(200, content=text.encode("latin-1"))
        if "action=getcurrent" in url:
            self.requests.append(url)
            text = fixture("latest_13f.atom").decode("latin-1")
            for acc in self.feed:
                text = text.replace("TruAdvisors Financial, LLC (0002170159)", f"X ({CIK:010d})", 1)
                text = text.replace("0002085853-26-001437", acc)
            return httpx.Response(200, content=text.encode("latin-1"))
        response = self._base(request)
        if url.endswith(f"CIK{CIK:010d}.json") and self.hidden:
            data = json.loads(fixture("submissions.json"))
            recent = data["filings"]["recent"]
            keep = [i for i, a in enumerate(recent["accessionNumber"]) if a not in self.hidden]
            for key, values in recent.items():
                recent[key] = [values[i] for i in keep]
            return httpx.Response(200, content=json.dumps(data).encode())
        return response


def no_match_figi() -> FigiClient:
    def handler(request: httpx.Request) -> httpx.Response:
        jobs = json.loads(request.content)
        return httpx.Response(200, json=[{"warning": "No identifier found."}] * len(jobs))

    return FigiClient(None, transport=httpx.MockTransport(handler), limiter=NO_WAIT)


def run(
    tmp_path: Path,
    edgar: Edgar,
    *,
    mode: Mode = "daily",
    now: datetime = MORNING,
    **flags: Any,
) -> Any:
    settings = Settings(
        sec_user_agent="Test test@example.com",
        openfigi_api_key=None,
        quarters=1,
        data_dir=tmp_path / "work",
    )
    with SecClient(
        settings.sec_user_agent,
        tmp_path / "work" / "cache",
        transport=httpx.MockTransport(edgar.handler),
        limiter=NO_WAIT,
    ) as sec:
        return CloudRun(
            settings=settings,
            bucket=LocalBucket(tmp_path / "bucket"),
            sec=sec,
            figi_factory=no_match_figi,
            tracked=[INSTITUTION],
            mode=mode,
            now=now,
            version="test",
            **flags,
        ).run()


def bucket(tmp_path: Path) -> LocalBucket:
    return LocalBucket(tmp_path / "bucket")


def current(tmp_path: Path) -> dict[str, Any]:
    value, _ = read_json(bucket(tmp_path), CURRENT)
    assert value is not None
    return value


def objects(tmp_path: Path) -> set[str]:
    return set(bucket(tmp_path).list(OBJECTS))


def manifest(tmp_path: Path) -> dict[str, str]:
    value, _ = read_json(bucket(tmp_path), current(tmp_path)["manifest"])
    assert value is not None
    files: dict[str, str] = value["files"]
    return files


def read_export(tmp_path: Path, rel: str) -> Any:
    blob = bucket(tmp_path).read(f"{OBJECTS}{manifest(tmp_path)[rel]}.json")
    assert blob is not None
    return json.loads(blob.data)


def test_first_run_fetches_everything_and_publishes(tmp_path: Path) -> None:
    edgar = Edgar()
    outcome = run(tmp_path, edgar)
    assert outcome.status == "ok"
    assert outcome.new_filings == 2  # Q2 and Q3 originals; the amendment is not filed yet
    now = current(tmp_path)
    assert now["release"] == outcome.published
    assert now["quarters"] == ["2026-Q3"]
    assert now["runs"][0]["status"] == "ok"
    assert set(manifest(tmp_path)) >= {"meta.json", "2026-Q3/overview.json"}
    meta = read_export(tmp_path, "meta.json")
    assert meta["latest_quarter"] == "2026-Q3"
    assert meta["in_progress_quarter"] is None
    assert bucket(tmp_path).exists(STATE_DB)
    assert not bucket(tmp_path).exists(LOCK)
    assert not (tmp_path / "work" / "exports").exists()


def test_rerun_of_the_same_day_changes_nothing(tmp_path: Path) -> None:
    edgar = Edgar()
    first = run(tmp_path, edgar)
    state = bucket(tmp_path).read(STATE_DB)
    stored = objects(tmp_path)
    edgar.requests.clear()

    again = run(tmp_path, edgar)
    assert again.status == "ok"
    assert again.new_filings == 0
    assert again.published is None
    assert current(tmp_path)["release"] == first.published
    assert objects(tmp_path) == stored
    assert bucket(tmp_path).read(STATE_DB) == state  # same bytes, same generation
    # Only the daily indexes were read: no institution was asked about its filings.
    assert edgar.requests
    assert all("/daily-index/" in u for u in edgar.requests)
    runs = current(tmp_path)["runs"]
    assert [r["published"] is not None for r in runs] == [False, True]


def test_daily_index_finds_a_new_filing_and_publishes_only_changed_files(
    tmp_path: Path,
) -> None:
    edgar = Edgar()
    first = run(tmp_path, edgar)
    before = manifest(tmp_path)
    stored = objects(tmp_path)

    edgar.hidden.clear()
    edgar.daily = [AMENDMENT]
    outcome = run(tmp_path, edgar)
    assert outcome.new_filings == 1
    assert outcome.published not in (None, first.published)
    after = manifest(tmp_path)
    changed = {rel for rel in after if after[rel] != before.get(rel)}
    assert {"2026-Q3/filings_feed.json", f"2026-Q3/institutions/{CIK}.json"} <= changed
    assert len(objects(tmp_path) - stored) == len({after[rel] for rel in changed})
    assert len(changed) < len(after)
    feed = read_export(tmp_path, "2026-Q3/filings_feed.json")
    assert AMENDMENT in {f["accession"] for f in feed["filings"]}


def test_intraday_run_reads_the_feed_in_filing_season(tmp_path: Path) -> None:
    edgar = Edgar()
    run(tmp_path, edgar, now=IN_SEASON - timedelta(days=1))
    edgar.hidden.clear()
    edgar.feed = [AMENDMENT]
    edgar.requests.clear()
    outcome = run(tmp_path, edgar, mode="intraday", now=IN_SEASON)
    assert outcome.new_filings == 1
    assert any("action=getcurrent" in u for u in edgar.requests)
    meta = read_export(tmp_path, "meta.json")
    # Q3 is shown as soon as it has ended; Q2 stays the default until Q3's deadline.
    assert meta["quarters"] == ["2026-Q2", "2026-Q3"]
    assert meta["latest_quarter"] == "2026-Q2"
    assert meta["in_progress_quarter"] == "2026-Q3"


def test_intraday_run_out_of_season_does_nothing(tmp_path: Path) -> None:
    edgar = Edgar()
    assert run(tmp_path, edgar, mode="intraday").status == "idle"
    assert edgar.requests == []
    assert list(bucket(tmp_path).list("")) == []


def test_forced_failure_keeps_the_live_release_and_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    edgar = Edgar()
    first = run(tmp_path, edgar)
    state = bucket(tmp_path).read(STATE_DB)
    edgar.hidden.clear()
    edgar.daily = [AMENDMENT]
    with pytest.raises(AlertTestError):
        run(tmp_path, edgar, fail_for_alert_test=True)
    assert current(tmp_path)["release"] == first.published
    assert bucket(tmp_path).read(STATE_DB) == state
    assert not bucket(tmp_path).exists(LOCK)
    assert current(tmp_path)["runs"][0] | {"started_at": "", "finished_at": ""} == {
        "started_at": "",
        "finished_at": "",
        "mode": "daily",
        "status": "failed",
        "error": "AlertTestError",
    }
    assert any(r.levelname == "ERROR" and "run failed" in r.message for r in caplog.records)


def test_a_run_holding_the_lock_blocks_another(tmp_path: Path) -> None:
    held = acquire_lock(bucket(tmp_path), MORNING, "other")
    edgar = Edgar()
    assert run(tmp_path, edgar).status == "busy"
    assert edgar.requests == []
    with pytest.raises(BusyError):
        acquire_lock(bucket(tmp_path), MORNING + timedelta(minutes=30), "third")
    # A lock left behind by a crashed run is taken over after 2 hours.
    assert run(tmp_path, edgar, now=MORNING + timedelta(hours=3)).status == "ok"
    held.release()  # the stale owner no longer holds it: only logs a warning


def test_publish_refuses_files_that_must_not_be_public(tmp_path: Path) -> None:
    exports = tmp_path / "exports"
    exports.mkdir()
    (exports / "meta.json").write_text('{"contact": "someone@example.com"}')
    with pytest.raises(SnapshotError, match="email"):
        publish(
            bucket(tmp_path), exports, generated_at=MORNING.isoformat(), forbidden=[], previous={}
        )
    assert list(bucket(tmp_path).list("")) == []


def test_garbage_collection_keeps_the_live_release_and_recent_ones(tmp_path: Path) -> None:
    b = bucket(tmp_path)
    exports = tmp_path / "exports"
    exports.mkdir()
    releases = []
    for i in range(4):
        (exports / "meta.json").write_text(json.dumps({"n": i}))
        release = publish(
            b,
            exports,
            generated_at=(MORNING + timedelta(minutes=i)).isoformat(),
            forbidden=[],
            previous={},
        )
        releases.append(release)
    live = releases[1]
    update_current(b, lambda v: v.update(manifest=live.manifest))
    collect_garbage(b, keep=2)
    assert set(b.list(RELEASES)) == {live.manifest, releases[2].manifest, releases[3].manifest}
    assert len(list(b.list(OBJECTS))) == 3


def test_folder_bucket_honours_generation_preconditions(tmp_path: Path) -> None:
    b = bucket(tmp_path)
    first = b.write("x.json", b"1", if_generation=0)
    with pytest.raises(ConflictError):
        b.write("x.json", b"2", if_generation=0)
    second = b.write("x.json", b"2", if_generation=first)
    with pytest.raises(ConflictError):
        b.write("x.json", b"3", if_generation=first)
    assert b.read("x.json") == Blob(b"2", second)
    with pytest.raises(ValueError, match="bad object name"):
        b.read("../escape")
