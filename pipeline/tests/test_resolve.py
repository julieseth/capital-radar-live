from __future__ import annotations

from conftest import fixture

from capital_radar.edgar.form_index import parse_form_index
from capital_radar.resolve import collect_filers, format_table, resolve, tokens
from capital_radar.watchlist import Institution


def test_tokens_ignore_case_punctuation_and_legal_suffixes() -> None:
    assert tokens("Trustees of Example College, Inc.") == {"TRUSTEES", "EXAMPLE", "COLLEGE"}
    assert tokens("FORSTA AP-FONDEN") == tokens("Forsta AP Fonden")


def test_unique_ambiguous_missing_and_confirmed() -> None:
    institutions = [
        Institution("Sovereign", "sovereign_wealth", "Example Sovereign Fund"),
        Institution("Teachers", "public_pension", "EXAMPLE STATE TEACHERS RETIREMENT SYSTEM"),
        Institution("College", "endowment", "EXAMPLE COLLEGE"),
        Institution("Absent", "foundation", "NOBODY FOUNDATION"),
        Institution("Notice only", "foundation", "EXAMPLE NOTICE FILER"),
        Institution("Known", "endowment", "anything", cik=900030),
        Institution("Gone", "endowment", "anything", cik=123),
    ]
    entries = parse_form_index(fixture("form.idx").decode().splitlines())
    results = resolve(institutions, collect_filers(entries))
    by_label = {r.institution.label: r for r in results}
    assert by_label["Sovereign"].status == "resolved"
    assert by_label["Sovereign"].match is not None
    assert by_label["Sovereign"].match.cik == 900010
    # "... TEACHERS RETIREMENT SYSTEM" is also part of "... SYSTEM OF OHIO": a human decides.
    teachers = by_label["Teachers"]
    assert teachers.status == "ambiguous"
    assert teachers.match is None
    assert [c.cik for c in teachers.candidates] == [900020, 900021]  # most 13F filings first
    assert by_label["College"].status == "resolved"
    assert by_label["Absent"].status == "not_found"
    assert by_label["Notice only"].status == "not_found"  # 13F-NT filers hold no positions
    assert by_label["Known"].status == "confirmed"
    assert by_label["Gone"].status == "missing"
    table = format_table(results)
    assert "ambiguous: 1" in table
    assert "900021" in table
