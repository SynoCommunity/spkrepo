# -*- coding: utf-8 -*-
"""Download-log ingestion use case.

Coordinates a log source, build/architecture lookups and the download-stat
store; pure parsing, normalisation, counting and row shaping live in
:mod:`spkrepo.domain.downloads`. Adapters supply S3/DB I/O.
"""

import logging
from typing import Protocol

from ..domain.downloads import (
    aggregate_parsed,
    build_upsert_rows,
    iter_downloads,
)

logger = logging.getLogger(__name__)


class LogSourceError(Exception):
    """Raised by a log source adapter when listing, reading, or deleting fails."""


class LogSource(Protocol):
    def list_keys(self) -> list[str]:
        """Return log object keys to ingest."""
        ...

    def iter_lines(self, key: str):
        """Yield raw bytes/str lines for one log object."""
        ...

    def delete(self, key: str) -> None:
        """Delete a successfully processed log object."""
        ...


class DownloadStatStore(Protocol):
    def find_build(self, url_path: str):
        """Return ``(build_id, package_id)`` for a build path, or None."""
        ...

    def find_architecture_id(self, arch_code: str) -> int | None:
        """Return the architecture id for a Synology arch code, or None."""
        ...

    def upsert(self, rows: list[dict]) -> None:
        """Persist aggregated DownloadStat upsert rows and commit."""
        ...

    def refresh_counts(self) -> None:
        """Refresh any read model derived from download counts."""
        ...


def ingest_download_logs(log_source, store, cache_invalidator) -> None:
    """Ingest all available download logs into the download-stat store."""
    try:
        keys = log_source.list_keys()
    except LogSourceError as e:
        logger.error("Failed to list objects in bucket: %s", e)
        return
    if not keys:
        logger.info("No log files to process.")
        return

    logger.info("Processing %d log file(s).", len(keys))

    build_cache = {}  # url_path -> (build_id, package_id) or None
    arch_cache = {}  # arch_code -> architecture_id or None
    parsed_rows: list[tuple] = []
    build_ids: dict = {}
    processed_keys = []

    manual_downloads = 0
    skipped_no_build = 0

    for key in keys:
        try:
            for download in iter_downloads(log_source.iter_lines(key)):
                (
                    url_path,
                    arch_code,
                    firmware_build,
                    record_date,
                    target_firmware_build,
                    target_noarch,
                    download_source,
                ) = download

                if url_path not in build_cache:
                    build_cache[url_path] = store.find_build(url_path)

                cached = build_cache[url_path]
                if cached is None:
                    skipped_no_build += 1
                    continue
                build_id, package_id = cached

                if arch_code is not None:
                    if arch_code not in arch_cache:
                        arch_cache[arch_code] = store.find_architecture_id(arch_code)
                    architecture_id = arch_cache[arch_code]
                else:
                    architecture_id = None

                if download_source == "manual":
                    manual_downloads += 1

                agg_key = (
                    package_id,
                    architecture_id,
                    firmware_build,
                    target_firmware_build,
                    record_date,
                )
                parsed_rows.append((agg_key, target_noarch, download_source))

                if agg_key not in build_ids:
                    build_ids[agg_key] = build_id
        except LogSourceError as e:
            logger.error("Failed to read %s: %s", key, e)
            continue
        processed_keys.append(key)

    counts, target_noarchs, download_sources = aggregate_parsed(parsed_rows)

    if counts:
        rows = build_upsert_rows(counts, build_ids, target_noarchs, download_sources)
        try:
            store.upsert(rows)
        except Exception as e:
            logger.error("Failed to upsert download stats: %s", e)
            return

    for key in processed_keys:
        try:
            log_source.delete(key)
        except LogSourceError as e:
            logger.warning("Failed to delete %s: %s", key, e)

    logger.info(
        "Ingested %d download events from %d file(s). "
        "Skipped — unknown build path: %d. Manual downloads: %d.",
        sum(counts.values()),
        len(processed_keys),
        skipped_no_build,
        manual_downloads,
    )

    try:
        store.refresh_counts()
    except Exception as e:
        logger.error("Failed to refresh package_download_counts: %s", e)

    cache_invalidator()
