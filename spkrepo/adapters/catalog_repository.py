# -*- coding: utf-8 -*-
"""SQLAlchemy read queries for the NAS catalog adapter."""

from sqlalchemy.orm import aliased

from ..ext import db
from ..models import (
    Architecture,
    Build,
    BuildDescription,
    DisplayName,
    Firmware,
    Language,
    Package,
    PackageDownloadCounts,
    Version,
)


def architecture_exists(arch):
    """Return True if ``arch`` is a known Architecture code."""
    return Architecture.find(arch) is not None


def language_exists(language):
    """Return True if ``language`` is a known Language code."""
    return Language.find(language) is not None


def catalog_major_for_build(build):
    """Closest known DSM major for a firmware build, or None if unknown."""
    closest_firmware = (
        db.session.execute(
            db.select(Firmware)
            .filter(Firmware.build <= build, Firmware.type == "dsm")
            .order_by(Firmware.build.desc())
        )
        .scalars()
        .first()
    )
    if not closest_firmware or not closest_firmware.version:
        return None
    return int(closest_firmware.version.split(".")[0])


def load_catalog_builds(arch, build, major, beta):
    """Return ``(latest_builds, counts_by_package)`` for one catalog query.

    Perf notes: work_mem is raised to avoid sort spill; counts come from
    the materialized view (not per-row subqueries); collections use
    selectinload to avoid Cartesian blowup; .unique() dedupes the
    many-to-many arch join.
    """
    # Raise work_mem for this transaction only to avoid the catalog sort
    # spilling to disk (observed: 6.9 MB spill with default settings).
    if db.engine.dialect.name == "postgresql":
        db.session.execute(db.text("SET LOCAL work_mem = '16MB'"))

    firmware_min_alias = aliased(Firmware)
    firmware_max_alias = aliased(Firmware)

    # Step 1: Get the latest version for each package
    latest_version = db.select(
        Version.package_id, db.func.max(Version.version).label("latest_version")
    ).select_from(Version)

    if not beta:
        latest_version = latest_version.filter(
            db.or_(Version.report_url.is_(None), Version.report_url == "")
        )

    latest_version = (
        latest_version.join(Build)
        .filter(Build.active)
        .join(Build.architectures)
        .filter(db.or_(Architecture.code == arch, Architecture.code == "noarch"))
        .join(firmware_min_alias, Build.firmware_min)
        .outerjoin(firmware_max_alias, Build.firmware_max)
        .filter(firmware_min_alias.build <= build)
        .filter(
            db.or_(Build.firmware_max_id.is_(None), firmware_max_alias.build >= build)
        )
        .filter(
            db.or_(
                firmware_min_alias.version.startswith(f"{major}."),
                db.and_(
                    Architecture.code == "noarch",
                    major < 6,
                    firmware_min_alias.version.startswith("3."),
                ),
            )
        )
        .group_by(Version.package_id)
        .subquery()
    )

    # Step 2: Get the latest firmware for each version
    latest_firmware = (
        db.select(
            Version.package_id,
            latest_version.c.latest_version,
            db.func.max(firmware_min_alias.build).label("latest_firmware"),
        )
        .select_from(Version)
        .join(Build)
        .filter(Build.active)
        .join(Build.architectures)
        .filter(db.or_(Architecture.code == arch, Architecture.code == "noarch"))
        .join(firmware_min_alias, Build.firmware_min)
        .outerjoin(firmware_max_alias, Build.firmware_max)
        .filter(firmware_min_alias.build <= build)
        .filter(
            db.or_(Build.firmware_max_id.is_(None), firmware_max_alias.build >= build)
        )
        .join(
            latest_version,
            db.and_(
                Version.package_id == latest_version.c.package_id,
                Version.version == latest_version.c.latest_version,
            ),
        )
        .group_by(Version.package_id, latest_version.c.latest_version)
        .subquery()
    )

    # Step 3: latest builds (counts fetched in bulk in step 4).
    firmware_min_for_build = aliased(Firmware)
    latest_builds = (
        db.session.execute(
            db.select(Build)
            .options(
                db.selectinload(Build.architectures),
                db.joinedload(Build.firmware_min),
                db.joinedload(Build.firmware_max),
                db.joinedload(Build.version).joinedload(Version.package),
                db.joinedload(Build.version).selectinload(Version.icons),
                db.joinedload(Build.version)
                .selectinload(Version.displaynames)
                .joinedload(DisplayName.language),
                db.selectinload(Build.descriptions).joinedload(
                    BuildDescription.language
                ),
                db.joinedload(Build.version, Version.package).selectinload(
                    Package.screenshots
                ),
                db.joinedload(Build.buildmanifest),
            )
            .join(Build.architectures)
            .filter(db.or_(Architecture.code == arch, Architecture.code == "noarch"))
            .join(firmware_min_for_build, Build.firmware_min)
            .join(Version)
            .join(
                latest_firmware,
                db.and_(
                    Version.package_id == latest_firmware.c.package_id,
                    Version.version == latest_firmware.c.latest_version,
                    firmware_min_for_build.build == latest_firmware.c.latest_firmware,
                ),
            )
        )
        .unique()
        .scalars()
        .all()
    )

    # Step 4: bulk download counts from the materialized view.
    package_ids = [b.version.package_id for b in latest_builds]
    counts_by_package = {
        row.package_id: row
        for row in db.session.execute(
            db.select(PackageDownloadCounts).filter(
                PackageDownloadCounts.package_id.in_(package_ids)
            )
        ).scalars()
    }
    return latest_builds, counts_by_package
