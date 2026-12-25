# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.browsing."""

from types import SimpleNamespace

import pytest

from spkrepo.domain import browsing


class TestBrowsing:
    @staticmethod
    def _known(code):
        return code in {"cedarview", "88f628x", "noarch"}

    @pytest.mark.parametrize(
        "query,cookie,expected",
        [
            ("cedarview", None, ("cedarview", False)),
            ("88f6281", "qoriq", ("88f628x", False)),
            ("", "cedarview", (None, True)),
            ("all", "cedarview", (None, True)),
            (None, "cedarview", ("cedarview", False)),
            (None, "88f6281", ("88f628x", False)),
            (None, "unknown", (None, False)),
            (None, "", (None, False)),
            (None, "all", (None, False)),
            (None, None, (None, False)),
        ],
    )
    def test_resolve_arch_filter(self, query, cookie, expected):
        assert browsing.resolve_arch_filter(query, cookie, self._known) == expected

    def test_resolve_arch_filter_rejects_unknown_query(self):
        with pytest.raises(ValueError):
            browsing.resolve_arch_filter("unknown", "cedarview", self._known)

    @staticmethod
    def _build(arch_codes, firmware="7.1"):
        return SimpleNamespace(
            architectures=[SimpleNamespace(code=code) for code in arch_codes],
            firmware_min=SimpleNamespace(version=firmware),
        )

    @staticmethod
    def _version(version_id, builds):
        return SimpleNamespace(id=version_id, builds=builds)

    def test_filter_package_versions_unfiltered(self):
        v1 = self._version(1, [self._build(["cedarview"])])
        v2 = self._version(2, [self._build(["qoriq"])])
        assert browsing.filter_package_versions([v1, v2], None) == (None, None, v2)
        assert browsing.filter_package_versions([], None) == (None, None, None)

    def test_filter_package_versions_filters_versions_and_builds(self):
        match = self._build(["cedarview"], "7.1")
        other = self._build(["qoriq"], "7.2")
        noarch = self._build(["noarch"], "6.2")
        v1 = self._version(1, [match, other])
        v2 = self._version(2, [other])
        v3 = self._version(3, [noarch])
        display, groups, header = browsing.filter_package_versions(
            [v1, v2, v3], "cedarview"
        )
        assert display == [v1, v3]
        assert header == v3
        assert set(groups) == {v1.id, v3.id}
        assert groups[v1.id]["7"] == [match]
        assert groups[v3.id]["6"] == [noarch]

    def test_filter_package_versions_no_match(self):
        v = self._version(1, [self._build(["qoriq"])])
        assert browsing.filter_package_versions([v], "cedarview") == ([], {}, None)
