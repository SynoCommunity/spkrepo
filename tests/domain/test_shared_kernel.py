# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.shared_kernel."""

import pytest

from spkrepo.domain import shared_kernel


class TestSharedKernel:
    def test_translate_arch(self):
        assert shared_kernel.translate_arch_from_syno("88f6281") == "88f628x"
        assert shared_kernel.translate_arch_from_syno("88f6282") == "88f628x"
        assert shared_kernel.translate_arch_from_syno("x86_64") == "x86_64"
        assert shared_kernel.translate_arch_to_syno("88f628x") == "88f6281"
        assert shared_kernel.translate_arch_to_syno("x86_64") == "x86_64"

    def test_parse_firmware_ok(self):
        assert shared_kernel.parse_firmware("6.2-23739") == ("6.2", 23739)

    @pytest.mark.parametrize("bad", ["", "6.2", "x-1", "6.2-12"])
    def test_parse_firmware_bad(self, bad):
        with pytest.raises(ValueError):
            shared_kernel.parse_firmware(bad)

    def test_parse_version_ok(self):
        assert shared_kernel.parse_version("1.2.3-10") == ("1.2.3", 10)

    @pytest.mark.parametrize("bad", ["1.2.3", "", None])
    def test_parse_version_bad(self, bad):
        with pytest.raises(ValueError):
            shared_kernel.parse_version(bad)

    @pytest.mark.parametrize(
        "value,expected",
        [
            ("1.2.3-10", "1.2.3"),
            ("bad", "bad"),
            ("", ""),
            ("not-a-version!!", "not-a"),
        ],
    )
    def test_parse_upstream_lenient(self, value, expected):
        assert shared_kernel.parse_upstream_lenient(value) == expected

    @pytest.mark.parametrize(
        "archs,expected",
        [
            (["x86_64", "noarch"], "git.v4.f42661[x86_64-noarch].spk"),
            (["noarch"], "git.v4.f42661[noarch].spk"),
        ],
    )
    def test_build_filename(self, archs, expected):
        assert shared_kernel.build_filename("git", 4, 42661, archs) == expected

    def test_build_filename_truncates_long_arch_list(self):
        archs = [f"arch{i:02d}xxxxxxxx" for i in range(40)]
        name = shared_kernel.build_filename("pkg", 1, 42661, archs)
        # Bounded, with headroom for the ".json" sidecar.
        assert len(name.encode("utf-8")) <= shared_kernel.MAX_BUILD_FILENAME
        assert len(name.encode("utf-8")) + len(".json") <= 255
        # Readable prefix kept, remainder collapsed to a token, one bracket group.
        assert name.startswith("pkg.v1.f42661[arch00")
        assert name.endswith("].spk")
        assert name.count("[") == 1 and name.count("]") == 1
        # The parser still recovers the target firmware.
        assert shared_kernel.parse_filename_target(name) == (42661, False)

    @pytest.mark.parametrize("code", ["noarch", "x86_64", "armv7l", "a-b"])
    def test_is_valid_arch_code_accepts_safe_codes(self, code):
        assert shared_kernel.is_valid_arch_code(code) is True

    @pytest.mark.parametrize("code", ["../escape", "a/b", "a\\b", "a b", "", None])
    def test_is_valid_arch_code_rejects_unsafe_codes(self, code):
        assert shared_kernel.is_valid_arch_code(code) is False

    @pytest.mark.parametrize("bad_code", ["../escape", "a/b", "a\\b", "a b"])
    def test_build_filename_rejects_unsafe_arch_code(self, bad_code):
        with pytest.raises(ValueError):
            shared_kernel.build_filename("pkg", 1, 42661, [bad_code])

    def test_build_filename_truncation_preserves_noarch(self):
        archs = ["x86_64", *[f"longarch{i:02d}xxxx" for i in range(40)], "noarch"]
        name = shared_kernel.build_filename("pkg", 1, 42661, archs)
        assert len(name.encode("utf-8")) <= shared_kernel.MAX_BUILD_FILENAME
        assert "noarch" in name
        assert shared_kernel.parse_filename_target(name) == (None, True)

    def test_build_filename_truncation_is_unique(self):
        base = [f"arch{i:02d}xxxxxxxx" for i in range(40)]
        a = shared_kernel.build_filename("pkg", 1, 42661, [*base, "aaa"])
        b = shared_kernel.build_filename("pkg", 1, 42661, [*base, "bbb"])
        assert a != b

    @pytest.mark.parametrize(
        "info,expected",
        [
            ({}, True),
            ({"startable": False}, False),
            ({"ctl_stop": False}, False),
            ({"startable": True}, True),
            ({"ctl_stop": True}, True),
            ({"startable": False, "ctl_stop": False}, False),
            ({"startable": None, "ctl_stop": None}, True),
        ],
    )
    def test_derive_startable(self, info, expected):
        assert shared_kernel.derive_startable(info) is expected

    def test_map_displaynames_bare_wins(self):
        info = {"displayname": "New", "displayname_enu": "Old", "displayname_fre": "F"}
        assert shared_kernel.map_displaynames(info) == {"enu": "New", "fre": "F"}
        assert shared_kernel.map_displaynames({}) == {}
        assert shared_kernel.map_displaynames({"displayname_fre": "F"}) == {"fre": "F"}
        assert shared_kernel.map_displaynames({"displayname": None}) == {}
        assert shared_kernel.map_displaynames({"displayname": ""}) == {}

    def test_map_descriptions(self):
        assert shared_kernel.map_descriptions({}) == {}
        info = {"description": "d", "description_fre": "f"}
        assert shared_kernel.map_descriptions(info) == {"enu": "d", "fre": "f"}
        assert shared_kernel.map_descriptions({"x_enu": "d"}, prefix="x_") == {
            "enu": "d"
        }

    def test_validate_firmware_range(self):
        shared_kernel.validate_firmware_range(100, 200)
        shared_kernel.validate_firmware_range(100, None)
        with pytest.raises(ValueError):
            shared_kernel.validate_firmware_range(200, 100)

    @pytest.mark.parametrize(
        "filename,expected",
        [
            ("pkg.v1.f42661[x86_64].spk", (42661, False)),
            ("pkg.v1.f6931[noarch].spk", (None, True)),
            ("pkg.v1.spk", (None, False)),
            ("p.v1.f1[a-b].spk", (1, False)),
            ("p.v1.f1[noarch-x].spk", (None, True)),
            ("", (None, False)),
            (None, (None, False)),
        ],
    )
    def test_parse_filename_target(self, filename, expected):
        assert shared_kernel.parse_filename_target(filename) == expected
