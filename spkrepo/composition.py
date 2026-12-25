# -*- coding: utf-8 -*-
"""Composition root: single wiring point between transports and adapters.

Transports (CLI, Flask views, Celery tasks) import use-case helpers, read
projections, and parser adapters from here rather than importing concrete
adapters directly. Application modules remain infrastructure-free.
"""

from .adapters import storage
from .adapters.admin_repository import (
    admin_download_charts,
    admin_index_stats,
    filter_archived,
    package_arch_breakdown,
    package_firmware_breakdown,
    package_list_query,
    users_with_role,
)
from .adapters.catalog_repository import (
    architecture_exists,
    catalog_major_for_build,
    language_exists,
    load_catalog_builds,
)
from .adapters.download_stats import SqlAlchemyDownloadStatStore
from .adapters.log_source import S3LogSource
from .adapters.net import get_client_ip
from .adapters.package_repository import (
    default_descriptions,
    latest_version_rows,
    list_architecture_codes,
    package_detail,
)
from .adapters.spk_io import SPK
from .adapters.task_files import LocalTaskFiles
from .adapters.task_store import SqlAlchemyBuildTaskStore
from .adapters.upload_files import LocalUploadFiles
from .adapters.upload_store import SqlAlchemyUploadStore
from .application.ingest import ingest_download_logs
from .application.upload import create_upload

__all__ = [
    "SPK",
    "admin_download_charts",
    "admin_index_stats",
    "architecture_exists",
    "catalog_major_for_build",
    "default_descriptions",
    "filter_archived",
    "get_client_ip",
    "language_exists",
    "latest_version_rows",
    "list_architecture_codes",
    "load_catalog_builds",
    "package_arch_breakdown",
    "package_detail",
    "package_firmware_breakdown",
    "package_list_query",
    "run_ingest_downloads",
    "run_upload",
    "storage",
    "task_adapters",
    "users_with_role",
]


def run_ingest_downloads(session, engine, config, cache_invalidator):
    """Run download-log ingestion with the configured S3 log source."""
    ingest_download_logs(
        S3LogSource.from_config(config),
        SqlAlchemyDownloadStatStore(session, engine),
        cache_invalidator,
    )


def task_adapters(session, data_path):
    """Return the (store, files) adapters for background task use cases."""
    return SqlAlchemyBuildTaskStore(session), LocalTaskFiles(data_path)


def run_upload(spk, actor, *, session, data_path, signer=None):
    """Run the SPK upload use case with SQLAlchemy and local-file adapters."""
    return create_upload(
        spk,
        actor,
        store=SqlAlchemyUploadStore(session),
        files=LocalUploadFiles(data_path),
        signer=signer,
    )
