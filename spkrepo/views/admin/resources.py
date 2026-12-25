# -*- coding: utf-8 -*-
"""Flask-Admin views for reference data and user/screenshot resources."""

import os

from flask import current_app, flash, url_for
from flask_admin.actions import action
from flask_admin.contrib.sqla import ModelView
from flask_admin.contrib.sqla.tools import get_query_for_ids
from flask_admin.form import ImageUploadField
from flask_security import current_user
from markupsafe import Markup
from sqlalchemy.exc import SQLAlchemyError
from wtforms import PasswordField, ValidationError
from wtforms.validators import Regexp

from ...adapters.spk_io import SPK
from ...domain.shared_kernel import is_valid_arch_code
from ...ext import db
from ...models import Architecture, Firmware, Screenshot, Service, User
from ..frontend import invalidate_packages_cache
from ..nas import clear_catalog_cache
from .base import _bool_formatter, _count_formatter

# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------


class UserView(ModelView):
    """View for :class:`~spkrepo.models.User`"""

    def __init__(self, **kwargs):
        super().__init__(User, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("admin")

    can_create = False

    column_list = ("username", "email", "roles", "active", "confirmed_at")
    column_default_sort = [("active", True), ("username", False)]
    column_formatters = {
        "active": _bool_formatter,
        "confirmed_at": lambda v, c, m, p: (
            m.confirmed_at.strftime("%Y-%m-%d %H:%M:%S") if m.confirmed_at else "—"
        ),
    }

    form_columns = ("username", "roles", "active")
    form_overrides = {"password": PasswordField}

    def after_model_change(self, form, model, is_created):
        invalidate_packages_cache()
        clear_catalog_cache()

    def after_model_delete(self, model):
        invalidate_packages_cache()
        clear_catalog_cache()

    @action(
        "01_activate", "Activate", "Are you sure you want to activate selected users?"
    )
    def action_01_activate(self, ids):
        try:
            users = get_query_for_ids(self.get_query(), self.model, ids).all()
            for user in users:
                user.active = True
            db.session.commit()
            flash(
                "User was successfully activated."
                if len(users) == 1
                else f"{len(users)} users were successfully activated."
            )
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Failed to activate users")
            flash("Failed to activate users. Please check the logs.", "error")

    @action(
        "02_deactivate",
        "Deactivate",
        "Are you sure you want to deactivate selected users?",
    )
    def action_02_deactivate(self, ids):
        try:
            users = get_query_for_ids(self.get_query(), self.model, ids).all()
            for user in users:
                user.active = False
            db.session.commit()
            flash(
                "User was successfully deactivated."
                if len(users) == 1
                else f"{len(users)} users were successfully deactivated."
            )
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.exception("Failed to deactivate users")
            flash("Failed to deactivate users. Please check the logs.", "error")


def _validate_arch_code(form, field):
    """WTForms adapter for the domain architecture-code rule."""
    if not is_valid_arch_code(field.data):
        raise ValidationError("Invalid architecture code.")


class ArchitectureView(ModelView):
    """View for :class:`~spkrepo.models.Architecture`"""

    def __init__(self, **kwargs):
        super().__init__(Architecture, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("package_admin")

    can_edit = False
    can_delete = False

    form_excluded_columns = "builds"
    form_args = {
        "code": {"validators": [_validate_arch_code]},
    }

    list_template = "admin/model/download_stats_list.html"

    column_list = (
        "code",
        "download_count",
        "recent_download_count",
        "target_download_count",
        "recent_target_download_count",
    )
    column_labels = {
        "download_count": "By NAS",
        "recent_download_count": "By NAS (90d)",
        "target_download_count": "By Build",
        "recent_target_download_count": "By Build (90d)",
    }
    column_sortable_list = (
        ("code", "code"),
        ("download_count", "download_count"),
        ("recent_download_count", "recent_download_count"),
        ("target_download_count", "target_download_count"),
        ("recent_target_download_count", "recent_target_download_count"),
    )
    column_default_sort = "code"
    column_formatters = {
        "download_count": _count_formatter,
        "recent_download_count": _count_formatter,
        "target_download_count": _count_formatter,
        "recent_target_download_count": _count_formatter,
    }


class FirmwareView(ModelView):
    """View for :class:`~spkrepo.models.Firmware`"""

    def __init__(self, **kwargs):
        super().__init__(Firmware, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("package_admin")

    can_edit = False
    can_delete = False

    list_template = "admin/model/download_stats_list.html"

    column_list = (
        "version",
        "build",
        "type",
        "download_count",
        "recent_download_count",
        "target_download_count",
        "recent_target_download_count",
    )
    column_labels = {
        "download_count": "By NAS",
        "recent_download_count": "By NAS (90d)",
        "target_download_count": "By Build",
        "recent_target_download_count": "By Build (90d)",
    }
    column_sortable_list = (
        ("version", "version"),
        ("build", "build"),
        ("type", "type"),
        ("download_count", "download_count"),
        ("recent_download_count", "recent_download_count"),
        ("target_download_count", "target_download_count"),
        ("recent_target_download_count", "recent_target_download_count"),
    )
    column_default_sort = [("type", False), ("build", False)]
    column_formatters = {
        "download_count": _count_formatter,
        "recent_download_count": _count_formatter,
        "target_download_count": _count_formatter,
        "recent_target_download_count": _count_formatter,
    }

    form_columns = ("version", "build", "type")
    form_args = {
        "version": {"validators": [Regexp(SPK.firmware_version_re)]},
        "type": {"validators": [Regexp(SPK.firmware_type_re)]},
    }


class ServiceView(ModelView):
    """View for :class:`~spkrepo.models.Service`"""

    def __init__(self, **kwargs):
        super().__init__(Service, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("package_admin")

    can_edit = False
    can_delete = False
    column_default_sort = "code"


ALLOWED_SCREENSHOT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


def screenshot_namegen(obj, file_data):
    """Generate a collision-free ``screenshot_N.<ext>`` path for an upload.

    Rejects extensions outside ``ALLOWED_SCREENSHOT_EXTENSIONS`` (raises
    ``ValueError`` so the form surfaces a validation error).
    """
    ext = os.path.splitext(file_data.filename)[1].lower()
    if ext not in ALLOWED_SCREENSHOT_EXTENSIONS:
        raise ValueError(f"Invalid screenshot file extension: {ext!r}")
    i = 1
    while os.path.exists(
        os.path.join(
            current_app.config["DATA_PATH"],
            obj.package.name,
            f"screenshot_{i}{ext}",
        )
    ):
        i += 1
    return os.path.join(obj.package.name, f"screenshot_{i}{ext}")


class ScreenshotView(ModelView):
    """View for :class:`~spkrepo.models.Screenshot`"""

    def __init__(self, **kwargs):
        super().__init__(Screenshot, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("package_admin")

    can_edit = False

    column_labels = {
        "package.name": "Package Name",
        "path": "Screenshot",
    }

    def _display(view, context, model, name):
        safe_url = Markup.escape(url_for("nas.data", path=model.path))
        return Markup(f'<img src="{safe_url}" alt="screenshot" height="100">')

    column_formatters = {"path": _display}
    column_sortable_list = (("package", "package.name"),)
    column_default_sort = "package.name"
    column_filters = ("package.name",)

    def on_model_delete(self, model):
        """Delete the screenshot file from disk."""
        screenshot_path = os.path.join(current_app.config["DATA_PATH"], model.path)
        if os.path.exists(screenshot_path):
            os.remove(screenshot_path)

    form_overrides = {"path": ImageUploadField}
    form_args = {
        "path": {
            "label": "Screenshot",
            "namegen": screenshot_namegen,
            "base_path": lambda: current_app.config["DATA_PATH"],
        }
    }
