# -*- coding: utf-8 -*-
"""SQLAlchemy build-task store for resync/upload/rehome use cases."""

from ..models import Build
from .persistence import apply_info_from_spk, apply_sidecar_to_db


class SqlAlchemyBuildTaskStore:
    """Session-backed implementation of the task use-case persistence port."""

    def __init__(self, session):
        self._session = session

    def get_build(self, build_id):
        return self._session.get(Build, build_id)

    def siblings(self, build):
        return build.version.builds

    def apply_sidecar(self, build, sidecar):
        apply_sidecar_to_db(self._session, build, sidecar)

    def apply_spk_metadata(self, build, spk, md5):
        apply_info_from_spk(self._session, build, spk, md5)

    def commit(self):
        self._session.commit()

    def rollback(self):
        self._session.rollback()
