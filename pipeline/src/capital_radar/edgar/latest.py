"""Finding new 13F filings quickly, without asking EDGAR about every institution.

Two sources:

- The daily index (`daily-index/YYYY/QTRn/form.YYYYMMDD.idx`): every filing of
  one business day, published the following night. The morning run reads it.
- The latest-filings feed (`cgi-bin/browse-edgar?action=getcurrent`, Atom):
  filings as they are disseminated, newest first, 100 per page. Intraday runs
  read it during filing season.

Both give the filer's CIK and the accession number, which is enough to decide
whether a filing is new for a tracked institution.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime

from capital_radar import xmlutil
from capital_radar.edgar.form_index import HOLDINGS_FORMS, parse_form_index
from capital_radar.quarters import Quarter

FEED_PAGE_SIZE = 100
_ACCESSION = re.compile(r"(\d{10}-\d{2}-\d{6})")
_TITLE_CIK = re.compile(r"\((\d{1,10})\)\s*\(Filer\)")


@dataclass(frozen=True)
class Candidate:
    """A 13F-HR or 13F-HR/A seen in an index or feed."""

    cik: int
    accession: str
    form: str


def daily_index_url(day: date) -> str:
    q = Quarter.containing(day)
    return (
        f"https://www.sec.gov/Archives/edgar/daily-index/{day.year}/QTR{q.q}/form.{day:%Y%m%d}.idx"
    )


def parse_daily_index(text: str) -> Iterator[Candidate]:
    """13F-HR and 13F-HR/A rows of a daily form index. 13F-NT notices are skipped."""
    for entry in parse_form_index(text.splitlines()):
        match = _ACCESSION.search(entry.path)
        if match:
            yield Candidate(entry.cik, match.group(1), entry.form)


def feed_url(start: int = 0) -> str:
    return (
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=13F-HR"
        f"&company=&dateb=&owner=include&start={start}&count={FEED_PAGE_SIZE}&output=atom"
    )


@dataclass(frozen=True)
class FeedEntry:
    candidate: Candidate
    updated: datetime


def parse_feed(data: bytes) -> list[FeedEntry]:
    """Entries of one feed page, newest first. Other forms and malformed entries are skipped."""
    root = xmlutil.parse(data)
    out: list[FeedEntry] = []
    for entry in xmlutil.iter_named(root, "entry"):
        category = xmlutil.find(entry, "category")
        form = (category.get("term") if category is not None else None) or ""
        if form not in HOLDINGS_FORMS:
            continue
        title = xmlutil.text(entry, "title") or ""
        ident = xmlutil.text(entry, "id") or ""
        updated = xmlutil.text(entry, "updated")
        cik = _TITLE_CIK.search(title)
        accession = _ACCESSION.search(ident)
        if cik is None or accession is None or updated is None:
            continue
        out.append(
            FeedEntry(
                Candidate(int(cik.group(1)), accession.group(1), form),
                datetime.fromisoformat(updated),
            )
        )
    return out


def tracked_new(
    candidates: Iterable[Candidate], tracked: Iterable[int], known: Iterable[str]
) -> list[Candidate]:
    """Candidates filed by a tracked institution and not yet in the database."""
    ciks = set(tracked)
    seen = set(known)
    out: list[Candidate] = []
    for c in candidates:
        if c.cik in ciks and c.accession not in seen:
            seen.add(c.accession)
            out.append(c)
    return out
