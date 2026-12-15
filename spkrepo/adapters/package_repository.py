# -*- coding: utf-8 -*-
"""SQLAlchemy read queries for the public package-list and detail views."""

from ..ext import db
from ..models import (
    Architecture,
    Build,
    BuildDescription,
    DisplayName,
    Language,
    Package,
    Version,
)


def list_architecture_codes():
    """Return selectable architecture codes, excluding universal noarch."""
    return (
        db.session.execute(
            db.select(Architecture.code)
            .where(Architecture.code != "noarch")
            .order_by(Architecture.code)
        )
        .scalars()
        .all()
    )


def default_descriptions(version_ids):
    """Map version id -> the enu description of its first build.

    One small query instead of eager-loading every build and every
    description for the whole page (which dominated the packages list).
    """
    if not version_ids:
        return {}
    first_build = (
        db.select(
            Build.version_id,
            db.func.min(Build.id).label("build_id"),
        )
        .where(Build.version_id.in_(version_ids))
        .group_by(Build.version_id)
        .subquery()
    )
    rows = db.session.execute(
        db.select(first_build.c.version_id, BuildDescription.description)
        .join(Build, Build.id == first_build.c.build_id)
        .join(BuildDescription, BuildDescription.build_id == Build.id)
        .join(Language, Language.id == BuildDescription.language_id)
        .where(Language.code == "enu")
    ).all()
    return dict(rows)


def latest_version_rows(arch_code):
    """Latest Version per package, optionally restricted to builds for
    arch_code (universal noarch builds always count).

    Returns plain dicts of just the fields the template renders, so the
    result is cheap to cache (no ORM object graph to pickle) and avoids
    loading the full build/description collections.
    """
    latest_version = db.select(
        Version.package_id, db.func.max(Version.version).label("latest_version")
    ).join(Build)
    if arch_code is not None:
        latest_version = latest_version.join(Build.architectures).filter(
            db.or_(
                Architecture.code == arch_code,
                Architecture.code == "noarch",
            )
        )
    latest_version = latest_version.group_by(Version.package_id).subquery()
    versions = (
        db.session.execute(
            db.select(Version)
            .join(Version.package)
            .options(
                db.contains_eager(Version.package).joinedload(Package.download_counts),
                db.contains_eager(Version.package).undefer(Package.has_active_builds),
                db.selectinload(Version.icons),
                db.selectinload(Version.displaynames).joinedload(DisplayName.language),
            )
            .join(
                latest_version,
                db.and_(
                    Version.package_id == latest_version.c.package_id,
                    Version.version == latest_version.c.latest_version,
                ),
            )
            .order_by(Package.name)
        )
        .unique()
        .scalars()
        .all()
    )

    descriptions = default_descriptions([v.id for v in versions])
    rows = []
    for version in versions:
        counts = version.package.download_counts
        rows.append(
            {
                "name": version.package.name,
                "displayname": version.displaynames["enu"].displayname,
                "version_string": version.version_string,
                "icon_path": version.icons["72"].path,
                "description": descriptions.get(version.id, ""),
                "recent_download_count": (
                    counts.recent_download_count if counts else 0
                ),
                "archived": not version.package.has_active_builds,
            }
        )
    return rows


def package_detail(name):
    """Load one package with everything the detail page renders.

    Builds are loaded (the page lists them), but their descriptions are
    not: only the default (enu) description of each version's first build
    is shown, fetched separately by :func:`default_descriptions`.
    """
    return (
        db.session.execute(
            db.select(Package)
            .filter_by(name=name)
            .options(
                db.joinedload(Package.download_counts),
                db.undefer(Package.has_active_builds),
                db.selectinload(Package.screenshots),
                db.selectinload(Package.versions).selectinload(Version.icons),
                db.selectinload(Package.versions)
                .selectinload(Version.displaynames)
                .joinedload(DisplayName.language),
                db.selectinload(Package.versions).selectinload(Version.builds),
            )
        )
        .unique()
        .scalars()
        .first()
    )
