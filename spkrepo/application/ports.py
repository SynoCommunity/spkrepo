# -*- coding: utf-8 -*-
"""Outbound use-case port contracts (hexagonal adapters implement these).

Application and domain layers depend only on these Protocols, never on
concrete clients (boto3, Flask-Cache, SQLAlchemy, filesystem, network).
Adapters inject implementations at the edges.
"""

from typing import Protocol


class StoragePort(Protocol):
    """Object-storage file operations for package artifacts."""

    def upload(self, local_path: str, object_key: str) -> bool:
        """Upload a local file; True on success, False if skipped/failed."""
        ...

    def download(self, object_key: str, local_path: str) -> bool:
        """Download to a local path; True on success, False otherwise."""
        ...

    def delete(self, object_key: str) -> bool:
        """Delete a remote object; True on success, False otherwise."""
        ...


class CdnPort(Protocol):
    """CDN cache invalidation."""

    def purge_cdn(self, url_path: str) -> None:
        """Issue a purge for a path; no-op when unconfigured."""
        ...


class CachePort(Protocol):
    """Catalog/version cache invalidation."""

    def invalidate_catalog(self) -> None:
        """Drop all memoized NAS catalog entries."""
        ...

    def invalidate_packages(self) -> None:
        """Drop the cached package/version listing."""
        ...


class UploadStore(Protocol):
    """Persistence and metadata-lookup gateway for the upload use case."""

    def resolve_architectures(self, arch_string):
        """Resolve SPK arch codes to architecture entities; ValueError if invalid."""
        ...

    def resolve_firmware(self, value, allow_none: bool = False):
        """Resolve a firmware string; ValueError if invalid or unknown."""
        ...

    def find_package(self, name):
        """Return an existing package by name, or None."""
        ...

    def new_package(self, name, actor):
        """Create a transient Package entity authored by ``actor``."""
        ...

    def new_version(self, package, version_number):
        """Create a transient Version entity under ``package``."""
        ...

    def apply_version_common_fields(self, version, spk) -> None:
        """Assign shared version-level metadata from the SPK."""
        ...

    def attach_displaynames(self, version, spk) -> None:
        """Resolve and attach localized displaynames; ValueError if unknown."""
        ...

    def attach_version_icons(self, version, spk) -> None:
        """Attach placeholder Icon entities for the SPK's icon sizes."""
        ...

    def existing_build_snapshots(self, version) -> list[dict]:
        """Return conflict-check snapshots for existing builds of ``version``."""
        ...

    def create_build(
        self,
        *,
        version,
        architectures,
        firmware_min,
        firmware_max,
        publisher,
        path,
        spk,
    ):
        """Create a transient Build with flags, descriptions and manifest."""
        ...

    def commit(self, build) -> None:
        """Persist the build aggregate; UploadConflictError on constraint clash."""
        ...


class UploadFiles(Protocol):
    """Filesystem persistence boundary for uploaded SPKs and icons."""

    def save_build(
        self, build, spk, *, create_package: bool, create_version: bool
    ) -> tuple[str, int]:
        """Save dirs/icons/SPK, cleaning up on failure; return (md5, size)."""
        ...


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


class LogSource(Protocol):
    def list_keys(self) -> list[str]:
        """Return log object keys to ingest."""
        ...

    def iter_lines(self, key: str):
        """Yield raw bytes/str lines for one log object."""
        ...

    def delete(self, key: str) -> None:
        """Delete a successfully processed log object."""
        ...


class DownloadStatStore(Protocol):
    def find_build(self, url_path: str):
        """Return ``(build_id, package_id)`` for a build path, or None."""
        ...

    def find_architecture_id(self, arch_code: str) -> int | None:
        """Return the architecture id for a Synology arch code, or None."""
        ...

    def upsert(self, rows: list[dict]) -> None:
        """Persist aggregated DownloadStat upsert rows and commit."""
        ...

    def refresh_counts(self) -> None:
        """Refresh any read model derived from download counts."""
        ...
