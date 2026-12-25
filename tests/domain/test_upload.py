# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.upload."""

import pytest

from spkrepo.domain import upload


class TestUpload:
    def test_detect_conflicts_overlap(self):
        existing = [{"archs": {"x86_64"}, "min": 100, "max": 200}]
        assert upload.detect_conflicts(existing, {"x86_64"}, 150, 150) == {"x86_64"}

    def test_detect_conflicts_disjoint_fw(self):
        existing = [{"archs": {"x86_64"}, "min": 100, "max": 200}]
        assert upload.detect_conflicts(existing, {"x86_64"}, 201, 300) == set()

    def test_detect_conflicts_disjoint_arch(self):
        existing = [{"archs": {"x86_64"}, "min": 100, "max": 200}]
        assert upload.detect_conflicts(existing, {"arm"}, 150, 150) == set()

    def test_detect_conflicts_open_max(self):
        existing = [{"archs": {"x86_64"}, "min": 100, "max": None}]
        assert upload.detect_conflicts(existing, {"x86_64"}, 100, None) == {"x86_64"}
        assert upload.detect_conflicts(existing, {"x86_64"}, 101, None) == set()

    def test_authorize(self):
        upload.authorize_upload({"package_admin"}, True, False)
        upload.authorize_upload(set(), False, True)
        with pytest.raises(PermissionError):
            upload.authorize_upload(set(), True, False)
        with pytest.raises(PermissionError):
            upload.authorize_upload({"developer"}, False, False)

    def test_detect_conflicts_edge(self):
        assert upload.detect_conflicts([], {"x"}, 1, 1) == set()
        existing = [
            {"archs": {"a", "b"}, "min": 100, "max": 200},
            {"archs": {"b"}, "min": 300},  # missing max -> point
        ]
        assert upload.detect_conflicts(existing, {"a", "b"}, 150, None) == {"a", "b"}
        assert upload.detect_conflicts(existing, {"b"}, 300, 300) == {"b"}
        assert upload.detect_conflicts(existing, {"a"}, 250, 260) == set()
