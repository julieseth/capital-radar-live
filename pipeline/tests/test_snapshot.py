"""The website's data snapshot holds the exported JSON and nothing else."""

from __future__ import annotations

import hashlib
import shutil
import tarfile
from pathlib import Path

import pytest
from conftest import GOLDEN

from capital_radar.snapshot import SnapshotError, build, is_allowed

AGENT = "Capital Radar Live test-contact@example.com"


@pytest.fixture
def exports(tmp_path: Path) -> Path:
    out = tmp_path / "exports"
    shutil.copytree(GOLDEN, out)
    return out


def test_packages_exactly_the_export_files(exports: Path, tmp_path: Path) -> None:
    snap = build(exports, tmp_path / "s.tar.gz", AGENT)
    with tarfile.open(snap.path) as tar:
        names = sorted(tar.getnames())
        assert all(m.isfile() and m.mode == 0o644 and m.uid == 0 for m in tar.getmembers())
    expected = sorted(p.relative_to(exports).as_posix() for p in exports.rglob("*.json"))
    assert names == expected
    assert snap.files == len(expected)
    assert snap.sha256 == hashlib.sha256(snap.path.read_bytes()).hexdigest()


def test_is_reproducible(exports: Path, tmp_path: Path) -> None:
    a = build(exports, tmp_path / "a.tar.gz", AGENT)
    (exports / "meta.json").touch()  # a new mtime must not change the archive
    b = build(exports, tmp_path / "b.tar.gz", AGENT)
    assert a.sha256 == b.sha256


@pytest.mark.parametrize(
    "rel",
    [
        ".env",
        "cache/sec/www.sec.gov/Archives/edgar/data/1/2/primary_doc.xml",
        "capital_radar.sqlite",
        "2026-Q3/notes.txt",
        "2026-Q3/institutions/abc.json",
        "2026-Q3/stocks/../meta.json.bak",
        "2026-Q3/extra/thing.json",
    ],
)
def test_refuses_anything_but_export_files(exports: Path, tmp_path: Path, rel: str) -> None:
    target = exports / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{}")
    out = tmp_path / "s.tar.gz"
    with pytest.raises(SnapshotError, match="not an export file"):
        build(exports, out, AGENT)
    assert not out.exists()  # nothing is written when a check fails


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ('{"contact": "someone@example.org"}', "email address"),
        ('{"ua": "Capital Radar Live test-contact"}', None),  # part of the agent is fine
        ('{"note": "SEC_USER_AGENT=x"}', "secret setting"),
        ('{"k": "OPENFIGI_API_KEY"}', "secret setting"),
        ("not json", "not valid JSON"),
    ],
)
def test_refuses_sensitive_content(
    exports: Path, tmp_path: Path, content: str, reason: str | None
) -> None:
    (exports / "2026-Q3/stocks/ZZZ.json").write_text(content)
    if reason is None:
        build(exports, tmp_path / "s.tar.gz", AGENT)
        return
    with pytest.raises(SnapshotError, match=reason):
        build(exports, tmp_path / "s.tar.gz", AGENT)


def test_refuses_the_user_agent_even_without_an_email(exports: Path, tmp_path: Path) -> None:
    (exports / "2026-Q3/stocks/ZZZ.json").write_text('{"x": "my-agent-string"}')
    with pytest.raises(SnapshotError, match="SEC user agent"):
        build(exports, tmp_path / "s.tar.gz", "my-agent-string")


def test_refuses_symlinks(exports: Path, tmp_path: Path) -> None:
    (exports / "2026-Q3/stocks/LINK.json").symlink_to(exports / "meta.json")
    with pytest.raises(SnapshotError, match="symlink"):
        build(exports, tmp_path / "s.tar.gz", AGENT)


def test_allow_list() -> None:
    assert is_allowed("meta.json")
    assert is_allowed("2026-Q3/stocks/BRK-B.json")
    assert is_allowed("2026-Q3/stocks/G76279101.json")
    assert is_allowed("2026-Q3/institutions/1374170.json")
    assert is_allowed("2026-Q3/stocks_index.json")
    assert not is_allowed("2026-Q3/stocks/brk.json")  # keys are upper case
    assert not is_allowed("../meta.json")
    assert not is_allowed("2026-Q5/overview.json")
