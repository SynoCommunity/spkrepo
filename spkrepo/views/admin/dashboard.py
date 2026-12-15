# -*- coding: utf-8 -*-
"""Flask-Admin landing page and background-task status views."""

from celery.result import AsyncResult
from flask import abort, jsonify, redirect, url_for
from flask_admin import AdminIndexView, BaseView, expose
from flask_security import current_user
from flask_wtf.csrf import generate_csrf

from ...adapters.admin_repository import admin_download_charts, admin_index_stats
from ...ext import celery
from .base import _clear_task_ids, _get_task_ids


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
        ) = admin_index_stats(is_privileged, current_user)

        fw_chart, arch_chart, pkg_chart = admin_download_charts(
            is_privileged, current_user
        )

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
