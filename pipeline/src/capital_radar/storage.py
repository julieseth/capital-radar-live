"""The data bucket, behind a small interface.

Production uses Cloud Storage. Tests and local runs use a folder with the same
behaviour, including generation numbers, so writes guarded by a precondition
(`if_generation`) fail the same way in both: a write with `if_generation=0`
only succeeds when the object does not exist yet, and any other number only
succeeds when the object is still at that generation.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class ConflictError(RuntimeError):
    """A write's precondition failed: someone else changed the object first."""


@dataclass(frozen=True)
class Blob:
    data: bytes
    generation: int


class Bucket(Protocol):
    def read(self, name: str) -> Blob | None: ...

    def write(
        self,
        name: str,
        data: bytes,
        *,
        if_generation: int | None = None,
        content_type: str = "application/json",
    ) -> int: ...

    def exists(self, name: str) -> bool: ...

    def list(self, prefix: str) -> Iterator[str]: ...

    def delete(self, name: str, *, if_generation: int | None = None) -> None: ...


class LocalBucket:
    """A folder that behaves like a bucket. Generations are counted in a side file."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, name: str) -> Path:
        if name.startswith("/") or ".." in name.split("/") or name.endswith(".gen"):
            raise ValueError(f"bad object name: {name}")
        return self.root / name

    def _generation(self, path: Path) -> int:
        gen = path.with_name(path.name + ".gen")
        if not path.exists():
            return 0
        return int(gen.read_text()) if gen.exists() else 1

    def read(self, name: str) -> Blob | None:
        path = self._path(name)
        if not path.exists():
            return None
        return Blob(path.read_bytes(), self._generation(path))

    def write(
        self,
        name: str,
        data: bytes,
        *,
        if_generation: int | None = None,
        content_type: str = "application/json",
    ) -> int:
        path = self._path(name)
        current = self._generation(path)
        if if_generation is not None and if_generation != current:
            raise ConflictError(f"{name}: generation is {current}, expected {if_generation}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp{os.getpid()}")
        tmp.write_bytes(data)
        tmp.replace(path)
        generation = current + 1
        path.with_name(path.name + ".gen").write_text(str(generation))
        return generation

    def exists(self, name: str) -> bool:
        return self._path(name).exists()

    def list(self, prefix: str) -> Iterator[str]:
        for path in sorted(self.root.rglob("*")):
            rel = path.relative_to(self.root).as_posix()
            if path.is_file() and not rel.endswith(".gen") and rel.startswith(prefix):
                yield rel

    def delete(self, name: str, *, if_generation: int | None = None) -> None:
        path = self._path(name)
        current = self._generation(path)
        if if_generation is not None and if_generation != current:
            raise ConflictError(f"{name}: generation is {current}, expected {if_generation}")
        path.unlink(missing_ok=True)
        path.with_name(path.name + ".gen").unlink(missing_ok=True)


class GcsBucket:
    """Cloud Storage, through the official client and the job's service account."""

    def __init__(self, name: str) -> None:
        from google.cloud import storage

        self._client = storage.Client()
        self._bucket = self._client.bucket(name)

    def read(self, name: str) -> Blob | None:
        from google.api_core.exceptions import NotFound

        blob = self._bucket.blob(name)
        try:
            data = blob.download_as_bytes()
        except NotFound:
            return None
        return Blob(data, int(blob.generation or 0))

    def write(
        self,
        name: str,
        data: bytes,
        *,
        if_generation: int | None = None,
        content_type: str = "application/json",
    ) -> int:
        from google.api_core.exceptions import PreconditionFailed

        blob = self._bucket.blob(name)
        try:
            blob.upload_from_string(
                data, content_type=content_type, if_generation_match=if_generation
            )
        except PreconditionFailed as exc:
            raise ConflictError(f"{name}: changed by another run") from exc
        return int(blob.generation or 0)

    def exists(self, name: str) -> bool:
        return bool(self._bucket.blob(name).exists())

    def list(self, prefix: str) -> Iterator[str]:
        for blob in self._client.list_blobs(self._bucket, prefix=prefix):
            yield str(blob.name)

    def delete(self, name: str, *, if_generation: int | None = None) -> None:
        from google.api_core.exceptions import NotFound, PreconditionFailed

        try:
            self._bucket.blob(name).delete(if_generation_match=if_generation)
        except NotFound:
            return
        except PreconditionFailed as exc:
            raise ConflictError(f"{name}: changed by another run") from exc


def open_bucket(spec: str) -> Bucket:
    """`gs://name` for Cloud Storage, anything else is a local folder."""
    if spec.startswith("gs://"):
        return GcsBucket(spec.removeprefix("gs://").strip("/"))
    return LocalBucket(Path(spec).expanduser().resolve())
