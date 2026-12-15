# -*- coding: utf-8 -*-
"""Reusable Flask-Admin action, permission and scoping mixins."""

import io
import os

from flask import abort, current_app, flash, request
from flask_admin.actions import action
from flask_security import current_user
from markupsafe import Markup
from sqlalchemy.exc import SQLAlchemyError

from ...adapters.spk_io import SPK
from ...application.signing import plan_sign, plan_unsign
from ...ext import db
from ...models import Package, User
from ..frontend import invalidate_packages_cache
from ..nas import clear_catalog_cache
from ..tasks import (
    rehome_from_storage,
    resync_build_file,
    resync_build_metadata,
    upload_to_storage,
)
from .base import (
    _detect_and_fix_signed,
    _flash_action_results,
    _resync_build_file,
    _run_activation_action,
    _store_task_tasks,
)

# ---------------------------------------------------------------------------
# Mixin for sign / unsign / resync actions shared by VersionView & BuildView
# ---------------------------------------------------------------------------


class SignResyncMixin:
    """
    Mixin that provides sign, unsign, resync_info, and resync_file actions,
    plus the corresponding permission guards.

    Subclasses must implement `_iter_builds(ids)` which yields (label, build)
    pairs for the given list of selected ids.
    """

    # -- Permission properties (override in subclass if needed) -------------

    @property
    def can_sign(self):
        return current_user.has_role("admin")

    @property
    def can_unsign(self):
        return current_user.has_role("admin")

    @property
    def can_resync_info(self):
        return current_user.has_role("admin") or current_user.has_role("package_admin")

    @property
    def can_resync_file(self):
        return current_user.has_role("admin") or current_user.has_role("package_admin")

    @property
    def can_upload(self):
        return current_user.has_role("admin") or current_user.has_role("package_admin")

    @property
    def can_rehome(self):
        return current_user.has_role("admin") or current_user.has_role("package_admin")

    #: Action name -> permission property name. Consumed by both
    #: :meth:`is_action_allowed` (dropdown) and :meth:`handle_action`
    #: (server guard) so the two can never disagree.
    ACTION_CHECKS = {
        "07_sign": "can_sign",
        "08_unsign": "can_unsign",
        "05_resync_info": "can_resync_info",
        "06_resync_file": "can_resync_file",
        "03_upload": "can_upload",
        "04_rehome": "can_rehome",
    }

    # -- Permission guards --------------------------------------------------

    def _action_check_allowed(self, name):
        """Return True if ``name`` is unrestricted or its role check passes."""
        attr = self.ACTION_CHECKS.get(name)
        return attr is None or getattr(self, attr)

    def is_action_allowed(self, name):
        """Hide role-restricted actions from the dropdown for other roles."""
        if not self._action_check_allowed(name):
            return False
        return super().is_action_allowed(name)

    def handle_action(self, return_view=None):
        """Server-side guard: 403 if the posted action's role check fails."""
        if not self._action_check_allowed(request.form.get("action")):
            abort(403)
        return super().handle_action(return_view)

    # -- Subclass contract --------------------------------------------------

    def _iter_builds(self, ids):
        """
        Yield (label, build) for each build implied by the selected ids.
        Override in VersionView to expand version -> builds.
        """
        raise NotImplementedError

    # -- Task queueing ------------------------------------------------------

    def _queue_build_tasks(
        self, ids, task, task_type, verb, empty_message, predicate=None
    ):
        """Queue ``task`` per selected build and flash a summary.

        ``predicate`` optionally filters the builds yielded by
        :meth:`_iter_builds`; ``verb`` labels the flash (e.g. "upload") and
        ``empty_message`` is shown when nothing qualifies.
        """
        tasks = []
        for label, build in self._iter_builds(ids):
            if predicate is not None and not predicate(build):
                continue
            result = task.delay(build.id, str(build))
            tasks.append({"id": result.id, "type": task_type, "label": label})
        if tasks:
            _store_task_tasks(tasks)
            count = len(tasks)
            flash(
                Markup(
                    f"{count} {verb} task(s) queued. "
                    f'<a href="/admin/tasks/">View status</a>',
                ),
                "info",
            )
        else:
            flash(empty_message, "warning")

    # -- Shared actions -----------------------------------------------------

    @action("07_sign", "Sign", "Are you sure you want to sign selected builds?")
    def action_07_sign(self, ids):
        """GPG-sign each selected local build (or recover an existing signature)."""
        try:
            data_path = current_app.config["DATA_PATH"]
            gnupg_configured = current_app.config["GNUPG_PATH"] is not None
            snapshots = []
            for label, build in self._iter_builds(ids):
                snapshot = {
                    "ref": build,
                    "label": label,
                    "storage": build.storage,
                    "signed": build.signed,
                    "has_signature": False,
                    "gnupg_configured": gnupg_configured,
                }
                if build.storage == "local":
                    with io.open(os.path.join(data_path, build.path), "rb+") as f:
                        spk = SPK(f)
                        snapshot["has_signature"] = spk.signature is not None
                snapshots.append(snapshot)
            plan = plan_sign(snapshots)

            failed = [
                (snapshot["label"], "GNUPG_PATH is not configured")
                for snapshot in plan["missing_gnupg"]
            ]
            success = []
            for snapshot in plan["recovered"]:
                snapshot["ref"].signed = True
                db.session.commit()
            for snapshot in plan["to_sign"]:
                label = snapshot["label"]
                build = snapshot["ref"]
                try:
                    with io.open(os.path.join(data_path, build.path), "rb+") as f:
                        spk = SPK(f)
                        spk.sign(
                            current_app.config["GNUPG_TIMESTAMP_URL"],
                            current_app.config["GNUPG_PATH"],
                        )
                        _resync_build_file(build)
                        build.signed = True
                        db.session.commit()
                        success.append(label)
                except Exception as e:
                    current_app.logger.exception("Failed to sign build %s", label)
                    db.session.rollback()
                    failed.append((label, str(e) or "unknown error"))
            if plan["not_local"]:
                flash(
                    "Build(s) in Object Storage must be re-homed before signing: "
                    + ", ".join(s["label"] for s in plan["not_local"]),
                    "warning",
                )
            if plan["recovered"]:
                flash(
                    "Signature status corrected for: "
                    + ", ".join(s["label"] for s in plan["recovered"]),
                    "info",
                )
            _flash_action_results(
                success,
                failed,
                skipped=[s["label"] for s in plan["already_signed"]],
                item_label="build",
            )
        except Exception:  # pragma: no cover
            current_app.logger.exception("Failed to sign builds")
            flash("Failed to sign builds. Please check the logs.", "error")

    @action("08_unsign", "Unsign", "Are you sure you want to unsign selected builds?")
    def action_08_unsign(self, ids):
        """Strip the GPG signature from each selected inactive local build."""
        try:
            data_path = current_app.config["DATA_PATH"]
            snapshots = []
            for label, build in self._iter_builds(ids):
                snapshot = {
                    "ref": build,
                    "label": label,
                    "storage": build.storage,
                    "active": build.active,
                    "has_signature": False,
                }
                if build.storage == "local" and not build.active:
                    with io.open(os.path.join(data_path, build.path), "rb+") as f:
                        spk = SPK(f)
                        snapshot["has_signature"] = spk.signature is not None
                snapshots.append(snapshot)
            plan = plan_unsign(snapshots)

            success = []
            failed = []
            for snapshot in plan["to_unsign"]:
                label = snapshot["label"]
                build = snapshot["ref"]
                try:
                    with io.open(os.path.join(data_path, build.path), "rb+") as f:
                        spk = SPK(f)
                        spk.unsign()
                        _resync_build_file(build)
                        build.signed = False
                        db.session.commit()
                        success.append(label)
                except Exception as e:
                    current_app.logger.exception("Failed to unsign build %s", label)
                    db.session.rollback()
                    failed.append((label, str(e) or "unknown error"))
            if plan["not_local"]:
                flash(
                    "Build(s) in Object Storage must be re-homed before unsigning: "
                    + ", ".join(s["label"] for s in plan["not_local"]),
                    "warning",
                )
            if plan["active_skipped"]:
                active_skipped = [s["label"] for s in plan["active_skipped"]]
                count = len(active_skipped)
                flash(
                    (
                        f"Build {active_skipped[0]} must be deactivated before "
                        "unsigning."
                        if count == 1
                        else f"Skipped {count} active builds — deactivate before "
                        f"unsigning: {', '.join(active_skipped)}"
                    ),
                    "warning",
                )
            _flash_action_results(
                success,
                failed,
                skipped=[s["label"] for s in plan["not_signed"]],
                item_label="build",
            )
        except Exception:  # pragma: no cover
            current_app.logger.exception("Failed to unsign builds")
            flash("Failed to unsign builds. Please check the logs.", "error")

    @action(
        "03_upload",
        "Upload",
        "Upload selected builds to Object Storage?",
    )
    def action_03_upload(self, ids):
        """Queue an upload_to_storage task per selected signed local build."""
        self._queue_build_tasks(
            ids,
            upload_to_storage,
            "upload",
            "upload",
            "No builds found to upload (must be local and signed).",
            predicate=lambda build: (
                build.storage == "local"
                and (build.signed or _detect_and_fix_signed(build))
            ),
        )

    @action(
        "04_rehome",
        "Re-home",
        "Download selected builds from Object Storage for local editing?",
    )
    def action_04_rehome(self, ids):
        """Queue a rehome_from_storage task per selected remote build."""
        self._queue_build_tasks(
            ids,
            rehome_from_storage,
            "rehome",
            "re-home",
            "No builds found to re-home (must be inactive and in Object Storage).",
            predicate=lambda build: not build.active and build.storage == "remote",
        )

    @action(
        "05_resync_info",
        "Resync Info",
        "Reapply INFO metadata from selected builds?",
    )
    def action_05_resync_info(self, ids):
        """Queue a metadata resync per selected build (sidecar or SPK)."""
        self._queue_build_tasks(
            ids,
            resync_build_metadata,
            "resync_info",
            "resync",
            "No builds found to resync.",
        )

    @action(
        "06_resync_file",
        "Resync File",
        "Recalculate md5 and size from selected build files?",
    )
    def action_06_resync_file(self, ids):
        """Queue an md5/size recalculation per selected build."""
        self._queue_build_tasks(
            ids,
            resync_build_file,
            "resync_file",
            "file resync",
            "No builds found to resync.",
        )


class MaintainerScopedMixin:
    """Restrict list and count queries to the current user's packages.

    ``package_admin`` users see every package; everyone else (``developer``)
    sees only packages they maintain. Subclasses set :attr:`_maintainer_joins`
    to the relationship path from their model to :class:`Package`.
    """

    #: Relationship path from the view's model to Package.
    _maintainer_joins = ()

    def _scope_to_maintainer(self, q):
        if current_user.has_role("package_admin"):
            return q
        for join in self._maintainer_joins:
            q = q.join(join)
        return q.join(Package.maintainers).filter(User.id == current_user.id)

    def get_query(self):
        """List query, scoped to the maintainer's packages for developers."""
        return self._scope_to_maintainer(super().get_query())

    def get_count_query(self):
        """Count query, scoped like :meth:`get_query`."""
        return self._scope_to_maintainer(super().get_count_query())


class ActivationActionsMixin:
    """Activate/deactivate actions shared by VersionView and BuildView.

    Selection is expanded through :meth:`_iter_builds`, so both views act on
    the same build set as the sign/resync actions. :meth:`_deactivated_message`
    is overridable because the two views report different units (versions vs
    builds).
    """

    def _selected_builds(self, ids):
        """Return the builds implied by the selected ids."""
        return [build for _, build in self._iter_builds(ids)]

    def _deactivated_message(self, ids, builds):
        """Summary flashed after deactivation (builds by default)."""
        count = len(builds)
        return (
            "Build was successfully deactivated."
            if count == 1
            else f"{count} builds were successfully deactivated."
        )

    @action(
        "01_activate", "Activate", "Are you sure you want to activate selected builds?"
    )
    def action_01_activate(self, ids):
        """Activate the selected builds, queuing uploads where configured."""
        try:
            _run_activation_action(self._selected_builds(ids))
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Failed to activate builds")
            flash("Failed to activate builds. Please check the logs.", "error")

    @action(
        "02_deactivate",
        "Deactivate",
        "Are you sure you want to deactivate selected builds?",
    )
    def action_02_deactivate(self, ids):
        """Deactivate the selected builds and invalidate the caches."""
        try:
            builds = self._selected_builds(ids)
            for build in builds:
                build.active = False
            db.session.commit()
            invalidate_packages_cache()
            clear_catalog_cache()
            flash(self._deactivated_message(ids, builds))
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Failed to deactivate builds")
            flash("Failed to deactivate builds. Please check the logs.", "error")
