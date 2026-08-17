from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from stoa.config import Settings


class StorageProvider(ABC):
    """Stores immutable raw files and mirrored markdown. Keys are POSIX-style paths."""

    @abstractmethod
    def put(self, key: str, data: bytes) -> str:
        """Store bytes at key; return a URI identifying the object."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Return bytes at key. Raise KeyError if absent."""

    @abstractmethod
    def exists(self, key: str) -> bool:
        """Return True if key exists."""

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the object at key. No-op if it does not exist (idempotent)."""

    def iter_keys(self, prefix: str = "") -> Iterator[str]:
        """Yield every stored key under `prefix` (bare, POSIX-style, root-relative), in a stable
        order. The concrete filesystem + S3 providers implement it; the default raises so a provider
        that hasn't opted in fails loudly rather than silently returning nothing. Used to assemble a
        brain's full downloadable bundle (the `brains/{brain_id}/` prefix is the isolation boundary)."""
        raise NotImplementedError(f"{type(self).__name__} does not support key enumeration")

    def list_prefix(self, prefix: str) -> list[str]:
        """Materialize iter_keys() as a list of BARE keys under `prefix` (a POSIX-style key prefix,
        e.g. `brains/{brain_id}/`) — each feeds straight back into get()/delete(); empty if nothing
        matches. The brain erasure path (right-to-purge) uses this to enumerate + delete ALL of a
        brain's blobs (raw uploads, processed markdown, derived caches, any persisted export bundle)."""
        return list(self.iter_keys(prefix))


class FilesystemStorage(StorageProvider):
    def __init__(self, root: str):
        # Resolve the root once so traversal checks compare against a canonical, symlink-free
        # absolute path (mirrors the SPA mount's `Path(static_dir).resolve()` idiom).
        self.root = Path(root).resolve()

    def _full(self, key: str) -> Path:
        """Join root+key, rejecting any key that would escape the storage root.

        Keys are agent/user-influenced (MCP `title` → `_raw_key`, UI `file.filename` → `_raw_key`,
        MCP `file_uri` → `get`), so an unsanitized `root / key` is a path-traversal primitive:
        an absolute key (`/etc/passwd`), a `..` segment (`../../etc/passwd`), or a NUL byte lets
        the caller write or read outside the root. We reject all three and confirm the resolved
        candidate stays inside root (the `resolve()` + `is_relative_to(root)` check the SPA mount
        already uses). Legitimate keys are always root-relative with no `..`, so they pass.
        """
        if "\x00" in key:
            raise ValueError(f"invalid storage key (NUL byte): {key!r}")
        candidate = Path(key)
        if candidate.is_absolute():
            raise ValueError(f"invalid storage key (absolute path not allowed): {key!r}")
        if ".." in candidate.parts:
            raise ValueError(f"invalid storage key (parent traversal not allowed): {key!r}")
        resolved = (self.root / candidate).resolve()
        if resolved != self.root and not resolved.is_relative_to(self.root):
            raise ValueError(f"invalid storage key (escapes storage root): {key!r}")
        return resolved

    def put(self, key: str, data: bytes) -> str:
        path = self._full(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return f"file://{key}"

    def get(self, key: str) -> bytes:
        path = self._full(key)
        if not path.exists():
            raise KeyError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._full(key).exists()

    def delete(self, key: str) -> None:
        self._full(key).unlink(missing_ok=True)

    def iter_keys(self, prefix: str = "") -> Iterator[str]:
        # Resolve the prefix through the same traversal guard as every other op, then walk the tree
        # under it, yielding each FILE's bare key (root-relative, POSIX) in sorted order. A missing
        # prefix dir (nothing stored under it) yields nothing — never an error. (list_prefix() on the
        # ABC materializes this for the erasure path; export streams it directly.)
        base = self._full(prefix) if prefix else self.root
        if not base.exists():
            return
        for path in sorted(base.rglob("*")):
            if path.is_file():
                yield path.relative_to(self.root).as_posix()


class S3Storage(StorageProvider):
    def __init__(self, bucket: str, region: str | None):
        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region)

    def put(self, key: str, data: bytes) -> str:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return f"s3://{self.bucket}/{key}"

    def get(self, key: str) -> bytes:
        try:
            resp = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                raise KeyError(key) from e
            raise
        return resp["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def delete(self, key: str) -> None:
        # S3 delete_object is idempotent: deleting an absent key returns 204, no error.
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def iter_keys(self, prefix: str = "") -> Iterator[str]:
        # Paginate list_objects_v2 so a bucket with many objects under the prefix is fully walked
        # (a single call caps at 1000 keys). Yields each object's bare key (no s3:// scheme) — the
        # caller feeds them straight back into get()/delete(); list_prefix() materializes for erasure.
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                yield obj["Key"]


def get_storage(settings: Settings) -> StorageProvider:
    """Resolve the configured storage backend. Delegates to the name-keyed provider REGISTRY
    — the s3/filesystem construction (incl. the `aws_region or None` boto3-chain deferral)
    lives in the registry's built-in factories now, byte-identical to before. An unregistered
    storage_provider raises a loud, actionable ValueError naming it."""
    from stoa.providers.registry import build_storage
    return build_storage(settings)
