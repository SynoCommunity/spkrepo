# -*- coding: utf-8 -*-
"""SPK upload use case: validate, build, save and commit one build.

The HTML/API transport parses raw SPK bytes and maps the typed errors below to
HTTP responses. This module owns the upload sequence and decisions; adapters
supply database, persistence, filesystem and signing I/O.
"""

import logging
import os
from dataclasses import dataclass
from typing import Callable, Protocol

from ..domain.shared_kernel import (
    build_filename,
    parse_version,
    validate_firmware_range,
)
from ..domain.upload import authorize_upload, detect_conflicts
from ..domain.versions import assert_version_metadata_matches_db
from ..exceptions import SPKSignError

logger = logging.getLogger(__name__)


class UploadError(Exception):
    """Base class for expected upload failures mapped by transports."""


class UploadValidationError(UploadError):
    """The uploaded SPK or its metadata is invalid (HTTP 422)."""


class UploadPermissionError(UploadError):
    """The actor is not permitted to publish this package (HTTP 403)."""


class UploadConflictError(UploadError):
    """A version/build conflict exists (HTTP 409)."""


class UploadSigningError(UploadError):
    """Signing the uploaded package failed (HTTP 500)."""

    def __init__(self, details: str):
        super().__init__("Failed to sign package")
        self.details = details


class UploadStorageError(UploadError):
    """Saving the uploaded package files failed (HTTP 500)."""

    def __init__(self, details: str):
        super().__init__("Failed to save files")
        self.details = details


@dataclass(frozen=True)
class UploadResult:
    """Successful upload response payload."""

    package: str
    version: str
    firmware: str
    architectures: list[str]

    def to_dict(self) -> dict:
        return {
            "package": self.package,
            "version": self.version,
            "firmware": self.firmware,
            "architectures": self.architectures,
        }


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


def create_upload(
    spk,
    actor,
    *,
    store: UploadStore,
    files: UploadFiles,
    signer: Callable | None = None,
) -> UploadResult:
    """Run the complete upload pipeline and return the response payload."""
    if spk.signature is not None:
        raise UploadValidationError("Package contains a signature")

    try:
        architectures = store.resolve_architectures(spk.info.get("arch"))
    except ValueError as exc:
        raise UploadValidationError(str(exc)) from exc

    input_firmware = spk.info.get("firmware") or spk.info.get("os_min_ver")
    try:
        firmware = store.resolve_firmware(input_firmware)
    except ValueError as exc:
        raise UploadValidationError(str(exc)) from exc

    firmware_max = None
    input_firmware_max = spk.info.get("os_max_ver")
    if input_firmware_max:
        try:
            firmware_max = store.resolve_firmware(input_firmware_max)
        except ValueError as exc:
            raise UploadValidationError(str(exc)) from exc
        try:
            validate_firmware_range(firmware.build, firmware_max.build)
        except ValueError as exc:
            raise UploadValidationError(str(exc)) from exc

    roles = {r.name for r in actor.roles} if actor else set()
    create_package = False
    package = store.find_package(spk.info["package"])
    try:
        authorize_upload(
            roles,
            is_new_package=package is None,
            is_maintainer=package is not None and actor in package.maintainers,
        )
    except PermissionError as exc:
        raise UploadPermissionError(str(exc)) from exc
    if package is None:
        create_package = True
        package = store.new_package(spk.info["package"], actor)

    create_version = False
    try:
        _, version_number = parse_version(spk.info["version"])
    except (ValueError, KeyError) as exc:
        raise UploadValidationError("Invalid version") from exc
    version = {v.version: v for v in package.versions}.get(version_number)

    if version is not None:
        try:
            assert_version_metadata_matches_db(version, spk)
        except ValueError as exc:
            raise UploadValidationError(str(exc)) from exc
    else:
        create_version = True
        version = store.new_version(package, version_number)
        try:
            store.apply_version_common_fields(version, spk)
        except ValueError as exc:
            raise UploadValidationError(str(exc)) from exc
        try:
            store.attach_displaynames(version, spk)
        except ValueError as exc:
            raise UploadValidationError("Unknown INFO displayname language") from exc
        store.attach_version_icons(version, spk)

    conflicts = detect_conflicts(
        store.existing_build_snapshots(version),
        {a.code for a in architectures},
        firmware.build,
        firmware_max.build if firmware_max is not None else None,
    )
    if conflicts:
        conflict_codes = ", ".join(sorted(conflicts))
        raise UploadConflictError(f"Conflicting architectures: {conflict_codes}")

    filename = build_filename(
        package.name,
        version.version,
        firmware.build,
        [a.code for a in architectures],
    )
    build_path = os.path.join(package.name, str(version.version), filename)
    try:
        build = store.create_build(
            version=version,
            architectures=architectures,
            firmware_min=firmware,
            firmware_max=firmware_max,
            publisher=actor,
            path=build_path,
            spk=spk,
        )
    except ValueError as exc:
        raise UploadValidationError("Unknown INFO description language") from exc

    if signer is not None:
        try:
            signer(spk)
        except SPKSignError as exc:
            raise UploadSigningError(str(exc)) from exc
    if spk.signature is not None:
        build.signed = True

    try:
        md5, size = files.save_build(
            build,
            spk,
            create_package=create_package,
            create_version=create_version,
        )
        build.md5 = md5
        build.size = size
    except Exception as exc:
        logger.exception("Failed to save SPK files for package %s", package.name)
        raise UploadStorageError(str(exc)) from exc

    store.commit(build)
    return UploadResult(
        package=package.name,
        version=version.version_string,
        firmware=firmware.firmware_string,
        architectures=[a.code for a in architectures],
    )
