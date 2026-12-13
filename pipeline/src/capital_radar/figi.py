"""CUSIP to ticker through the OpenFIGI mapping API.

Limits: without a key, 25 requests a minute with 10 CUSIPs each; with a key,
25 requests every 6 seconds with 100 CUSIPs each.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from capital_radar.http import RateLimiter

MAPPING_URL = "https://api.openfigi.com/v3/mapping"


@dataclass(frozen=True)
class FigiMatch:
    cusip: str
    ticker: str | None
    name: str | None


# OpenFIGI exchange codes for US venues; "US" is the composite listing.
US_EXCHANGES = ("US", "UN", "UQ", "UW", "UA", "UR", "UP", "UF", "UV", "UD", "UT", "UX", "UC", "UB")


def pick_listing(data: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The US listing, preferring the composite. None when only foreign listings exist.

    A delisted US stock (taken private, merged, or moved to a new CUSIP) often
    keeps only foreign listings, whose tickers (e.g. with a currency suffix)
    would be wrong on the site. Such CUSIPs stay without a ticker.
    """
    for code in US_EXCHANGES:
        for item in data:
            if item.get("exchCode") == code:
                return item
    return None


def id_type(cusip: str) -> str:
    """OpenFIGI identifier type. A CUSIP that starts with a letter is a CINS
    number (a non-US issuer, e.g. G for Bermuda or the Cayman Islands), which
    OpenFIGI matches only as ID_CINS."""
    return "ID_CINS" if cusip[:1].isalpha() else "ID_CUSIP"


class FigiClient:
    def __init__(
        self,
        api_key: str | None,
        *,
        transport: httpx.BaseTransport | None = None,
        limiter: RateLimiter | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["X-OPENFIGI-APIKEY"] = api_key
        self.batch_size = 100 if api_key else 10
        rate = 25 / 6 if api_key else 25 / 60
        self._limiter = limiter or RateLimiter(rate * 0.95)
        self._sleep = sleep
        self._client = httpx.Client(headers=headers, timeout=60.0, transport=transport)

    def close(self) -> None:
        self._client.close()

    def _post(self, jobs: list[dict[str, str]]) -> list[Mapping[str, Any]]:
        delay = 10.0
        for _ in range(6):
            self._limiter.wait()
            response = self._client.post(MAPPING_URL, json=jobs)
            if response.status_code == 429 or response.status_code >= 500:
                self._sleep(delay)
                delay *= 2
                continue
            response.raise_for_status()
            result = response.json()
            if not isinstance(result, list) or len(result) != len(jobs):
                raise RuntimeError("OpenFIGI returned a response of the wrong shape")
            return result
        raise RuntimeError("OpenFIGI kept refusing requests (rate limit)")

    def map_cusips(
        self, cusips: Sequence[str], on_batch: Callable[[list[FigiMatch]], None]
    ) -> None:
        """Map CUSIPs in batches; `on_batch` stores each batch so a rerun resumes."""
        for start in range(0, len(cusips), self.batch_size):
            batch = list(cusips[start : start + self.batch_size])
            jobs = [{"idType": id_type(c), "idValue": c} for c in batch]
            matches: list[FigiMatch] = []
            for cusip, item in zip(batch, self._post(jobs), strict=True):
                listing = pick_listing(item.get("data") or [])
                if listing is None:
                    matches.append(FigiMatch(cusip, None, None))
                else:
                    ticker = listing.get("ticker")
                    name = listing.get("name")
                    matches.append(
                        FigiMatch(
                            cusip, str(ticker) if ticker else None, str(name) if name else None
                        )
                    )
            on_batch(matches)
