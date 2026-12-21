"""Package the JSON exports into a reproducible tarball for the website.

The tarball is published as a GitHub release asset and baked into the website
image, so it must hold the exported JSON and nothing else. Packaging refuses:

- any path that is not one of the export files (an allow-list, not a deny-list),
  so the SEC cache, the database, .env files or stray files can never get in;
- symlinks and anything that is not a regular file;
- files that are not valid JSON;
- files that contain an email address, the SEC_USER_AGENT value, or the name of
  a secret setting.

The archive is deterministic (sorted entries, fixed owner, mode and times), so
the same exports always give the same SHA-256.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

_QUARTER = r"\d{4}-Q[1-4]"
_QUARTER_FILES = (
    "overview",
    "top_adds",
    "top_exits",
    "filings_feed",
    "summaries",
    "institutions_index",
    "stocks_index",
)
ALLOWED = (
    re.compile(r"meta\.json"),
    re.compile(rf"{_QUARTER}/({'|'.join(_QUARTER_FILES)})\.json"),
    re.compile(rf"{_QUARTER}/institutions/\d{{1,10}}\.json"),
    # Stock keys: a ticker slug or a CUSIP, as export.load_securities makes them.
    re.compile(rf"{_QUARTER}/stocks/[A-Z0-9][A-Z0-9.-]{{0,39}}\.json"),
)
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
SECRET_NAMES = (b"SEC_USER_AGENT", b"OPENFIGI_API_KEY", b"ANTHROPIC_API_KEY")


class SnapshotError(RuntimeError):
    """The exports folder holds something that must not be published."""


@dataclass(frozen=True)
class Snapshot:
    path: Path
    sha256: str
    size: int
    files: int


def is_allowed(rel: str) -> bool:
    return any(p.fullmatch(rel) for p in ALLOWED)


def check_file(rel: str, data: bytes, forbidden: Iterable[bytes]) -> list[str]:
    """Reasons this file may not be published; empty when it is fine."""
    problems: list[str] = []
    if not is_allowed(rel):
        problems.append(f"{rel}: not an export file")
        return problems
    try:
        json.loads(data)
    except ValueError:
        problems.append(f"{rel}: not valid JSON")
    if EMAIL.search(data):
        problems.append(f"{rel}: contains an email address")
    for needle in (*SECRET_NAMES, *forbidden):
        if needle and needle in data:
            problems.append(f"{rel}: contains a secret setting or the SEC user agent")
            break
    return problems


def list_entries(export_dir: Path) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    problems: list[str] = []
    for path in sorted(export_dir.rglob("*")):
        rel = path.relative_to(export_dir).as_posix()
        if path.is_symlink():
            problems.append(f"{rel}: symlink")
        elif path.is_dir():
            continue
        elif not path.is_file():
            problems.append(f"{rel}: not a regular file")
        else:
            out.append((rel, path))
    if problems:
        raise SnapshotError("\n".join(problems))
    return out


def build(export_dir: Path, out: Path, user_agent: str | None) -> Snapshot:
    """Check every file, then write `out`. Nothing is written if any check fails."""
    export_dir = export_dir.resolve()
    if not (export_dir / "meta.json").is_file():
        raise SnapshotError(f"{export_dir} has no meta.json: run the pipeline first")
    forbidden = [user_agent.encode()] if user_agent else []
    entries = list_entries(export_dir)
    problems: list[str] = []
    blobs: list[tuple[str, bytes]] = []
    for rel, path in entries:
        data = path.read_bytes()
        problems.extend(check_file(rel, data, forbidden))
        blobs.append((rel, data))
    if problems:
        shown = "\n".join(problems[:20])
        more = f"\n... and {len(problems) - 20} more" if len(problems) > 20 else ""
        raise SnapshotError(f"refusing to package the exports:\n{shown}{more}")

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, data in blobs:
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mode = 0o644
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    packed = io.BytesIO()
    with gzip.GzipFile(fileobj=packed, mode="wb", mtime=0, compresslevel=9) as gz:
        gz.write(raw.getvalue())
    body = packed.getvalue()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    return Snapshot(out, hashlib.sha256(body).hexdigest(), len(body), len(blobs))
