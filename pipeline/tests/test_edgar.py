"""Form index, submissions API and filing-folder parsing."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

import pytest
from conftest import fixture

from capital_radar.edgar.filing import (
    NEW_HOLDINGS,
    FilingError,
    folder_url,
    list_documents,
    parse_primary_doc,
    pick_documents,
)
from capital_radar.edgar.form_index import parse_form_index
from capital_radar.edgar.submissions import SUBMISSIONS_BASE, iter_holdings_filings


def test_form_index_keeps_only_13f_holdings_forms() -> None:
    entries = list(parse_form_index(fixture("form.idx").decode().splitlines()))
    assert [(e.form, e.cik) for e in entries] == [
        ("13F-HR", 900010),
        ("13F-HR", 900020),
        ("13F-HR/A", 900020),
        ("13F-HR", 900021),
        ("13F-HR", 900030),
    ]
    first = entries[0]
    assert first.company == "EXAMPLE SOVEREIGN FUND"
    assert first.filed == date(2026, 8, 12)
    assert first.path == "edgar/data/900010/0000900010-26-000003.txt"


def _fake_fetch(urls: list[str]) -> Callable[[str], Mapping[str, Any]]:
    pages: dict[str, Mapping[str, Any]] = {
        SUBMISSIONS_BASE + "CIK0000900010.json": json.loads(fixture("submissions.json")),
        SUBMISSIONS_BASE + "CIK0000900010-submissions-001.json": json.loads(
            fixture("submissions-001.json")
        ),
    }

    def fetch(url: str) -> Mapping[str, Any]:
        urls.append(url)
        return pages[url]

    return fetch


def test_submissions_skip_13f_nt_and_read_older_pages() -> None:
    urls: list[str] = []
    refs = list(iter_holdings_filings(900010, _fake_fetch(urls)))
    assert [(r.accession, r.form) for r in refs] == [
        ("0000900010-26-000009", "13F-HR/A"),
        ("0000900010-26-000008", "13F-HR"),
        ("0000900010-26-000003", "13F-HR"),
        ("0000900010-25-000005", "13F-HR"),
    ]
    assert len(urls) == 2  # the paginated page was read too


def test_submissions_report_date_sets_the_quarter() -> None:
    refs = {r.accession: r for r in iter_holdings_filings(900010, _fake_fetch([]))}
    # Filed in November 2026, but it reports the September quarter.
    assert refs["0000900010-26-000008"].report_date == date(2026, 9, 30)
    assert refs["0000900010-26-000008"].filed_date == date(2026, 11, 13)
    assert refs["0000900010-25-000005"].report_date == date(2025, 9, 30)


def test_information_table_is_picked_by_content_not_name() -> None:
    names = list_documents(fixture("filing_index.json"))
    docs = {
        "aaa_cover_letter.xml": fixture("cover_letter.xml"),
        "Form13F_Sept2026.xml": fixture("infotable_ns.xml"),
        "primary_doc.xml": fixture("primary_doc.xml"),
    }
    base = folder_url(900010, "0000900010-26-000008")
    fetched: list[str] = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        return docs[url.rsplit("/", 1)[1]]

    primary, table = pick_documents(names, fetch, base)
    assert primary == docs["primary_doc.xml"]
    assert table == docs["Form13F_Sept2026.xml"]
    assert base == "https://www.sec.gov/Archives/edgar/data/900010/000090001026000008"
    assert not any(u.endswith(".txt") or u.endswith(".htm") for u in fetched)


def test_missing_primary_document_is_an_error() -> None:
    with pytest.raises(FilingError):
        pick_documents(["x.xml"], lambda _u: fixture("cover_letter.xml"), "base")


def test_primary_doc_fields() -> None:
    doc = parse_primary_doc(fixture("primary_doc.xml"))
    assert doc.period == date(2026, 9, 30)
    assert not doc.is_amendment
    assert doc.amendment_type is None
    assert doc.has_holdings
    assert doc.table_entry_total == 5
    assert doc.table_value_total == 1_251_500


def test_primary_doc_amendment_type_with_namespace_prefix() -> None:
    doc = parse_primary_doc(fixture("primary_doc_amendment.xml"))
    assert doc.is_amendment
    assert doc.amendment_type == NEW_HOLDINGS


def test_notice_report_has_no_holdings() -> None:
    assert not parse_primary_doc(fixture("primary_doc_notice.xml")).has_holdings
