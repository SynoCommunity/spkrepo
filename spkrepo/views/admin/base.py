# -*- coding: utf-8 -*-
"""Shared helpers and task/cache adapters for Flask-Admin views."""

import io
import json
import os
import uuid

from flask import current_app, flash, session
from flask_security import current_user
from markupsafe import Markup

from ... import storage as storage_service
from ...adapters.spk_io import SPK
from ...ext import cache, db
from ...models import Package, Role, User
from ..frontend import invalidate_packages_cache
from ..nas import clear_catalog_cache
from ..tasks import upload_to_storage

# ---------------------------------------------------------------------------
# Shared formatters
# ---------------------------------------------------------------------------


def _bool_formatter(v, c, m, p):
    """Flask-Admin column formatter: green check / red cross / grey unknown."""
    value = getattr(m, p)
    if value is None:
        return Markup('<i class="fa fa-question-circle text-muted"></i>')
    if value:
        return Markup('<i class="fa fa-check-circle text-success"></i>')
    return Markup('<i class="fa fa-times-circle text-danger"></i>')


def _count_formatter(v, c, m, p):
    """Flask-Admin column formatter: thousands-separated count, "0" if null."""
    value = getattr(m, p)
    return f"{value:,}" if value else "0"


def _storage_formatter(v, c, m, p):
    """Flask-Admin column formatter: cloud for remote, disk for local."""
    if m.storage == "remote":
        return Markup('<i class="fa fa-cloud text-info"></i>')
    if m.storage == "local":
        return Markup('<i class="fa fa-hdd-o text-muted"></i>')
    return Markup('<i class="fa fa-question-circle text-warning"></i>')


def _flash_action_results(successes, failures, skipped=None, item_label="item"):
    """Flash a summary of a batch action: successes, optional skips, errors."""
    if successes:
        count = len(successes)
        flash(
            f"{item_label.capitalize()} {successes[0]} refreshed."
            if count == 1
            else f"Refreshed {count} {item_label}s: {', '.join(successes)}"
        )
    if skipped:
        count = len(skipped)
        flash(
            f"{item_label.capitalize()} {skipped[0]} skipped."
            if count == 1
            else f"Skipped {count} {item_label}s: {', '.join(skipped)}"
        )
    for name, message in failures:
        flash(f"Failed to process {name}: {message}", "error")


def _filter_maintainer(q):
    """Restrict a Package-rooted query to packages the current user maintains."""
    return q.join(Package.maintainers).filter(User.id == current_user.id)


def _users_with_role(role_name: str) -> list[User]:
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


def _apply_archived_filter(q, archived):
    """Apply the PackageView ``?archived=yes|no`` filter to a query."""
    if archived == "yes":
        return q.filter(~Package.has_active_builds)
    if archived == "no":
        return q.filter(Package.has_active_builds)
    return q


def _task_redis_key():
    """Return a per-user Redis key for storing task IDs.

    The key is stored in the session cookie as a short UUID — only 36 bytes,
    well within the 4KB cookie limit regardless of how many tasks are queued.
    The task ID list itself lives in Redis.
    """

    key = session.get("background_task_key")
    if not key:
        key = f"background_tasks:{uuid.uuid4()}"
        session["background_task_key"] = key
    return key


def _store_task_tasks(new_tasks):
    """Append task info dicts to the user's Redis-backed task list.
    Each dict: {"id": str, "type": str, "label": str}
    """
    key = _task_redis_key()
    existing = cache.get(key) or []
    cache.set(key, existing + new_tasks, timeout=86400)


def _get_task_ids():
    """Return the current user's task list from Redis."""
    key = _task_redis_key()
    return cache.get(key) or []


def _clear_task_ids():
    """Remove the current user's task ID list from Redis."""

    key = session.pop("background_task_key", None)
    if key:
        cache.delete(key)


def _detect_and_fix_signed(build):
    """If the local SPK has a signature but build.signed is False, fix it.
    Returns True if the column was updated."""
    if build.signed:
        return False
    if not build.path:
        return False
    spk_path = os.path.join(current_app.config["DATA_PATH"], build.path)
    if not os.path.exists(spk_path):
        return False
    try:
        with io.open(spk_path, "rb") as f:
            spk = SPK(f)
        if spk.signature is not None:
            build.signed = True
            return True
    except Exception:
        # Swallowed deliberately: a corrupt/unreadable SPK must not 500 the
        # admin list view; the build is simply treated as unsigned.
        pass
    return False


def _run_activation_action(builds):
    """Shared activate orchestration for the version/build admin actions.

    Resolves each build's effective signed flag (with signature recovery),
    delegates the activate/reject/upload decision to the application planner
    (:func:`spkrepo.application.activation.plan_activation`), then applies the plan
    (commit, cache invalidation, upload queueing, flashes). Transports differ
    only in how they collect ``builds`` and in ``failure_message``.
    """
    from ...application.activation import plan_activation

    snapshots = []
    for build in builds:
        signed = build.signed or _detect_and_fix_signed(build)
        snapshots.append(
            {
                "ref": build,
                "label": str(build),
                "signed": bool(signed),
                "storage": build.storage,
            }
        )
    plan = plan_activation(snapshots, storage_service.storage_configured())
    for entry in plan["to_activate"]:
        entry["ref"].active = True
    db.session.commit()
    invalidate_packages_cache()
    clear_catalog_cache()

    upload_tasks = []
    for entry in plan["to_upload"]:
        result = upload_to_storage.delay(entry["ref"].id, entry["label"])
        upload_tasks.append(
            {"id": result.id, "type": "upload", "label": entry["label"]}
        )
    if upload_tasks:
        _store_task_tasks(upload_tasks)
    if plan["not_signed"]:
        flash(
            "Build(s) have no signature and cannot be activated: "
            + ", ".join(e["label"] for e in plan["not_signed"]),
            "warning",
        )
    activated = plan["to_activate"]
    if activated:
        if upload_tasks:
            msg = (
                "Build was successfully activated and queued for upload."
                if len(activated) == 1
                else (
                    f"{len(activated)} builds were successfully activated "
                    "and queued for upload."
                )
            )
            flash(Markup(msg + ' <a href="/admin/tasks/">View status</a>'), "info")
        else:
            msg = (
                "Build was successfully activated."
                if len(activated) == 1
                else f"{len(activated)} builds were successfully activated."
            )
            flash(msg, "success")


# ---------------------------------------------------------------------------
# SPK helpers
# ---------------------------------------------------------------------------


def _resync_build_file(build):
    """Recalculate md5 and size from the build file or sidecar."""
    if not build.path:
        raise ValueError("Build has no file path")
    sidecar_path = os.path.join(current_app.config["DATA_PATH"], build.path + ".json")
    if os.path.exists(sidecar_path):
        with io.open(sidecar_path, "r", encoding="utf-8") as f:
            sidecar = json.load(f)
        build.md5 = sidecar["calculated"]["md5"]
        build.size = sidecar["calculated"]["size"]
    else:
        build.md5 = build.calculate_md5()
        build.size = build.calculate_size()
