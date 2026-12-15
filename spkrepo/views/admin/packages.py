# -*- coding: utf-8 -*-
"""Flask-Admin views for packages, versions and builds."""

import os
import shutil
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

from flask import current_app, request
from flask_admin import expose
from flask_admin.contrib.sqla import ModelView
from flask_admin.contrib.sqla.form import get_form
from flask_admin.contrib.sqla.tools import get_query_for_ids
from flask_security import current_user
from markupsafe import Markup
from wtforms.validators import Regexp

from ... import storage as storage_service
from ...adapters.spk_io import SPK
from ...ext import db
from ...models import (
    Architecture,
    Build,
    DownloadStat,
    Firmware,
    Package,
    PackageDownloadCounts,
    Version,
)
from ..frontend import invalidate_packages_cache
from ..nas import clear_catalog_cache
from .actions import ActivationActionsMixin, MaintainerScopedMixin, SignResyncMixin
from .base import (
    _apply_archived_filter,
    _bool_formatter,
    _count_formatter,
    _storage_formatter,
    _users_with_role,
)

# ---------------------------------------------------------------------------
# Mixin for prev/next navigation on admin details views
# ---------------------------------------------------------------------------


class DetailsNavigationMixin:
    """
    Mixin that adds prev/next navigation to the admin details view.

    Computes the previous and next record IDs relative to the current
    one, honoring the originating list view's sort, filters, and search.
    Exposes them to the template as ``prev_id`` / ``next_id``.
    """

    def _list_url_args(self):
        """Return the originating list view's URL query parameters."""
        return_url = request.args.get("url", "")
        if not return_url:
            return {}
        return parse_qs(urlparse(return_url).query)

    def _active_filters(self, qs):
        """Return the ``flt*`` filters active on the originating list view.

        Parses them into the (index, name, value) tuples Flask-Admin expects.
        """
        if not qs or not self._filter_args:
            return []
        filters = []
        for arg, values in qs.items():
            if not arg.startswith("flt") or "_" not in arg or not values:
                continue
            pos, key = arg[3:].split("_", 1)
            if key in self._filter_args:
                idx, flt = self._filter_args[key]
                value = values[0]
                if flt.validate(value):
                    filters.append((int(pos), (idx, flt.name, value)))
        return [f[1] for f in sorted(filters, key=lambda n: n[0])]

    def _list_args(self, qs):
        """Return (sort_idx, desc, search) from the list view's URL query."""
        sort_idx = None
        desc = False
        search = None
        if "sort" in qs and qs["sort"][0]:
            sort_idx = int(qs["sort"][0])
            desc = "desc" in qs and qs["desc"][0] == "1"
        if "search" in qs and qs["search"][0]:
            search = qs["search"][0]
        return sort_idx, desc, search

    def _adjacent_ids(self, obj_id):
        """Return (prev_id, next_id) relative to obj_id in the list order."""
        qs = self._list_url_args()
        query = self.get_query()
        joins = {}

        filters = self._active_filters(qs)
        if filters:
            query, _, joins, _ = self._apply_filters(query, None, joins, {}, filters)

        sort_idx, desc, search = self._list_args(qs)
        if search and self._search_supported:
            query, _, joins, _ = self._apply_search(query, None, joins, {}, search)

        sort_column = None
        if sort_idx is not None:
            col_tuple = self._get_column_by_idx(sort_idx)
            if col_tuple:
                sort_column = col_tuple[0]
        query, joins = self._apply_sorting(query, joins, sort_column, desc)

        # Custom archived filter on PackageView is not a standard flt* filter
        if hasattr(self.model, "has_active_builds"):
            query = _apply_archived_filter(query, qs.get("archived", [None])[0])

        ids = [row[0] for row in query.with_entities(self.model.id).all()]
        if obj_id not in ids:
            return None, None
        pos = ids.index(obj_id)
        prev_id = ids[pos - 1] if pos > 0 else None
        next_id = ids[pos + 1] if pos < len(ids) - 1 else None
        self._current_pos = pos + 1
        self._current_total = len(ids)
        return prev_id, next_id

    def _details_sections(self):
        """Build [(title, [(column, label), ...]), ...] for the template.

        Groups ``column_details_list`` by the view's ``details_sections``
        mapping, preserving column order and resolving labels.
        """
        labels = dict(self._details_columns)
        sections = getattr(self, "details_sections", None)
        if not sections:
            return [("", labels.items())]
        result = []
        for title, cols in sections.items():
            result.append((title, [(c, labels[c]) for c in cols if c in labels]))
        return result

    @expose("/details/")
    def details_view(self):
        """Render the details view with prev/next nav and sectioned layout."""
        obj_id = request.args.get("id", type=int)
        self._current_pos = None
        self._current_total = None
        prev_id, next_id = self._adjacent_ids(obj_id) if obj_id else (None, None)
        self._template_args["prev_id"] = prev_id
        self._template_args["next_id"] = next_id
        self._template_args["current_pos"] = self._current_pos
        self._template_args["current_total"] = self._current_total
        self._template_args["details_sections"] = self._details_sections()
        return super().details_view()


class PackageView(DetailsNavigationMixin, ModelView):
    """View for :class:`~spkrepo.models.Package`"""

    def __init__(self, **kwargs):
        super().__init__(Package, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and current_user.has_role("package_admin")

    @property
    def can_create(self):
        return current_user.has_role("package_admin")

    @property
    def can_edit(self):
        return current_user.has_role("package_admin")

    @property
    def can_delete(self):
        return current_user.has_role("admin")

    def get_edit_form(self):
        edit_form_columns = tuple(c for c in self.form_columns if c != "name")
        converter = self.model_form_converter(self.session, self)
        form_class = get_form(
            self.model,
            converter,
            base_class=self.form_base_class,
            only=edit_form_columns,
            exclude=self.form_excluded_columns,
            field_args=self.form_args,
            extra_fields=self.form_extra_fields,
        )
        return form_class

    def on_model_change(self, form, model, is_created):
        """Create the package's data directory when a new package is added."""
        if is_created:
            package_path = os.path.join(current_app.config["DATA_PATH"], model.name)
            if not os.path.exists(package_path):
                os.mkdir(package_path)

    def on_model_delete(self, model):
        """Remove the package's data directory and all of its files."""
        package_path = os.path.join(current_app.config["DATA_PATH"], model.name)
        if os.path.exists(package_path):
            shutil.rmtree(package_path)

    def after_model_change(self, form, model, is_created):
        invalidate_packages_cache()
        clear_catalog_cache()

    def after_model_delete(self, model):
        invalidate_packages_cache()
        clear_catalog_cache()

    can_view_details = True
    details_template = "admin/package_detail.html"
    list_template = "admin/model/package_list.html"

    @expose("/details/")
    def details_view(self):
        """Details view with the download-breakdown charts added."""
        self._template_args["arch_breakdown"] = self._get_arch_breakdown()
        self._template_args["firmware_breakdown"] = self._get_firmware_breakdown()
        return super().details_view()

    def _get_arch_breakdown(self):
        """Top-3 architectures by downloads (last 90 days) for the detail chart."""
        pkg_id = request.args.get("id", type=int)
        if not pkg_id:
            return None
        cutoff = date.today() - timedelta(days=90)
        rows = db.session.execute(
            db.select(
                Architecture.code,
                db.func.sum(DownloadStat.count).label("total"),
            )
            .join(Architecture, Architecture.id == DownloadStat.architecture_id)
            .where(
                db.and_(
                    DownloadStat.package_id == pkg_id,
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

    def _get_firmware_breakdown(self):
        """Top-3 firmware builds by downloads (last 90 days) for the detail chart."""
        pkg_id = request.args.get("id", type=int)
        if not pkg_id:
            return None
        cutoff = date.today() - timedelta(days=90)
        rows = db.session.execute(
            db.select(
                Firmware.version,
                Firmware.build,
                db.func.sum(DownloadStat.count).label("total"),
            )
            .join(Firmware, Firmware.build == DownloadStat.firmware_build)
            .where(
                db.and_(
                    DownloadStat.package_id == pkg_id,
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

    def get_query(self):
        """List query, outer-joined to download counts and archived-filtered.

        The explicit outer join lets Flask-Admin sort on the matview columns
        directly; without it NULLs (packages with no download_stat rows) sort
        above real values in descending order. The COALESCE in
        ``column_sortable_list`` fixes that, and ``?archived=yes|no`` filters
        on :attr:`Package.has_active_builds`.
        """
        q = (
            super()
            .get_query()
            .outerjoin(
                PackageDownloadCounts,
                Package.id == PackageDownloadCounts.package_id,
            )
        )
        return _apply_archived_filter(q, request.args.get("archived"))

    def get_count_query(self):
        """Count query, applying the same ``?archived=`` filter as the list."""
        return _apply_archived_filter(
            super().get_count_query(), request.args.get("archived")
        )

    column_list = (
        "name",
        "author",
        "maintainers",
        "download_count",
        "recent_download_count",
        "last_download_date",
        "insert_date",
    )
    column_sortable_list = (
        ("name", "name"),
        ("author", "author.username"),
        ("insert_date", "insert_date"),
        ("download_count", db.func.coalesce(PackageDownloadCounts.download_count, 0)),
        (
            "recent_download_count",
            db.func.coalesce(PackageDownloadCounts.recent_download_count, 0),
        ),
        ("last_download_date", "last_download_date"),
    )
    column_default_sort = "name"
    column_formatters = {
        "insert_date": lambda v, c, m, p: (
            m.insert_date.strftime("%Y-%m-%d") if m.insert_date else None
        ),
        "download_count": lambda v, c, m, p: (
            f"{m.download_counts.download_count:,}"
            if m.download_counts and m.download_counts.download_count
            else "0"
        ),
        "recent_download_count": lambda v, c, m, p: (
            f"{m.download_counts.recent_download_count:,}"
            if m.download_counts and m.download_counts.recent_download_count
            else "0"
        ),
        "last_download_date": lambda v, c, m, p: (
            m.last_download_date.strftime("%Y-%m-%d") if m.last_download_date else "—"
        ),
    }

    column_formatters_detail = {
        "insert_date": lambda v, c, m, p: m.insert_date.strftime("%Y-%m-%d %H:%M:%S"),
        "has_active_builds": lambda v, c, m, p: (
            Markup('<i class="fa fa-check-circle text-success"></i>')
            if not m.has_active_builds
            else Markup('<i class="fa fa-times-circle text-danger"></i>')
        ),
    }
    column_labels = {
        "download_count": "Downloads",
        "recent_download_count": "Downloads (90d)",
        "last_download_date": "Last Download",
        "author.username": "Author",
        "has_active_builds": "Archived",
        "arch_breakdown": "Top Architectures (90d)",
        "firmware_breakdown": "Top Firmwares (90d)",
    }
    column_filters = (
        "name",
        "author.username",
    )
    column_details_list = (
        "name",
        "author",
        "maintainers",
        "has_active_builds",
        "insert_date",
        "download_count",
        "recent_download_count",
        "last_download_date",
        "arch_breakdown",
        "firmware_breakdown",
    )
    details_sections = {
        "Identity": ("name",),
        "People": ("author", "maintainers"),
        "Status": ("has_active_builds",),
        "Date": ("insert_date",),
        "Analytics": (
            "download_count",
            "recent_download_count",
            "last_download_date",
            "arch_breakdown",
            "firmware_breakdown",
        ),
    }

    form_columns = ("name", "author", "maintainers")
    form_args = {
        "name": {"validators": [Regexp(SPK.package_re)]},
        "author": {"query_factory": lambda: _users_with_role("package_admin")},
        "maintainers": {"query_factory": lambda: _users_with_role("developer")},
    }


class VersionView(
    DetailsNavigationMixin,
    SignResyncMixin,
    MaintainerScopedMixin,
    ActivationActionsMixin,
    ModelView,
):
    """View for :class:`~spkrepo.models.Version`"""

    _maintainer_joins = (Version.package,)

    def __init__(self, **kwargs):
        super().__init__(Version, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and any(
            map(current_user.has_role, ("developer", "package_admin"))
        )

    can_create = False
    can_edit = False
    can_view_details = True

    @property
    def can_delete(self):
        return current_user.has_role("admin")

    def _iter_builds(self, ids):
        """Yield (label, build) for every build under the selected versions."""
        versions = get_query_for_ids(self.get_query(), self.model, ids).all()
        for version in versions:
            for build in version.builds:
                label = os.path.basename(build.path) if build.path else str(build.id)
                yield label, build

    def _deactivated_message(self, ids, builds):
        """Report the number of selected versions, not builds."""
        count = len(get_query_for_ids(self.get_query(), self.model, ids).all())
        return (
            "Builds on version were successfully deactivated."
            if count == 1
            else f"Builds have been successfully deactivated for {count} versions."
        )

    def on_model_delete(self, model):
        """Delete each build's remote/sidecar files and the version directory."""
        for build in model.builds:
            if build.storage == "remote":
                storage_service.delete(build.path)
                storage_service.purge_cdn("/" + build.path)
            sidecar = os.path.join(
                current_app.config["DATA_PATH"], build.path + ".json"
            )
            if os.path.exists(sidecar):
                os.remove(sidecar)
        version_path = os.path.join(
            current_app.config["DATA_PATH"], model.package.name, str(model.version)
        )
        if os.path.exists(version_path):
            shutil.rmtree(version_path)

    def _truncate_formatter(view, context, model, name):
        text = getattr(model, name)
        if not text:
            return text
        if len(text) > 250:
            return Markup(f"{Markup.escape(text[:250])}...")
        return Markup.escape(text)

    column_list = (
        "package",
        "version",
        "upstream_version",
        "beta",
        "all_builds_active",
        "all_builds_uploaded",
        "total_size",
        "insert_date",
    )
    column_details_list = (
        "package",
        "version",
        "upstream_version",
        "report_url",
        "distributor",
        "distributor_url",
        "maintainer",
        "maintainer_url",
        "license",
        "insert_date",
        "download_count",
        "recent_download_count",
        "last_download_date",
    )
    details_sections = {
        "Identity": ("package", "version", "upstream_version"),
        "Metadata": (
            "report_url",
            "distributor",
            "distributor_url",
            "maintainer",
            "maintainer_url",
        ),
        "License": ("license",),
        "Date": ("insert_date",),
        "Analytics": (
            "download_count",
            "recent_download_count",
            "last_download_date",
        ),
    }
    column_labels = {
        "package.name": "Package Name",
        "version_string": "Version",
        "dependencies": "Dependencies",
        "all_builds_active": "All Active",
        "all_builds_uploaded": "All Uploaded",
        "total_size": "Total Size",
        "download_count": "Downloads",
        "recent_download_count": "Downloads (90d)",
        "last_download_date": "Last Download",
    }
    column_filters = (
        "package.name",
        "upstream_version",
        "version",
        "beta",
        "all_builds_active",
        "all_builds_uploaded",
    )
    column_sortable_list = (
        ("package", "package.name"),
        ("upstream_version", "upstream_version"),
        ("version", "version"),
        ("beta", "beta"),
        ("insert_date", "insert_date"),
        ("all_builds_active", "all_builds_active"),
        ("all_builds_uploaded", "all_builds_uploaded"),
        ("total_size", "total_size"),
    )
    column_formatters = {
        "insert_date": lambda v, c, m, p: (
            m.insert_date.strftime("%Y-%m-%d") if m.insert_date else None
        ),
        "all_builds_active": _bool_formatter,
        "all_builds_uploaded": _bool_formatter,
        "beta": _bool_formatter,
        "total_size": lambda v, c, m, p: (
            f"{m.total_size / 1024 / 1024:.1f} MB" if m.total_size else None
        ),
    }
    column_formatters_detail = {
        "insert_date": lambda v, c, m, p: m.insert_date.strftime("%Y-%m-%d %H:%M:%S"),
        "all_builds_uploaded": _bool_formatter,
        "license": _truncate_formatter,
        "download_count": _count_formatter,
        "recent_download_count": _count_formatter,
        "last_download_date": lambda v, c, m, p: (
            m.last_download_date.strftime("%Y-%m-%d") if m.last_download_date else "—"
        ),
    }
    column_default_sort = (Version.insert_date, True)


class BuildView(
    DetailsNavigationMixin,
    SignResyncMixin,
    MaintainerScopedMixin,
    ActivationActionsMixin,
    ModelView,
):
    """View for :class:`~spkrepo.models.Build`"""

    _maintainer_joins = (Build.version, Version.package)

    def __init__(self, **kwargs):
        super().__init__(Build, db, **kwargs)

    def is_accessible(self):
        return current_user.is_authenticated and any(
            map(current_user.has_role, ("developer", "package_admin"))
        )

    can_create = False
    can_edit = False
    can_view_details = True

    @property
    def can_delete(self):
        return current_user.has_role("admin")

    def _iter_builds(self, ids):
        """Yield (label, build) for the selected build ids, skipping bad ids."""
        for build_id in ids:
            try:
                build = db.session.get(self.model, int(build_id))
            except (TypeError, ValueError):
                continue
            if build is None:
                continue
            label = os.path.basename(build.path) if build.path else str(build_id)
            yield label, build

    column_list = (
        "version.package",
        "version.version",
        "architectures",
        "firmware_min",
        "publisher",
        "active",
        "storage",
        "insert_date",
    )
    column_labels = {
        "version.package": "Package",
        "version.package.name": "Package Name",
        "version.upstream_version": "Upstream Version",
        "version.version": "Version",
        "architectures.code": "Architecture",
        "firmware_min.version": "Minimum Firmware",
        "firmware_max.version": "Maximum Firmware",
        "publisher.username": "Publisher Username",
        "size": "Package Size",
        "checksum": "Application Checksum",
        "md5": "Package Checksum",
        "install_wizard": "Install Wizard",
        "upgrade_wizard": "Upgrade Wizard",
    }
    column_filters = (
        "version.package.name",
        "version.version",
        "architectures.code",
        "firmware_min.version",
        "publisher.username",
        "storage",
        "active",
    )
    column_sortable_list = (
        ("version.package", "version.package.name"),
        ("version.version", "version.version"),
        ("firmware_min", "firmware_min.build"),
        ("publisher", "publisher.username"),
        ("insert_date", "insert_date"),
        ("storage", "storage"),
        ("active", "active"),
    )
    column_formatters = {
        "insert_date": lambda v, c, m, p: (
            m.insert_date.strftime("%Y-%m-%d") if m.insert_date else None
        ),
        "size": lambda v, c, m, p: (
            f"{m.size / 1024 / 1024:.1f} MB" if m.size else None
        ),
        "storage": _storage_formatter,
        "active": _bool_formatter,
    }
    column_details_list = (
        "version.package",
        "version.version",
        "version.upstream_version",
        "architectures",
        "firmware_min",
        "firmware_max",
        "publisher",
        "path",
        "size",
        "md5",
        "checksum",
        "changelog",
        "install_wizard",
        "upgrade_wizard",
        "startable",
        "signed",
        "active",
        "storage",
        "insert_date",
    )
    details_sections = {
        "Identity": ("version.package", "version.version", "version.upstream_version"),
        "Targets": ("architectures", "firmware_min", "firmware_max"),
        "People": ("publisher",),
        "File": ("path", "size", "md5", "checksum", "changelog"),
        "Features": ("install_wizard", "upgrade_wizard", "startable"),
        "Status": ("signed", "active", "storage"),
        "Date": ("insert_date",),
    }
    column_formatters_detail = {
        "insert_date": lambda v, c, m, p: m.insert_date.strftime("%Y-%m-%d %H:%M:%S"),
        "size": lambda v, c, m, p: (
            f"{m.size / 1024 / 1024:.1f} MB" if m.size else None
        ),
        "storage": _storage_formatter,
        "signed": _bool_formatter,
        "active": _bool_formatter,
        "install_wizard": _bool_formatter,
        "upgrade_wizard": _bool_formatter,
        "startable": _bool_formatter,
    }
    column_default_sort = (Build.insert_date, True)

    def on_model_delete(self, model):
        """Delete the build's remote object, sidecar, and local file."""
        if model.storage == "remote":
            storage_service.delete(model.path)
            storage_service.purge_cdn("/" + model.path)
        sidecar = os.path.join(current_app.config["DATA_PATH"], model.path + ".json")
        if os.path.exists(sidecar):
            os.remove(sidecar)
        build_path = os.path.join(current_app.config["DATA_PATH"], model.path)
        if os.path.exists(build_path):
            os.remove(build_path)

    def after_model_change(self, form, model, is_created):
        invalidate_packages_cache()
        clear_catalog_cache()

    def after_model_delete(self, model):
        invalidate_packages_cache()
        clear_catalog_cache()
