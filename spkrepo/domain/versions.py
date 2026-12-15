# -*- coding: utf-8 -*-
"""Pure version-consistency domain: extract SPK metadata and per-build flags,
compare versions.

Operates on duck-typed objects (``spk.info/wizards/license``,
``version.<fields>/service_dependencies/displaynames``), never on the
database. Adapters pass ORM objects or fakes.
"""

from typing import Any, Protocol

from .shared_kernel import derive_startable, map_displaynames, parse_version


class _VersionMetadataSource(Protocol):
    """Parsed-SPK attributes needed for version-level metadata."""

    info: dict
    license: str | None


class _SPKLike(_VersionMetadataSource, Protocol):
    """Parsed-SPK attributes needed for per-build flags."""

    wizards: set[str]


def extract_version_metadata(spk: _VersionMetadataSource) -> dict:
    """Extract all version-level fields from an SPK into a plain dict without
    touching the database. Used to compare builds of the same version for
    consistency before writing anything.

    Per-build fields (wizards, startable) are extracted separately by
    :func:`extract_build_flags`; they may legitimately differ between builds
    of one version (e.g. DSM 6 vs DSM 7).

    :param spk: a parsed SPK (or fake with ``info``/``license``)
    :returns: dict of version-level field values
    """
    info = spk.info
    try:
        upstream_version, _ = parse_version(info.get("version", ""))
    except ValueError:
        upstream_version = None
    # Normalise displaynames to language-code keys (matching DB storage).
    # See shared_kernel.map_displaynames for ordering rules.
    displaynames = map_displaynames(info)

    return {
        "upstream_version": (upstream_version),
        "report_url": info.get("report_url"),
        "distributor": info.get("distributor"),
        "distributor_url": info.get("distributor_url"),
        "maintainer": info.get("maintainer"),
        "maintainer_url": info.get("maintainer_url"),
        "license": spk.license,
        "install_dep_services": (
            set(info["install_dep_services"].split())
            if info.get("install_dep_services")
            else set()
        ),
        "displaynames": displaynames,
    }


def extract_build_flags(spk: _SPKLike) -> dict:
    """Extract the per-build SPK flags into a plain dict.

    Wizards and startability belong to the artifact, not the release: builds
    of the same version may target DSM 6 and DSM 7 with different wizard
    scripts and ``STARTABLE`` values.
    """
    return {
        "install_wizard": "install" in spk.wizards,
        "upgrade_wizard": "upgrade" in spk.wizards,
        "startable": derive_startable(spk.info),
    }


def extract_sidecar_metadata(sidecar: dict) -> dict:
    """Version-level metadata from a sidecar dict (upload-to-storage output).

    Mirrors :func:`extract_version_metadata` for siblings that only have a
    sidecar on disk: ``info`` carries the raw INFO values and ``derived`` the
    license. Keeps the two extraction paths in one module so their field lists
    cannot drift.

    :param sidecar: dict with ``info`` and ``derived`` keys
    :returns: dict of version-level field values
    """
    from types import SimpleNamespace

    info = sidecar.get("info", {})
    derived = sidecar.get("derived", {})
    return extract_version_metadata(
        SimpleNamespace(info=info, license=derived.get("license"))
    )


def assert_version_metadata_matches_db(
    version: Any, spk: _VersionMetadataSource
) -> None:
    """Raise :exc:`ValueError` if the SPK's version-level metadata conflicts with
    what is already stored on an existing version record.

    Call this before writing anything when uploading a new build to an existing
    version, to ensure all builds within a version carry consistent version-level
    metadata. Per-build flags (wizards, startable) are intentionally excluded.

    :param version: the existing version record (ORM or fake)
    :param spk: a parsed SPK for the incoming build
    :raises ValueError: listing all mismatched fields if any inconsistency is found
    """
    incoming = extract_version_metadata(spk)
    mismatches = []

    simple_fields = (
        "upstream_version",
        "report_url",
        "distributor",
        "distributor_url",
        "maintainer",
        "maintainer_url",
        "license",
    )
    for field in simple_fields:
        spk_val = incoming[field]
        db_val = getattr(version, field)
        if spk_val != db_val:
            mismatches.append(f"{field}: SPK has {spk_val!r}, DB has {db_val!r}")

    existing_services = {s.code for s in version.service_dependencies}
    if incoming["install_dep_services"] != existing_services:
        mismatches.append(
            f"service_dependencies: SPK has {incoming['install_dep_services']}, "
            f"DB has {existing_services}"
        )

    existing_displaynames = {k: v.displayname for k, v in version.displaynames.items()}
    if incoming["displaynames"] != existing_displaynames:
        mismatches.append(
            f"displaynames: SPK has {incoming['displaynames']}, "
            f"DB has {existing_displaynames}"
        )

    if mismatches:
        raise ValueError(
            "SPK version-level metadata conflicts with existing builds:\n"
            + "\n".join(f"  - {m}" for m in mismatches)
        )
