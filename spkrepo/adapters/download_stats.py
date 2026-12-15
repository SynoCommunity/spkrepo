# -*- coding: utf-8 -*-
"""SQLAlchemy adapter for download-stat lookups, upsert and matview refresh."""

import logging

from sqlalchemy import select, text

from ..domain.shared_kernel import translate_arch_from_syno
from ..models import Architecture, Build, DownloadStat

logger = logging.getLogger(__name__)

_CONFLICT_TARGET = {
    "package_id",
    "architecture_id",
    "firmware_build",
    "target_firmware_build",
    "date",
}


class SqlAlchemyDownloadStatStore:
    """Session-backed store used by the log-ingestion use case."""

    def __init__(self, session, engine):
        self._session = session
        self._engine = engine

    def find_build(self, url_path):
        build = (
            self._session.execute(select(Build).where(Build.path == url_path))
            .scalars()
            .first()
        )
        if build is None:
            return None
        return build.id, build.version.package_id

    def find_architecture_id(self, arch_code):
        code = translate_arch_from_syno(arch_code)
        arch = (
            self._session.execute(select(Architecture).where(Architecture.code == code))
            .scalars()
            .first()
        )
        return arch.id if arch else None

    def upsert(self, rows):
        dialect = self._engine.dialect.name
        # ``constraint=`` (by unique-constraint name) is PostgreSQL-only;
        # SQLite targets the same constraint via its columns. Postgres uses
        # NULLS NOT DISTINCT, so manual rows (NULL device dimensions)
        # conflict and update; SQLite treats NULLs as distinct, so those
        # rows can duplicate there.
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as upsert_insert

            stmt = upsert_insert(DownloadStat).values(rows)
            stmt = stmt.on_conflict_do_update(
                constraint="uq_download_stat",
                set_={
                    "count": DownloadStat.count + stmt.excluded.count,
                    "target_noarch": stmt.excluded.target_noarch,
                },
            )
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as upsert_insert

            stmt = upsert_insert(DownloadStat).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=sorted(_CONFLICT_TARGET),
                set_={
                    "count": DownloadStat.count + stmt.excluded.count,
                    "target_noarch": stmt.excluded.target_noarch,
                },
            )
        else:
            raise RuntimeError(f"Upsert not supported for dialect: {dialect}")
        self._session.execute(stmt)
        self._session.commit()

    def refresh_counts(self):
        if self._engine.dialect.name != "postgresql":
            return
        self._session.execute(
            text("REFRESH MATERIALIZED VIEW CONCURRENTLY package_download_counts")
        )
        self._session.commit()
        logger.info("Refreshed package_download_counts materialized view.")
