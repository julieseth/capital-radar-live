"""Rate-limited, disk-cached HTTP client for SEC EDGAR.

Rules: a declared User-Agent on every request, fewer than 10 requests per
second, and every response cached. Filing documents under /Archives/edgar/data/
never change and are kept forever; index files and submissions JSON expire
after 12 hours.
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

MAX_REQUESTS_PER_SECOND = 8.0
INDEX_TTL_SECONDS = 12 * 3600
_RETRY_STATUSES = {429, 500, 502, 503, 504}


class FetchError(RuntimeError):
    """A request failed after retries."""


class NotFoundError(FetchError):
    """The server returned 404."""


def is_permanent(url: str) -> bool:
    """Filing documents never change once published."""
    return urlsplit(url).path.startswith("/Archives/edgar/data/")


def cache_path(cache_dir: Path, url: str) -> Path:
    parts = urlsplit(url)
    path = parts.path.lstrip("/") or "index"
    if parts.query:
        path += "__" + hashlib.sha256(parts.query.encode()).hexdigest()[:16]
    return cache_dir / parts.netloc / path


class RateLimiter:
    """Spaces requests at least 1/rate seconds apart."""

    def __init__(
        self,
        rate: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.interval = 1.0 / rate
        self._clock = clock
        self._sleep = sleep
        self._next = 0.0

    def wait(self) -> None:
        now = self._clock()
        if now < self._next:
            self._sleep(self._next - now)
            now = self._next
        self._next = now + self.interval


class SecClient:
    def __init__(
        self,
        user_agent: str,
        cache_dir: Path,
        *,
        transport: httpx.BaseTransport | None = None,
        limiter: RateLimiter | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        max_retries: int = 4,
    ) -> None:
        self.cache_dir = cache_dir / "sec"
        self._client = httpx.Client(
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            timeout=60.0,
            transport=transport,
            follow_redirects=True,
        )
        self._limiter = limiter or RateLimiter(MAX_REQUESTS_PER_SECOND)
        self._clock = clock
        self._sleep = sleep
        self._max_retries = max_retries
        self.network_requests = 0

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> SecClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _fresh(self, path: Path, url: str, max_age: float | None) -> bool:
        if not path.exists():
            return False
        if max_age is None and is_permanent(url):
            return True
        limit = INDEX_TTL_SECONDS if max_age is None else max_age
        return self._clock() - path.stat().st_mtime < limit

    def get(self, url: str, *, max_age: float | None = None) -> bytes:
        """The response body, from the cache when it is fresh enough.

        max_age overrides the default policy (permanent for filing documents,
        12 hours otherwise); 0 always downloads. The response is cached either way.
        """
        path = cache_path(self.cache_dir, url)
        if self._fresh(path, url, max_age):
            return path.read_bytes()
        data = self._download(url)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp{os.getpid()}")
        tmp.write_bytes(data)
        tmp.replace(path)
        return data

    def _download(self, url: str) -> bytes:
        delay = 1.0
        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            self.network_requests += 1
            try:
                response = self._client.get(url)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise FetchError(f"{url}: {exc}") from exc
            else:
                if response.status_code == 404:
                    raise NotFoundError(url)
                if response.status_code not in _RETRY_STATUSES:
                    if response.status_code >= 400:
                        raise FetchError(f"{url}: HTTP {response.status_code}")
                    return response.content
                if attempt == self._max_retries:
                    raise FetchError(f"{url}: HTTP {response.status_code}")
            self._sleep(delay)
            delay *= 2
        raise FetchError(url)  # pragma: no cover
