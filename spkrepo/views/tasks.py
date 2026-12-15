# -*- coding: utf-8 -*-
"""Celery ``ops``-queue tasks: metadata resync and storage round-trips.

Thin transport adapters: wire local/S3/SQLAlchemy collaborators to the task
use cases in :mod:`spkrepo.application.tasks`, and apply Celery retry policy.
"""

from flask import current_app

from .. import storage
from ..application import tasks as task_services
from ..application.tasks import TaskOutcome
from ..composition import task_adapters
from ..ext import celery, db
from .frontend import invalidate_packages_cache
from .nas import clear_catalog_cache


class _FlaskCacheInvalidator:
    """CachePort adapter for the task use cases."""

    def invalidate_packages(self):
        invalidate_packages_cache()

    def invalidate_catalog(self):
        clear_catalog_cache()


def _adapters():
    return task_adapters(db.session, current_app.config["DATA_PATH"])


def _cache():
    return _FlaskCacheInvalidator()


def _retry_or_error(task, build_id, build_label, task_type, exc):
    """Retry unexpected failures, returning an error outcome when exhausted."""
    try:
        raise task.retry(exc=exc)
    except task.MaxRetriesExceededError:
        return TaskOutcome(
            "error",
            build_id,
            build_label,
            type=task_type,
            error=str(exc),
        ).to_dict()


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def resync_build_metadata(self, build_id, build_label):
    """Re-read build metadata from sidecar or SPK and reapply to DB.

    If the build has a sidecar (Object Storage), reads metadata from the
    sidecar. Otherwise parses the local .spk file and checks consistency
    against siblings.
    """
    try:
        store, files = _adapters()
        outcome = task_services.resync_build_metadata(
            build_id,
            build_label,
            store=store,
            files=files,
            cache=_cache(),
        )
    except Exception as exc:
        return _retry_or_error(self, build_id, build_label, None, exc)
    return outcome.to_dict()


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def resync_build_file(self, build_id, build_label):
    """Recalculate md5 and size from sidecar or local file."""
    try:
        store, files = _adapters()
        outcome = task_services.resync_build_file(
            build_id,
            build_label,
            store=store,
            files=files,
            cache=_cache(),
        )
    except Exception as exc:
        return _retry_or_error(self, build_id, build_label, None, exc)
    return outcome.to_dict()


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def upload_to_storage(self, build_id, build_label):
    """Upload a signed local build to Object Storage and write its sidecar.

    Writes a ``<path>.json`` sidecar (INFO + derived flags + hashes) and
    flips ``storage`` to ``remote``. Does not require the build to be active:
    inactive builds may be uploaded to free local disk.

    The sidecar is written atomically through a short, directory-local temp
    name (rather than ``<sidecar>.tmp``) so the name stays independent of the
    build path and cannot exceed the filesystem's per-name length limit.
    ``io.open`` keeps the usual umask-based permissions.
    """
    store, files = _adapters()
    outcome = task_services.upload_to_storage(
        build_id,
        build_label,
        store=store,
        files=files,
        storage=storage,
        cdn=storage,
    )
    return outcome.to_dict()


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def rehome_from_storage(self, build_id, build_label):
    """Download a build from Object Storage back to local disk for editing."""
    try:
        store, files = _adapters()
        outcome = task_services.rehome_from_storage(
            build_id,
            build_label,
            store=store,
            files=files,
            storage=storage,
            cdn=storage,
            cache=_cache(),
        )
    except Exception as exc:
        return _retry_or_error(self, build_id, build_label, "rehome", exc)
    return outcome.to_dict()
