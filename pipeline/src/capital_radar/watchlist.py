"""The tracked institutions (`pipeline/watchlist.json`)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

CATEGORIES = ("sovereign_wealth", "public_pension", "endowment", "foundation")

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "watchlist.json"


@dataclass
class Institution:
    label: str
    category: str
    edgar_name_hint: str
    cik: int | None = None
    edgar_name: str | None = None


def load(path: Path = DEFAULT_PATH) -> list[Institution]:
    data = json.loads(path.read_text())
    out: list[Institution] = []
    for item in data["institutions"]:
        inst = Institution(
            label=item["label"],
            category=item["category"],
            edgar_name_hint=item["edgar_name_hint"],
            cik=item.get("cik"),
            edgar_name=item.get("edgar_name"),
        )
        if inst.category not in CATEGORIES:
            raise ValueError(f"{inst.label}: unknown category {inst.category!r}")
        out.append(inst)
    return out


def save(institutions: list[Institution], path: Path = DEFAULT_PATH) -> None:
    body = {"institutions": [asdict(i) for i in institutions]}
    path.write_text(json.dumps(body, indent=2, ensure_ascii=False) + "\n")


def resolved(institutions: list[Institution]) -> list[Institution]:
    return [i for i in institutions if i.cik is not None]
