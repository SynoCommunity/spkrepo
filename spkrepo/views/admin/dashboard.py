# -*- coding: utf-8 -*-
"""Flask-Admin landing page and background-task status views."""

from datetime import date, timedelta

from celery.result import AsyncResult
from flask import abort, jsonify, redirect, url_for
from flask_admin import AdminIndexView, BaseView, expose
from flask_security import current_user
from flask_wtf.csrf import generate_csrf

from ...application.charts import shape_package_chart
from ...ext import celery, db
from ...models import (
    Architecture,
    Build,
    DownloadStat,
    Firmware,
    Package,
    User,
    Version,
)
from .base import _clear_task_ids, _filter_maintainer, _get_task_ids

# ---------------------------------------------------------------------------
# Admin index
# ---------------------------------------------------------------------------


def _index_stats(
    is_privileged: bool,
) -> tuple[int, int, int, list[Version], int, int | None]:
    """Collect the admin landing page counters.

    Privileged users (``package_admin``/``admin``) see repository-wide
    figures; others see only packages they maintain. Returns
    ``(package_count, build_count, inactive_build_count, recent_versions,
    recent_downloads)``.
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
                _filter_maintainer(db.select(Package)).subquery()
            )
        )
        build_count = db.session.scalar(
            db.select(db.func.count()).select_from(
                _filter_maintainer(
                    db.select(Build).join(Build.version).join(Version.package)
                ).subquery()
            )
        )
        inactive_build_count = db.session.scalar(
            db.select(db.func.count()).select_from(
                _filter_maintainer(
                    db.select(Build)
                    .filter_by(active=False)
                    .join(Build.version)
                    .join(Version.package)
                ).subquery()
            )
        )
        recent_versions = (
            db.session.execute(
                _filter_maintainer(db.select(Version).join(Version.package))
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
                    User.id == current_user.id,
                    DownloadStat.date >= cutoff,
                )
            )
        ).scalar()

    unconfirmed_user_count = (
        db.session.scalar(
            db.select(db.func.count()).select_from(User).filter_by(confirmed_at=None)
        )
        if current_user.has_role("admin")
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


def _download_charts(is_privileged: bool) -> tuple[dict, dict, dict]:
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
                .where(User.id == current_user.id)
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
            pq = pq.join(Package.maintainers).where(User.id == current_user.id)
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
                .where(User.id == current_user.id)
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


class IndexView(AdminIndexView):
    """Admin landing page: role-gated redirect plus download charts."""

    @expose("/")
    def index(self):
        """Admin landing page: role-gated redirect plus download charts."""
        if not current_user.is_authenticated:
            return redirect(url_for("security.login"))
        if not any(map(current_user.has_role, ("developer", "package_admin", "admin"))):
            abort(403)

        is_privileged = current_user.has_role("package_admin") or current_user.has_role(
            "admin"
        )
        (
            package_count,
            build_count,
            inactive_build_count,
            recent_versions,
            recent_downloads,
            unconfirmed_user_count,
        ) = _index_stats(is_privileged)

        fw_chart, arch_chart, pkg_chart = _download_charts(is_privileged)

        return self.render(
            "admin/index.html",
            package_count=package_count,
            build_count=build_count,
            inactive_build_count=inactive_build_count,
            unconfirmed_user_count=unconfirmed_user_count,
            recent_versions=recent_versions,
            recent_downloads=recent_downloads,
            fw_chart=fw_chart,
            arch_chart=arch_chart,
            pkg_chart=pkg_chart,
        )


# ---------------------------------------------------------------------------
# Task status
# ---------------------------------------------------------------------------


def _collect_task_states() -> tuple[list[dict], int]:
    """Return (tasks, pending_count) for the current user's queued tasks.

    Each task dict carries ``id``, ``type``, ``label`` (from the queued
    entry), ``state``, and ``result`` (the Celery payload once ready),
    matching what the Task Status template renders.
    """
    tasks = []
    pending_count = 0
    for entry in _get_task_ids():
        task_id = entry["id"] if isinstance(entry, dict) else entry
        task_type = entry.get("type", "") if isinstance(entry, dict) else ""
        task_label = entry.get("label", task_id) if isinstance(entry, dict) else task_id
        result = AsyncResult(task_id, app=celery)
        state = result.state
        info = result.info if result.ready() else None
        if state in ("PENDING", "STARTED", "RETRY"):
            pending_count += 1
        tasks.append(
            {
                "id": task_id,
                "type": task_type,
                "label": task_label,
                "state": state,
                "result": info,
            }
        )
    return tasks, pending_count


class TaskStatusView(BaseView):
    """Admin panel page showing the status of queued background tasks."""

    def is_accessible(self):
        return current_user.is_authenticated and any(
            current_user.has_role(r) for r in ("developer", "package_admin", "admin")
        )

    def inaccessible_callback(self, name, **kwargs):
        return redirect(url_for("security.login"))

    @expose("/")
    def index(self):
        """Render the task list with each task's Celery state and progress."""
        tasks, pending_count = _collect_task_states()
        return self.render(
            "admin/task_status.html",
            tasks=tasks,
            pending_count=pending_count,
            csrf_token=generate_csrf,
        )

    @expose("/status/")
    def status_json(self):
        """JSON endpoint polled by the page's auto-refresh."""
        if not self.is_accessible():
            return jsonify({"error": "forbidden"}), 403

        tasks, pending_count = _collect_task_states()
        payload = []
        for task in tasks:
            info = task["result"]
            payload.append(
                {
                    "id": task["id"],
                    "type": task["type"],
                    "state": task["state"],
                    "label": (
                        (info or {}).get("label", task["label"])
                        if isinstance(info, dict)
                        else task["label"]
                    ),
                    "error": (
                        (info or {}).get("error")
                        if isinstance(info, dict)
                        else (str(info) if info else None)
                    ),
                }
            )
        return jsonify({"tasks": payload, "pending_count": pending_count})

    @expose("/clear/", methods=["POST"])
    def clear(self):
        """Clear the current user's task list from Redis."""
        if not self.is_accessible():
            abort(403)
        _clear_task_ids()
        return redirect(url_for("tasks.index"))
