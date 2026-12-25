# -*- coding: utf-8 -*-
"""Unit tests for upload-store constraint mapping (no DB required)."""

from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from spkrepo.adapters.upload_store import SqlAlchemyUploadStore
from spkrepo.application.upload import UploadConflictError


class _FailingSession:
    def __init__(self, error):
        self.error = error
        self.added = []
        self.rolled_back = False

    def add(self, build):
        self.added.append(build)

    def commit(self):
        raise self.error

    def rollback(self):
        self.rolled_back = True


@pytest.mark.parametrize(
    "constraint,message",
    [
        (
            "version_package_id_version_key",
            "Version 1.0.0-1 already exists for pkg",
        ),
        ("package_name_key", "Package pkg was created by another request"),
        ("other_constraint", "Database constraint violation"),
    ],
)
def test_commit_maps_integrity_errors_to_conflict_messages(constraint, message):
    error = IntegrityError("INSERT", {}, Exception(constraint))
    session = _FailingSession(error)
    build = SimpleNamespace(
        version=SimpleNamespace(
            version_string="1.0.0-1",
            package=SimpleNamespace(name="pkg"),
        )
    )
    store = SqlAlchemyUploadStore(session)

    with pytest.raises(UploadConflictError, match=message):
        store.commit(build)

    assert session.added == [build]
    assert session.rolled_back is True
