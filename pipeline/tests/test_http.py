"""SEC client: User-Agent, rate limit, disk cache with TTLs, retries."""

from __future__ import annotations

import os
from itertools import pairwise
from pathlib import Path

import httpx
import pytest

from capital_radar.http import (
    INDEX_TTL_SECONDS,
    FetchError,
    NotFoundError,
    RateLimiter,
    SecClient,
    cache_path,
)

UA = "Capital Radar Live test@example.com"
FILING = "https://www.sec.gov/Archives/edgar/data/900010/000090001026000008/primary_doc.xml"
INDEX = "https://www.sec.gov/Archives/edgar/full-index/2026/QTR3/form.idx"
SUBMISSIONS = "https://data.sec.gov/submissions/CIK0000900010.json"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_client(tmp_path: Path, handler: httpx.MockTransport, clock: FakeClock) -> SecClient:
    return SecClient(
        UA,
        tmp_path,
        transport=handler,
        limiter=RateLimiter(8, clock=clock, sleep=clock.sleep),
        clock=lambda: clock.now,
        sleep=clock.sleep,
    )


def test_every_request_declares_the_user_agent(tmp_path: Path) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["User-Agent"])
        return httpx.Response(200, content=b"ok")

    with make_client(tmp_path, httpx.MockTransport(handler), FakeClock()) as client:
        client.get(FILING)
        client.get(INDEX)
    assert seen == [UA, UA]


def test_rate_limiter_stays_under_ten_per_second() -> None:
    clock = FakeClock()
    limiter = RateLimiter(8, clock=clock, sleep=clock.sleep)
    start = clock.now
    stamps = []
    for _ in range(20):
        limiter.wait()
        stamps.append(clock.now)
    assert clock.now - start >= 19 / 8 - 1e-9
    gaps = [b - a for a, b in pairwise(stamps)]
    assert min(gaps) >= 1 / 10


def test_filing_documents_are_cached_forever(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=b"<doc/>")

    clock = FakeClock()
    with make_client(tmp_path, httpx.MockTransport(handler), clock) as client:
        assert client.get(FILING) == b"<doc/>"
        path = cache_path(client.cache_dir, FILING)
        os.utime(path, (0, 0))  # a very old cache file
        clock.now = 10 * 365 * 86_400.0
        assert client.get(FILING) == b"<doc/>"
    assert calls == 1


@pytest.mark.parametrize("url", [INDEX, SUBMISSIONS])
def test_index_files_expire_after_twelve_hours(tmp_path: Path, url: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=f"v{calls}".encode())

    clock = FakeClock()
    with make_client(tmp_path, httpx.MockTransport(handler), clock) as client:
        assert client.get(url) == b"v1"
        path = cache_path(client.cache_dir, url)
        written = path.stat().st_mtime
        clock.now = written + INDEX_TTL_SECONDS - 60
        assert client.get(url) == b"v1"
        clock.now = written + INDEX_TTL_SECONDS + 60
        assert client.get(url) == b"v2"
    assert calls == 2


def test_retries_on_rate_limit_then_succeeds(tmp_path: Path) -> None:
    responses = iter([httpx.Response(429), httpx.Response(503), httpx.Response(200, content=b"ok")])
    clock = FakeClock()
    client = make_client(tmp_path, httpx.MockTransport(lambda _r: next(responses)), clock)
    assert client.get(FILING) == b"ok"
    assert client.network_requests == 3


def test_not_found_and_persistent_errors(tmp_path: Path) -> None:
    clock = FakeClock()
    client = make_client(tmp_path, httpx.MockTransport(lambda _r: httpx.Response(404)), clock)
    with pytest.raises(NotFoundError):
        client.get(FILING)
    client = make_client(tmp_path, httpx.MockTransport(lambda _r: httpx.Response(500)), clock)
    with pytest.raises(FetchError):
        client.get(INDEX)
    assert not cache_path(client.cache_dir, INDEX).exists()  # failures are never cached
