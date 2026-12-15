# -*- coding: utf-8 -*-
"""SQLAlchemy read queries for the Flask-Admin dashboard and package details."""

from datetime import date, timedelta

from ..application.charts import shape_package_chart
from ..ext import db
from ..models import (
    Architecture,
    Build,
    DownloadStat,
    Firmware,
    Package,
    PackageDownloadCounts,
    Role,
    User,
    Version,
)


def users_with_role(role_name):
    """Return users holding ``role_name``, ordered by username."""
    return (
        db.session.execute(
            db.select(User)
            .join(User.roles)
            .where(Role.name == role_name)
            .order_by(User.username)
        )
        .scalars()
        .unique()
        .all()
    )


def filter_archived(query, archived):
    """Apply the PackageView ``?archived=yes|no`` filter to a query."""
    if archived == "yes":
        return query.filter(~Package.has_active_builds)
    if archived == "no":
        return query.filter(Package.has_active_builds)
    return query


def package_list_query(query, archived):
    """Add download-count joins and the archived filter to a package query."""
    query = query.outerjoin(
        PackageDownloadCounts,
        Package.id == PackageDownloadCounts.package_id,
    )
    return filter_archived(query, archived)


def _filter_maintainer(query, user):
    """Restrict a Package-rooted query to packages ``user`` maintains."""
    return query.join(Package.maintainers).filter(User.id == user.id)


def admin_index_stats(is_privileged, user):
    """Collect the admin landing page counters.

    Privileged users (``package_admin``/``admin``) see repository-wide
    figures; others see only packages they maintain. Returns
    ``(package_count, build_count, inactive_build_count, recent_versions,
    recent_downloads, unconfirmed_user_count)``.
    """
    if is_privileged:
        package_count = db.session.scalar(
            db.select(db.func.count()).select_from(Package)
        )
        build_count = db.session.scalar(db.select(db.func.count()).select_from(Build))
        inactive_build_count = db.session.scalar(
            db.select(db.func.count()).select_from(Build).filter_by(active=False)
        )
        recent_versions = (
            db.session.execute(
                db.select(Version).order_by(Version.insert_date.desc()).limit(5)
            )
            .scalars()
            .all()
        )
    else:
        package_count = db.session.scalar(
            db.select(db.func.count()).select_from(
                _filter_maintainer(db.select(Package), user).subquery()
            )
        )
        build_count = db.session.scalar(
            db.select(db.func.count()).select_from(
                _filter_maintainer(
                    db.select(Build).join(Build.version).join(Version.package), user
                ).subquery()
            )
        )
        inactive_build_count = db.session.scalar(
            db.select(db.func.count()).select_from(
                _filter_maintainer(
                    db.select(Build)
                    .filter_by(active=False)
                    .join(Build.version)
                    .join(Version.package),
                    user,
                ).subquery()
            )
        )
        recent_versions = (
            db.session.execute(
                _filter_maintainer(db.select(Version).join(Version.package), user)
                .order_by(Version.insert_date.desc())
                .limit(5)
            )
            .scalars()
            .all()
        )

    cutoff = date.today() - timedelta(days=90)
    if is_privileged:
        recent_downloads = db.session.execute(
            db.select(db.func.coalesce(db.func.sum(DownloadStat.count), 0)).where(
                DownloadStat.date >= cutoff
            )
        ).scalar()
    else:
        recent_downloads = db.session.execute(
            db.select(db.func.coalesce(db.func.sum(DownloadStat.count), 0))
            .join(Package, Package.id == DownloadStat.package_id)
            .join(Package.maintainers)
            .where(
                db.and_(
                    User.id == user.id,
                    DownloadStat.date >= cutoff,
                )
            )
        ).scalar()

    unconfirmed_user_count = (
        db.session.scalar(
            db.select(db.func.count()).select_from(User).filter_by(confirmed_at=None)
        )
        if user.has_role("admin")
        else None
    )

    return (
        package_count,
        build_count,
        inactive_build_count,
        recent_versions,
        recent_downloads,
        unconfirmed_user_count,
    )


def admin_download_charts(is_privileged, user):
    """Build the three admin landing page charts.

    Returns ``(fw_chart, arch_chart, pkg_chart)``, each keyed by the 7/30/90
    day windows. Non-privileged users only see their maintained packages.
    """
    fw_chart = {}
    arch_chart = {}
    pkg_chart = {}
    today = date.today()
    for label, days in (("7d", 7), ("30d", 30), ("90d", 90)):
        cutoff = today - timedelta(days=days)

        q = (
            db.select(
                Firmware.version,
                db.func.coalesce(db.func.sum(DownloadStat.count), 0),
            )
            .select_from(Firmware)
            .join(
                DownloadStat,
                DownloadStat.firmware_build == Firmware.build,
                isouter=True,
            )
        )
        if not is_privileged:
            q = (
                q.join(Package, Package.id == DownloadStat.package_id)
                .join(Package.maintainers)
                .where(User.id == user.id)
            )
        fw_chart[label] = [
            (ver, int(total))
            for ver, total in db.session.execute(
                q.where(DownloadStat.date >= cutoff)
                .group_by(Firmware.version)
                .order_by(db.desc(db.func.coalesce(db.func.sum(DownloadStat.count), 0)))
                .limit(10)
            ).all()
            if total
        ]

        # Step 1: get top-10 packages by total downloads
        pq = (
            db.select(
                Package.name,
                Package.id,
                db.func.coalesce(db.func.sum(DownloadStat.count), 0),
            )
            .select_from(Package)
            .join(
                DownloadStat,
                DownloadStat.package_id == Package.id,
                isouter=True,
            )
        )
        if not is_privileged:
            pq = pq.join(Package.maintainers).where(User.id == user.id)
        top_pkgs = [
            (name, pid)
            for name, pid, total in db.session.execute(
                pq.where(DownloadStat.date >= cutoff)
                .group_by(Package.name, Package.id)
                .order_by(db.desc(db.func.coalesce(db.func.sum(DownloadStat.count), 0)))
                .limit(10)
            ).all()
            if total
        ]

        # Step 2: version breakdown for those packages
        pkg_ids = [pid for _, pid in top_pkgs]
        pkg_names = [name for name, _ in top_pkgs]
        _ver_str = db.func.coalesce(
            Version.upstream_version + "-" + db.cast(Version.version, db.Unicode),
            "Unknown",
        )
        _ver_sort = db.func.coalesce(Version.version, 0)
        rows = db.session.execute(
            db.select(
                Package.name,
                _ver_str,
                db.func.coalesce(db.func.sum(DownloadStat.count), 0),
            )
            .join(
                DownloadStat,
                DownloadStat.package_id == Package.id,
            )
            .outerjoin(Build, Build.id == DownloadStat.build_id)
            .outerjoin(Version, Version.id == Build.version_id)
            .where(
                Package.id.in_(pkg_ids),
                DownloadStat.date >= cutoff,
            )
            .group_by(Package.name, _ver_str, _ver_sort)
            .order_by(Package.name, db.desc(_ver_sort))
        ).all()

        pkg_chart[label] = shape_package_chart(pkg_names, rows)

        q = (
            db.select(
                Architecture.code,
                db.func.coalesce(db.func.sum(DownloadStat.count), 0),
            )
            .select_from(Architecture)
            .join(
                DownloadStat,
                DownloadStat.architecture_id == Architecture.id,
                isouter=True,
            )
        )
        if not is_privileged:
            q = (
                q.join(Package, Package.id == DownloadStat.package_id)
                .join(Package.maintainers)
                .where(User.id == user.id)
            )
        arch_chart[label] = [
            (code, int(total))
            for code, total in db.session.execute(
                q.where(DownloadStat.date >= cutoff)
                .group_by(Architecture.code)
                .order_by(db.desc(db.func.coalesce(db.func.sum(DownloadStat.count), 0)))
                .limit(10)
            ).all()
            if total
        ]

    return fw_chart, arch_chart, pkg_chart


def package_arch_breakdown(package_id, days=90):
    """Top-3 architectures by downloads for a package detail chart."""
    cutoff = date.today() - timedelta(days=days)
    rows = db.session.execute(
        db.select(
            Architecture.code,
            db.func.sum(DownloadStat.count).label("total"),
        )
        .join(Architecture, Architecture.id == DownloadStat.architecture_id)
        .where(
            db.and_(
                DownloadStat.package_id == package_id,
                DownloadStat.date >= cutoff,
            )
        )
        .group_by(Architecture.code)
        .order_by(db.desc("total"))
        .limit(3)
    ).all()
    if not rows:
        return None
    grand_total = sum(total for _, total in rows)
    return [(code, total, total / grand_total * 100) for code, total in rows]


def package_firmware_breakdown(package_id, days=90):
    """Top-3 firmware builds by downloads for a package detail chart."""
    cutoff = date.today() - timedelta(days=days)
    rows = db.session.execute(
        db.select(
            Firmware.version,
            Firmware.build,
            db.func.sum(DownloadStat.count).label("total"),
        )
        .join(Firmware, Firmware.build == DownloadStat.firmware_build)
        .where(
            db.and_(
                DownloadStat.package_id == package_id,
                DownloadStat.date >= cutoff,
            )
        )
        .group_by(Firmware.version, Firmware.build)
        .order_by(db.desc("total"))
        .limit(3)
    ).all()
    if not rows:
        return None
    grand_total = sum(total for _, _, total in rows)
    return [
        (f"{ver}-{build}", total, total / grand_total * 100)
        for ver, build, total in rows
    ]
