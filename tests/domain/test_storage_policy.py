# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.storage_policy."""

import pytest

from spkrepo.domain.storage_policy import cdn_purge_url, should_attempt_upload


class TestStoragePolicy:
    @pytest.mark.parametrize(
        "path,exists,signed,expected",
        [
            (None, True, True, (False, "no-path")),
            ("p", False, True, (False, "missing-file")),
            ("p", True, False, (False, "unsigned")),
            ("p", True, True, (True, "ok")),
        ],
    )
    def test_should_attempt(self, path, exists, signed, expected):
        assert should_attempt_upload(path, exists, signed) == expected

    def test_cdn_url(self):
        assert cdn_purge_url("cdn.example", "/nas/x") == "https://cdn.example/nas/x"
        assert cdn_purge_url("cdn.example", "nas/x") == "https://cdn.example/nas/x"
