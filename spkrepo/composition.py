# -*- coding: utf-8 -*-
"""Composition root: wire concrete use-case adapters to application use cases.

Transports (CLI, Flask views, Celery tasks) call these helpers for use-case
I/O instead of importing store/file/S3 adapters directly. Read-only query
repositories and the SPK parser remain transport-importable exceptions.
Application modules remain infrastructure-free.
"""

from .adapters.download_stats import SqlAlchemyDownloadStatStore
from .adapters.log_source import S3LogSource
from .adapters.task_files import LocalTaskFiles
from .adapters.task_store import SqlAlchemyBuildTaskStore
from .adapters.upload_files import LocalUploadFiles
from .adapters.upload_store import SqlAlchemyUploadStore
from .application.ingest import ingest_download_logs
from .application.upload import create_upload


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
