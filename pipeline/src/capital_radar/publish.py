"""Publishing the exports to the data bucket, so the website never sees half a release.

Bucket layout:

    objects/<sha256>.json      file contents, stored once and never changed
    releases/<id>.json         manifest: {"files": {"<export path>": "<sha256>"}, ...}
    current.json               the live release, plus the recent run log
    state/capital_radar.sqlite the pipeline database between runs
    state/lock.json            held while a run is working

A publish uploads only objects that do not exist yet, then writes the manifest,
then switches current.json. Until that last write the site keeps serving the
previous release, so a run that fails part-way changes nothing visible.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from capital_radar.snapshot import SnapshotError, check_file, list_entries
from capital_radar.storage import Bucket, ConflictError

log = logging.getLogger(__name__)

OBJECTS = "objects/"
RELEASES = "releases/"
CURRENT = "current.json"
STATE_DB = "state/capital_radar.sqlite"
LOCK = "state/lock.json"
RUN_LOG_SIZE = 30
KEEP_RELEASES = 10
LOCK_STALE_AFTER = timedelta(hours=2)

JSON = dict[str, Any]


def dumps(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode()


def object_name(sha: str) -> str:
    return f"{OBJECTS}{sha}.json"


@dataclass(frozen=True)
class Release:
    id: str
    manifest: str
    files: dict[str, str]
    uploaded: int


def read_json(bucket: Bucket, name: str) -> tuple[JSON | None, int]:
    blob = bucket.read(name)
    if blob is None:
        return None, 0
    value = json.loads(blob.data)
    if not isinstance(value, dict):
        raise ValueError(f"{name} is not a JSON object")
    return value, blob.generation


def manifest_files(bucket: Bucket, current: Mapping[str, Any] | None) -> dict[str, str]:
    """The live release's files, or nothing when there is no release yet."""
    if not current or not current.get("manifest"):
        return {}
    manifest, _ = read_json(bucket, str(current["manifest"]))
    files = (manifest or {}).get("files", {})
    return {str(k): str(v) for k, v in files.items()}


def publish(
    bucket: Bucket,
    export_dir: Path,
    *,
    generated_at: str,
    forbidden: Iterable[bytes],
    previous: Mapping[str, str],
) -> Release:
    """Check every export file, upload the new ones, and write a manifest.

    Raises SnapshotError, before uploading anything, if any file fails the
    snapshot checks (allowed paths only, valid JSON, no email address or
    secret). current.json is not touched here; see switch_release.
    """
    blocked = [b for b in forbidden if b]
    files: dict[str, str] = {}
    contents: dict[str, bytes] = {}
    problems: list[str] = []
    for rel, path in list_entries(export_dir):
        data = path.read_bytes()
        problems.extend(check_file(rel, data, blocked))
        sha = hashlib.sha256(data).hexdigest()
        files[rel] = sha
        contents[sha] = data
    if "meta.json" not in files:
        problems.append("meta.json is missing")
    if problems:
        shown = "\n".join(problems[:20])
        raise SnapshotError(f"refusing to publish the exports:\n{shown}")

    have = set(previous.values())
    uploaded = 0
    for sha, data in sorted(contents.items()):
        if sha in have:
            continue
        try:
            bucket.write(object_name(sha), data, if_generation=0)
            uploaded += 1
        except ConflictError:
            pass  # already stored by an earlier release: same name, same bytes
    digest = hashlib.sha256(dumps(files)).hexdigest()[:12]
    stamp = datetime.fromisoformat(generated_at).strftime("%Y%m%dT%H%M%SZ")
    release_id = f"{stamp}-{digest}"
    manifest = f"{RELEASES}{release_id}.json"
    bucket.write(
        manifest,
        dumps({"release": release_id, "generated_at": generated_at, "files": files}),
    )
    log.info("release %s: %d files, %d uploaded", release_id, len(files), uploaded)
    return Release(release_id, manifest, files, uploaded)


def update_current(bucket: Bucket, change: Callable[[JSON], None], attempts: int = 3) -> JSON:
    """Read-modify-write current.json, retrying if another writer got there first."""
    for attempt in range(attempts):
        current, generation = read_json(bucket, CURRENT)
        value: JSON = dict(current or {})
        change(value)
        try:
            bucket.write(CURRENT, dumps(value), if_generation=generation)
            return value
        except ConflictError:
            if attempt == attempts - 1:
                raise
    raise AssertionError("unreachable")  # pragma: no cover


def add_run(value: JSON, run: Mapping[str, Any]) -> None:
    runs = [dict(run), *value.get("runs", [])]
    value["runs"] = runs[:RUN_LOG_SIZE]


class BusyError(RuntimeError):
    """Another run holds the lock."""


@dataclass
class Lock:
    bucket: Bucket
    generation: int

    def release(self) -> None:
        try:
            self.bucket.delete(LOCK, if_generation=self.generation)
        except ConflictError:
            log.warning("the lock was taken over by another run before this one released it")


def acquire_lock(bucket: Bucket, now: datetime, owner: str) -> Lock:
    """Take the run lock. A lock older than LOCK_STALE_AFTER is assumed abandoned."""
    body = dumps({"owner": owner, "acquired_at": now.isoformat()})
    try:
        return Lock(bucket, bucket.write(LOCK, body, if_generation=0))
    except ConflictError:
        pass
    held, generation = read_json(bucket, LOCK)
    if held is not None:
        acquired = datetime.fromisoformat(str(held.get("acquired_at")))
        if now - acquired < LOCK_STALE_AFTER:
            raise BusyError(f"another run has held the lock since {acquired.isoformat()}")
    try:
        return Lock(bucket, bucket.write(LOCK, body, if_generation=generation))
    except ConflictError as exc:
        raise BusyError("another run took the lock at the same moment") from exc


def collect_garbage(bucket: Bucket, keep: int = KEEP_RELEASES) -> int:
    """Delete releases older than the newest `keep` (never the live one), and every
    object no remaining release uses. Run only while holding the lock."""
    current, _ = read_json(bucket, CURRENT)
    live = str((current or {}).get("manifest") or "")
    manifests = sorted(bucket.list(RELEASES))
    kept = set(manifests[-keep:]) | ({live} if live else set())
    for name in manifests:
        if name not in kept:
            bucket.delete(name)
    used: set[str] = set()
    for name in kept:
        manifest, _ = read_json(bucket, name)
        used.update(object_name(sha) for sha in (manifest or {}).get("files", {}).values())
    deleted = 0
    for name in list(bucket.list(OBJECTS)):
        if name not in used:
            bucket.delete(name)
            deleted += 1
    log.info("garbage collection: kept %d releases, deleted %d objects", len(kept), deleted)
    return deleted
