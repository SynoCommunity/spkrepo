# -*- coding: utf-8 -*-
"""Background task use cases: metadata/file resync, upload and rehome.

Transports (Celery tasks) resolve adapters and handle retry policy; this
module owns branching, expected-error outcomes, DB/cache sequencing and
storage cleanup. Pure of Flask, SQLAlchemy, filesystem and network imports.
"""

import os
from dataclasses import dataclass
from typing import Protocol

from ..domain.ports import CachePort, CdnPort, StoragePort
from ..domain.storage_policy import should_attempt_upload
from ..domain.versions import extract_sidecar_metadata, extract_version_metadata


@dataclass(frozen=True)
class TaskOutcome:
    """Typed result returned by task use cases (serialised at the Celery edge)."""

    status: str
    build_id: int
    label: str
    type: str | None = None
    error: str | None = None

    def to_dict(self) -> dict:
        """Return the JSON-compatible task result payload."""
        result = {
            "status": self.status,
            "build_id": self.build_id,
            "label": self.label,
        }
        if self.type is not None:
            result["type"] = self.type
        if self.error is not None:
            result["error"] = self.error
        return result


class BuildTaskStore(Protocol):
    """Build persistence gateway used by background task use cases."""

    def get_build(self, build_id: int):
        """Return the Build for ``build_id``, or None."""
        ...

    def siblings(self, build):
        """Return the other builds belonging to the same version."""
        ...

    def apply_sidecar(self, build, sidecar: dict) -> None:
        """Apply sidecar metadata to the build and its version."""
        ...

    def apply_spk_metadata(self, build, spk, md5: str) -> None:
        """Apply parsed SPK metadata and checksum to the build/version."""
        ...

    def commit(self) -> None:
        """Commit the current unit of work."""
        ...

    def rollback(self) -> None:
        """Roll back the current unit of work."""
        ...


class BuildFiles(Protocol):
    """Local build-file, sidecar and SPK operations needed by tasks."""

    def local_path(self, path: str) -> str:
        """Return the absolute local path for a build-relative path."""
        ...

    def sidecar_exists(self, path: str) -> bool:
        """Return True if ``path`` has a sidecar JSON file."""
        ...

    def read_sidecar(self, path: str) -> dict:
        """Read and decode the sidecar JSON for ``path``."""
        ...

    def spk_exists(self, path: str) -> bool:
        """Return True if the local SPK file exists."""
        ...

    def open_spk(self, path: str):
        """Return a context manager yielding a parsed SPK document."""
        ...

    def spk_md5(self, path: str) -> str:
        """Return the MD5 hex digest of the local SPK file."""
        ...

    def spk_size(self, path: str) -> int:
        """Return the local SPK file size in bytes."""
        ...

    def write_upload_sidecar(self, path: str, object_key: str) -> dict:
        """Scan the SPK, atomically write its upload sidecar and return it."""
        ...

    def remove_sidecar(self, path: str) -> None:
        """Remove the sidecar JSON for ``path``."""
        ...

    def remove_spk(self, path: str) -> None:
        """Remove the local SPK file."""
        ...


def resync_build_metadata(
    build_id: int,
    build_label: str,
    *,
    store: BuildTaskStore,
    files: BuildFiles,
    cache: CachePort,
) -> TaskOutcome:
    """Re-read build metadata from sidecar or SPK and reapply to DB."""
    build = store.get_build(build_id)
    if not build or not build.path:
        return TaskOutcome("skipped", build_id, build_label)

    try:
        if files.sidecar_exists(build.path):
            store.apply_sidecar(build, files.read_sidecar(build.path))
        else:
            with files.open_spk(build.path) as spk:
                incoming_meta = extract_version_metadata(spk)
                for sibling in store.siblings(build):
                    if sibling.id == build.id or not sibling.path:
                        continue
                    sibling_meta = _sibling_metadata(sibling.path, files)
                    if sibling_meta is None:
                        continue
                    if sibling_meta != incoming_meta:
                        raise ValueError(
                            "Version-level metadata mismatch between "
                            f"{os.path.basename(build.path)} and "
                            f"{os.path.basename(sibling.path)} — resync aborted."
                        )
                store.apply_spk_metadata(build, spk, spk.calculate_md5())
        store.commit()
        cache.invalidate_packages()
        cache.invalidate_catalog()
        return TaskOutcome("ok", build_id, build_label)
    except (ValueError, FileNotFoundError) as exc:
        store.rollback()
        return TaskOutcome("error", build_id, build_label, error=str(exc))
    except Exception:
        store.rollback()
        raise


def _sibling_metadata(path: str, files: BuildFiles):
    """Return version metadata for a sibling from its sidecar or SPK."""
    if files.sidecar_exists(path):
        return extract_sidecar_metadata(files.read_sidecar(path))
    if files.spk_exists(path):
        with files.open_spk(path) as spk:
            return extract_version_metadata(spk)
    return None


def resync_build_file(
    build_id: int,
    build_label: str,
    *,
    store: BuildTaskStore,
    files: BuildFiles,
    cache: CachePort,
) -> TaskOutcome:
    """Recalculate md5 and size from sidecar or local file."""
    build = store.get_build(build_id)
    if not build or not build.path:
        return TaskOutcome("skipped", build_id, build_label)

    try:
        if files.sidecar_exists(build.path):
            calculated = files.read_sidecar(build.path)["calculated"]
            build.md5 = calculated["md5"]
            build.size = calculated["size"]
        else:
            build.md5 = files.spk_md5(build.path)
            build.size = files.spk_size(build.path)
        store.commit()
        cache.invalidate_packages()
        cache.invalidate_catalog()
        return TaskOutcome("ok", build_id, build_label)
    except (ValueError, FileNotFoundError) as exc:
        store.rollback()
        return TaskOutcome("error", build_id, build_label, error=str(exc))
    except Exception:
        store.rollback()
        raise


def upload_to_storage(
    build_id: int,
    build_label: str,
    *,
    store: BuildTaskStore,
    files: BuildFiles,
    storage: StoragePort,
    cdn: CdnPort,
) -> TaskOutcome:
    """Upload a signed local build to Object Storage and write its sidecar."""
    build = store.get_build(build_id)
    if not build or not build.path:
        return TaskOutcome("skipped", build_id, build_label, type="upload")

    path = build.path
    proceed, reason = should_attempt_upload(path, files.spk_exists(path), build.signed)
    if not proceed:
        message = (
            "File not found on disk"
            if reason == "missing-file"
            else "Build is not signed"
        )
        return TaskOutcome("error", build_id, build_label, type="upload", error=message)

    if files.sidecar_exists(path):
        if build.storage == "remote":
            return TaskOutcome(
                "skipped",
                build_id,
                build_label,
                type="upload",
                error="Already uploaded (sidecar exists)",
            )
        files.remove_sidecar(path)

    try:
        sidecar = files.write_upload_sidecar(path, path)
        if not storage.upload(files.local_path(path), path):
            files.remove_sidecar(path)
            return TaskOutcome(
                "error",
                build_id,
                build_label,
                type="upload",
                error="Upload to Object Storage failed",
            )
        build.md5 = sidecar["calculated"]["md5"]
        build.size = sidecar["calculated"]["size"]
        build.storage = "remote"
        store.commit()
    except Exception as exc:
        store.rollback()
        if files.sidecar_exists(path):
            files.remove_sidecar(path)
        return TaskOutcome(
            "error", build_id, build_label, type="upload", error=str(exc)
        )

    try:
        files.remove_spk(path)
    except OSError:
        pass
    cdn.purge_cdn("/" + path)
    return TaskOutcome("ok", build_id, build_label, type="upload")


def rehome_from_storage(
    build_id: int,
    build_label: str,
    *,
    store: BuildTaskStore,
    files: BuildFiles,
    storage: StoragePort,
    cdn: CdnPort,
    cache: CachePort,
) -> TaskOutcome:
    """Download a build from Object Storage back to local disk for editing."""
    build = store.get_build(build_id)
    if not build or not build.path:
        return TaskOutcome("skipped", build_id, build_label, type="rehome")

    try:
        if not storage.download(build.path, files.local_path(build.path)):
            return TaskOutcome(
                "error",
                build_id,
                build_label,
                type="rehome",
                error="Download from Object Storage failed",
            )
        if files.sidecar_exists(build.path):
            files.remove_sidecar(build.path)
        storage.delete(build.path)
        cdn.purge_cdn("/" + build.path)
        build.storage = "local"
        store.commit()
        cache.invalidate_packages()
        cache.invalidate_catalog()
        return TaskOutcome("ok", build_id, build_label, type="rehome")
    except Exception:
        store.rollback()
        raise
