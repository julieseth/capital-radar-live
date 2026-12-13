"""Resolve watchlist names to CIKs from the EDGAR full index.

A name resolves only when exactly one 13F-HR filer's name contains every word
of the hint. Anything else is reported for a human to decide; nothing is
guessed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from capital_radar.edgar.form_index import IndexEntry
from capital_radar.watchlist import Institution

_STOPWORDS = frozenset(
    [
        "THE",
        "OF",
        "AND",
        "FOR",
        "INC",
        "LLC",
        "LP",
        "LTD",
        "CORP",
        "CORPORATION",
        "CO",
        "COMPANY",
        "PLC",
        "AG",
        "SA",
        "NV",
        "DE",
    ]
)
_NON_WORD = re.compile(r"[^A-Z0-9]+")


def words(name: str) -> tuple[str, ...]:
    raw = _NON_WORD.sub(" ", name.upper().replace("&", " AND ")).split()
    return tuple(w for w in raw if w not in _STOPWORDS)


def tokens(name: str) -> frozenset[str]:
    return frozenset(words(name))


def contains_phrase(name: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    """True when `phrase` appears in `name` as consecutive words, in order."""
    n = len(phrase)
    return any(name[i : i + n] == phrase for i in range(len(name) - n + 1))


@dataclass
class Filer:
    cik: int
    names: set[str] = field(default_factory=set)
    filings: int = 0


@dataclass(frozen=True)
class Resolution:
    institution: Institution
    # resolved: one filer has the hint as a phrase. review: one filer has every
    # hint word, but not as a phrase. ambiguous: several filers. Only resolved
    # (and confirmed) matches are ever written.
    status: str  # resolved, review, ambiguous, not_found, confirmed, missing
    candidates: tuple[Filer, ...]

    @property
    def match(self) -> Filer | None:
        return self.candidates[0] if self.status in {"resolved", "confirmed"} else None


def collect_filers(entries: Iterable[IndexEntry]) -> dict[int, Filer]:
    filers: dict[int, Filer] = {}
    for entry in entries:
        filer = filers.setdefault(entry.cik, Filer(entry.cik))
        filer.names.add(entry.company)
        filer.filings += 1
    return filers


def resolve(institutions: list[Institution], filers: dict[int, Filer]) -> list[Resolution]:
    by_token: dict[str, set[int]] = defaultdict(set)
    filer_tokens: dict[int, list[frozenset[str]]] = {}
    for filer in filers.values():
        filer_tokens[filer.cik] = [tokens(n) for n in filer.names]
        for name_tokens in filer_tokens[filer.cik]:
            for t in name_tokens:
                by_token[t].add(filer.cik)

    out: list[Resolution] = []
    for inst in institutions:
        if inst.cik is not None:
            known = filers.get(inst.cik)
            status = "confirmed" if known else "missing"
            out.append(Resolution(inst, status, (known,) if known else ()))
            continue
        hint = tokens(inst.edgar_name_hint)
        phrase = words(inst.edgar_name_hint)
        pools = [by_token.get(t, set()) for t in hint]
        ciks = set.intersection(*pools) if pools else set()
        matches = sorted(
            (filers[c] for c in ciks if any(hint <= nt for nt in filer_tokens[c])),
            key=lambda f: (-f.filings, f.cik),
        )
        if len(matches) == 1:
            exact = any(contains_phrase(words(n), phrase) for n in matches[0].names)
            status = "resolved" if exact else "review"
        elif matches:
            status = "ambiguous"
        else:
            status = "not_found"
        out.append(Resolution(inst, status, tuple(matches)))
    return out


def format_table(results: list[Resolution]) -> str:
    lines = [
        f"{'status':<10} {'category':<16} {'label':<44} {'cik':>10}  edgar name (13F-HR count)"
    ]
    for r in results:
        inst = r.institution
        if r.candidates:
            first, *rest = r.candidates
            lines.append(
                f"{r.status:<10} {inst.category:<16} {inst.label[:44]:<44} {first.cik:>10}  "
                f"{' / '.join(sorted(first.names))} ({first.filings})"
            )
            for other in rest:
                lines.append(
                    f"{'':<10} {'':<16} {'':<44} {other.cik:>10}  "
                    f"{' / '.join(sorted(other.names))} ({other.filings})"
                )
        else:
            lines.append(
                f"{r.status:<10} {inst.category:<16} {inst.label[:44]:<44} {'-':>10}  "
                f"hint: {inst.edgar_name_hint}"
            )
    counts: dict[str, int] = defaultdict(int)
    for r in results:
        counts[r.status] += 1
    lines.append("")
    lines.append("  ".join(f"{k}: {v}" for k, v in sorted(counts.items())))
    return "\n".join(lines)
