# -*- coding: utf-8 -*-
"""Pure version-consistency domain: extract SPK metadata, compare versions.

Operates on duck-typed objects (``spk.info/wizards/license``,
``version.<fields>/service_dependencies/displaynames``), never on the
database. Adapters pass ORM objects or fakes.
"""

from typing import Any, Protocol

from .shared_kernel import derive_startable, map_displaynames, parse_version


class _SPKLike(Protocol):
    """The parsed-SPK attributes used for version-level metadata."""

    info: dict
    wizards: set[str]
    license: str | None


def extract_version_metadata(spk: _SPKLike) -> dict:
    """Extract all version-level fields from an SPK into a plain dict without
    touching the database. Used to compare builds of the same version for
    consistency before writing anything.

    :param spk: a parsed SPK (or fake with ``info``/``wizards``/``license``)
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
    """Extract the build-level wizard and startable flags from an SPK.

    They are stored per build: builds of one version for different DSM majors
    may differ (see :func:`assert_version_metadata_matches_db`).

    :param spk: a parsed SPK (or fake with ``info``/``wizards``)
    :returns: dict with ``install_wizard``, ``upgrade_wizard`` and ``startable``
    """
    return {
        "install_wizard": "install" in spk.wizards,
        "upgrade_wizard": "upgrade" in spk.wizards,
        "startable": derive_startable(spk.info),
    }


def extract_sidecar_build_flags(sidecar: dict) -> dict:
    """Build-level flags from a sidecar dict, as :func:`extract_build_flags`.

    The sidecar's ``derived`` block holds the task-derived booleans; the raw
    ``info`` holds "yes"/"no" strings, so ``startable`` comes from ``derived``.
    """
    derived = sidecar.get("derived", {})
    return {
        "install_wizard": bool(derived.get("install_wizard")),
        "upgrade_wizard": bool(derived.get("upgrade_wizard")),
        "startable": bool(derived.get("startable", True)),
    }


def firmware_family(firmware: Any) -> tuple:
    """The (type, major) a firmware belongs to, e.g. ("dsm", "7") for DSM 7.2.

    Builds of one version must agree on their build-level flags within a
    family only: a DSM 6 and a DSM 7 build may differ.
    """
    return (firmware.type, str(firmware.version).split(".")[0])


def extract_sidecar_metadata(sidecar: dict) -> dict:
    """Version-level metadata from a sidecar dict (upload-to-storage output).

    Mirrors :func:`extract_version_metadata` for siblings that only have a
    sidecar on disk: the sidecar's ``derived`` block carries the wizard and
    license flags that an SPK would expose as attributes, and ``info`` the
    raw INFO values. Keeps the two extraction paths in one module so their
    field lists cannot drift.

    :param sidecar: dict with ``info`` and ``derived`` keys
    :returns: dict of version-level field values
    """
    from types import SimpleNamespace

    info = sidecar.get("info", {})
    derived = sidecar.get("derived", {})
    return extract_version_metadata(
        SimpleNamespace(info=info, wizards=set(), license=derived.get("license"))
    )


def assert_version_metadata_matches_db(
    version: Any, spk: _SPKLike, firmware: Any = None
) -> None:
    """Raise :exc:`ValueError` if the SPK's version-level metadata conflicts with
    what is already stored on an existing version record.

    Call this before writing anything when uploading a new build to an existing
    version, to ensure all builds within a version carry consistent metadata.

    The build-level flags (install/upgrade wizard, startable) are compared only
    with the existing builds of the same firmware family (see
    :func:`firmware_family`), when ``firmware`` is given: a DSM 6 and a DSM 7
    build may legitimately differ, two DSM 7 builds may not.

    :param version: the existing version record (ORM or fake)
    :param spk: a parsed SPK for the incoming build
    :param firmware: the incoming build's minimum firmware, if known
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

    if firmware is not None:
        family = firmware_family(firmware)
        flags = extract_build_flags(spk)
        for build in version.builds:
            if (
                build.firmware_min is None
                or firmware_family(build.firmware_min) != family
            ):
                continue
            for field, spk_val in flags.items():
                db_val = getattr(build, field)
                # startable=None means "default true", same as an SPK omitting the key
                if field == "startable" and db_val is None:
                    db_val = True
                if spk_val != db_val:
                    mismatches.append(
                        f"{field}: SPK has {spk_val!r}, "
                        f"{family[0].upper()} {family[1]} build has {db_val!r}"
                    )
            break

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
