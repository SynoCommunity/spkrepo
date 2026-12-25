# -*- coding: utf-8 -*-
"""Flask-Admin views and background-action orchestration.

Decisions delegate to :mod:`spkrepo.application` and :mod:`spkrepo.domain`;
the admin package owns HTTP session handling, Celery fan-out, and file
cleanup, split into focused modules (resources, packages, dashboard, actions
and shared helpers). Public view/mixin names are re-exported here.

The imported adapter/task names (``SPK``, ``storage_service``,
``upload_to_storage``) are re-exported as historical composition/patch points.
"""

from ...composition import SPK
from ...composition import storage as storage_service
from ..tasks import upload_to_storage
from .actions import ActivationActionsMixin, MaintainerScopedMixin, SignResyncMixin
from .dashboard import IndexView, TaskStatusView
from .packages import BuildView, DetailsNavigationMixin, PackageView, VersionView
from .resources import (
    ArchitectureView,
    FirmwareView,
    ScreenshotView,
    ServiceView,
    UserView,
    screenshot_namegen,
)

__all__ = [
    "ActivationActionsMixin",
    "SPK",
    "ArchitectureView",
    "BuildView",
    "DetailsNavigationMixin",
    "FirmwareView",
    "IndexView",
    "MaintainerScopedMixin",
    "PackageView",
    "ScreenshotView",
    "ServiceView",
    "SignResyncMixin",
    "TaskStatusView",
    "UserView",
    "VersionView",
    "screenshot_namegen",
    "storage_service",
    "upload_to_storage",
]
