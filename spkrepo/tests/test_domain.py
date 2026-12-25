# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain — no app, DB, FS, or network."""

import json
from datetime import date
from types import SimpleNamespace

import pytest

from spkrepo.domain import (
    access,
    browsing,
    catalog,
    downloads,
    registration,
    shared_kernel,
    spk,
    upload,
)
from spkrepo.domain import versions as _versions
from spkrepo.domain.storage_policy import cdn_purge_url, should_attempt_upload
from spkrepo.exceptions import SPKParseError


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


class TestAccess:
    def test_fastly_wins(self):
        headers = {"Fastly-Client-IP": "1.2.3.4", "X-Forwarded-For": "9.9.9.9, 5.6.7.8"}
        assert access.resolve_client_ip(headers, "127.0.0.1") == "1.2.3.4"

    def test_xff_second_to_last(self):
        headers = {"X-Forwarded-For": "client, fastly, nginx-peer"}
        assert access.resolve_client_ip(headers, "127.0.0.1") == "fastly"

    def test_xff_single(self):
        assert access.resolve_client_ip({"X-Forwarded-For": "peer"}, "r") == "peer"

    def test_remote_fallback(self):
        assert access.resolve_client_ip({}, "127.0.0.1") == "127.0.0.1"
        assert access.resolve_client_ip({}, None) == ""

    def test_header_edge_cases(self):
        assert access.resolve_client_ip({"X-Forwarded-For": "  "}, "r") == "r"
        assert access.resolve_client_ip({"x-forwarded-for": "a, , b,"}, "r") == "a"
        assert access.resolve_client_ip({"X-Forwarded-For": ","}, "r") == "r"
        assert access.resolve_client_ip({"X-Forwarded-For": " , "}, "r") == "r"
        assert (
            access.resolve_client_ip({"FASTLY-CLIENT-IP": "9.9.9.9"}, "r") == "9.9.9.9"
        )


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


class TestRegistration:
    @pytest.mark.parametrize(
        "result,expected_hostname,expected",
        [
            ({"success": True}, None, True),
            ({"success": True, "hostname": "example.com"}, None, True),
            ({"success": True, "hostname": "example.com"}, "example.com", True),
            ({"success": True, "hostname": "evil.example.com"}, "example.com", False),
            ({"success": True}, "example.com", False),
            ({"success": False}, None, False),
            ({}, None, False),
        ],
    )
    def test_turnstile_response_ok(self, result, expected_hostname, expected):
        assert registration.turnstile_response_ok(result, expected_hostname) is expected

    def test_should_suppress_email_template(self):
        assert registration.should_suppress_email_template("welcome_existing") is True
        assert (
            registration.should_suppress_email_template(
                "security/email/welcome_existing_username"
            )
            is True
        )
        assert registration.should_suppress_email_template("welcome") is False
        assert (
            registration.should_suppress_email_template("welcome_existing_other")
            is False
        )
        assert registration.should_suppress_email_template(None) is False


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


class TestCatalog:
    def test_firmware_in_range(self):
        assert catalog.firmware_in_range(150, 100, 200)
        assert not catalog.firmware_in_range(99, 100, 200)
        assert not catalog.firmware_in_range(201, 100, 200)
        assert catalog.firmware_in_range(100, 100, None)
        # Catalog: None max = unbounded above (no os_max_ver); contrast
        # upload.detect_conflicts where None max = single-fw point.
        assert catalog.firmware_in_range(101, 100, None)

    def test_quick_flags(self):
        assert catalog.derive_quick_flags(None, False, False, True) == (
            True,
            True,
            True,
        )
        assert catalog.derive_quick_flags("lic", False, False, True) == (
            False,
            False,
            False,
        )
        assert catalog.derive_quick_flags(None, True, False, True) == (
            False,
            True,
            False,
        )
        assert catalog.derive_quick_flags(None, False, False, False) == (
            True,
            True,
            False,
        )
        # startable None counts as not-False
        assert catalog.derive_quick_flags(None, False, False, None)[2] is True
        # Empty-string license is not None -> flags False
        assert catalog.derive_quick_flags("", False, False, True) == (
            False,
            False,
            False,
        )
        # None wizards mean not quiet-installable
        assert catalog.derive_quick_flags(None, None, None, True) == (
            False,
            False,
            False,
        )
        # install_wizard False is independent of upgrade_wizard True
        assert catalog.derive_quick_flags(None, False, True, True) == (
            True,
            False,
            True,
        )

    def test_build_entry_data_beta_and_retina(self):
        entry = catalog.build_entry_data(
            package_name="git",
            version_string="2.1.2-4",
            displayname="Git",
            description="d",
            link="L",
            thumbnails=["T"],
            snapshots=[],
            license_text=None,
            install_wizard=False,
            upgrade_wizard=False,
            startable=True,
            dependencies=None,
            conflicts=None,
            download_count=5,
            recent_download_count=1,
            report_url="http://r",
            retina_url="R",
        )
        assert entry["beta"] is True
        assert entry["thumbnail_retina"] == ["R", "R"]
        assert entry["startable"] == "yes"
        assert entry["qinst"] is True

    def test_build_entry_data_optional_and_falsy_fields(self):
        # Minimal: falsy optional fields are omitted.
        entry = catalog.build_entry_data(
            package_name="p",
            version_string="1-1",
            displayname="D",
            description="d",
            link="L",
            thumbnails=[],
            snapshots=[],
            license_text="lic",
            install_wizard=None,
            upgrade_wizard=None,
            startable=None,
            dependencies=None,
            conflicts=None,
            download_count=0,
            recent_download_count=0,
            report_url="",
            md5="",
            size=0,
            retina_url="",
        )
        for key in ("beta", "thumbnail_retina", "startable", "md5", "size"):
            assert key not in entry
        assert entry["qinst"] is False

        # Present optionals: extracted and startable false renders "no".
        entry = catalog.build_entry_data(
            package_name="p",
            version_string="1-1",
            displayname="D",
            description="d",
            link="L",
            thumbnails=[],
            snapshots=["S"],
            license_text=None,
            install_wizard=False,
            upgrade_wizard=False,
            startable=False,
            dependencies="dep",
            conflicts="con",
            download_count=0,
            recent_download_count=0,
            distributor="di",
            distributor_url="du",
            maintainer="m",
            maintainer_url="mu",
            changelog="c",
            md5="m",
            size=123,
        )
        assert entry["snapshot"] == ["S"]
        assert entry["deppkgs"] == "dep"
        assert entry["conflictpkgs"] == "con"
        assert entry["startable"] == "no"
        assert entry["distributor"] == "di"
        assert entry["distributor_url"] == "du"
        assert entry["maintainer"] == "m"
        assert entry["maintainer_url"] == "mu"
        assert entry["changelog"] == "c"
        assert entry["md5"] == "m"
        assert entry["size"] == 123

    def test_group_builds_per_dsm(self):
        def _b(v):
            return type("B", (), {"firmware_min": type("F", (), {"version": v})()})()

        assert catalog.group_builds_per_dsm([]) == {}
        groups = catalog.group_builds_per_dsm(
            [_b("7.1"), _b("6.2"), _b("7.10"), _b("7.2")]
        )
        assert list(groups.keys()) == ["7", "6"]
        assert [b.firmware_min.version for b in groups["7"]] == [
            "7.10",
            "7.2",
            "7.1",
        ]
        assert list(catalog.group_builds_per_dsm([_b("SRM"), _b("DSM")]).keys()) == [
            "SRM",
            "DSM",
        ]

    def test_parse_catalog_query(self):
        def parse(values, major_for=lambda build: 6):
            return catalog.parse_catalog_query(
                values,
                lambda language: language == "enu",
                lambda arch: arch in {"88f628x", "cedarview"},
                major_for,
            )

        assert parse(
            {
                "build": "1594",
                "arch": "88f6281",
                "language": "enu",
                "major": "5",
            }
        ) == ("88f628x", 1594, 5, "enu", False)
        assert parse({"build": "23739", "arch": "cedarview", "language": "enu"}) == (
            "cedarview",
            23739,
            6,
            "enu",
            False,
        )
        assert (
            parse(
                {
                    "build": "1594",
                    "arch": "88f6281",
                    "language": "enu",
                    "package_update_channel": "beta",
                }
            )[4]
            is True
        )
        # DSM 7 ignores the beta channel.
        assert (
            parse(
                {
                    "build": "40000",
                    "arch": "88f6281",
                    "language": "enu",
                    "package_update_channel": "beta",
                }
            )[4]
            is False
        )
        for bad in (
            {"build": "1594", "arch": "88f6281"},  # missing language
            {"build": "1594", "arch": "88f6281", "language": "zzz"},
            {"build": "1594", "arch": "unknown", "language": "enu"},
            {"build": "bad", "arch": "88f6281", "language": "enu"},
            {"build": "1594", "arch": "88f6281", "language": "enu", "major": "abc"},
        ):
            with pytest.raises(ValueError):
                parse(bad)
        with pytest.raises(ValueError):
            parse(
                {"build": "1594", "arch": "88f6281", "language": "enu"},
                major_for=lambda build: None,
            )

    def test_catalog_envelope(self):
        packages = [{"package": "p"}]
        assert catalog.catalog_envelope(packages, 1594, ["K"]) == packages
        assert catalog.catalog_envelope(packages, 5004, ["K"]) == {
            "packages": packages,
            "keyrings": ["K"],
        }
        assert catalog.catalog_envelope(packages, 23739, ["K"]) == {
            "packages": packages,
            "keyrings": ["K"],
        }
        assert catalog.catalog_envelope(packages, 40000, ["K"]) == {
            "packages": packages
        }
        assert catalog.catalog_envelope(packages, 42661) == {"packages": packages}


class TestSpk:
    def test_parse_info_lines_ok(self):
        info, icons = spk.parse_info_lines(
            [
                b'package="git"',
                b'version="1.0-1"',
                b'arch="x86_64"',
                b'displayname="G"',
                b'description="d"',
                b'startable="yes"',
            ]
        )
        assert info["package"] == "git"
        assert info["startable"] is True
        assert icons == {}

    def test_parse_info_bad_line(self):
        with pytest.raises(SPKParseError):
            spk.parse_info_lines([b"not-valid"])

    def test_parse_info_bad_boolean(self):
        with pytest.raises(SPKParseError):
            spk.parse_info_lines([b'startable="maybe"'])

    def test_parse_info_bad_package(self):
        with pytest.raises(SPKParseError):
            spk.parse_info_lines([b'package="bad name!"'])

    def test_validate_required(self):
        with pytest.raises(SPKParseError):
            spk.validate_required({"package": "x"})
        spk.validate_required(
            {
                "package": "x",
                "version": "1-1",
                "arch": "a",
                "displayname": "d",
                "description": "e",
            }
        )

    def test_verify_checksum(self):
        import hashlib

        payload = b"hello"
        spk.verify_checksum(hashlib.md5(payload).hexdigest(), payload)
        with pytest.raises(SPKParseError):
            spk.verify_checksum("0" * 32, payload)

    def test_parse_info_lines_blank_and_encoding(self):
        info, _ = spk.parse_info_lines([b"", b"  ", b'foo="bar"'])
        assert info == {"foo": "bar"}
        with pytest.raises(SPKParseError):
            spk.parse_info_lines([b"\xff\xfe"])

    def test_parse_info_lines_icons_and_bool_keys(self):
        import base64

        payload = base64.b64encode(b"img").decode()
        info, icons = spk.parse_info_lines(
            [
                f'package_icon="{payload}"'.encode(),
                f'package_icon_120="{payload}"'.encode(),
                f'package_icon_256="{payload}"'.encode(),
                b'ctl_stop="no"',
                b'support_conf_folder="yes"',
            ]
        )
        assert set(icons) == {"72", "120", "256"}
        assert info["ctl_stop"] is False
        assert info["support_conf_folder"] is True
        with pytest.raises(SPKParseError):
            spk.parse_info_lines([b'package_icon="!!!not-b64!!!"'])
        # Unknown package_icon_* suffix falls through to a plain INFO key.
        info, icons = spk.parse_info_lines([b'package_icon_999="x"'])
        assert icons == {} and info["package_icon_999"] == "x"

    def test_parse_conf_files(self):
        deps = spk.parse_conf_file(b"[a]\nk=v\n", "conf/PKG_DEPS")
        assert deps == {"a": {"k": "v"}}
        assert spk.parse_conf_file(b"", "conf/PKG_DEPS") == {}
        with pytest.raises(SPKParseError):
            spk.parse_conf_file(b"no-section-header\n", "conf/PKG_DEPS")
        with pytest.raises(SPKParseError):
            spk.parse_conf_file(b"\xff", "conf/PKG_DEPS")
        assert spk.parse_json_conf(b'{"a": 1}', "conf/privilege") == '{"a": 1}'
        with pytest.raises(SPKParseError):
            spk.parse_json_conf(b"not-json", "conf/privilege")
        with pytest.raises(SPKParseError):
            spk.parse_json_conf(b"\xff", "conf/privilege")

    def test_parse_loose_info_text(self):
        assert spk.parse_loose_info_text("") == {}
        assert spk.parse_loose_info_text(None) == {}
        assert spk.parse_loose_info_text('a="1"\nbad-line\nc = 3\n = x') == {
            "a": "1",
            "c": "3",
        }

    def test_has_wizard_variants(self):
        assert spk.has_wizard(["WIZARD_UIFILES/install_uifile"], "install") is True
        assert spk.has_wizard(["WIZARD_UIFILES/install_uifile_enu"], "install") is True
        assert spk.has_wizard(["WIZARD_UIFILES/install_uifile.sh"], "install") is True
        assert (
            spk.has_wizard(["WIZARD_UIFILES/install_uifile_enu.sh"], "install") is True
        )
        assert spk.has_wizard(["WIZARD_UIFILES/upgrade_uifile"], "install") is False
        assert spk.has_wizard(["WIZARD_UIFILES/uninstall_uifile"], "uninstall") is True
        assert (
            spk.has_wizard(["WIZARD_UIFILES/uninstall_uifile_enu"], "uninstall") is True
        )
        assert (
            spk.has_wizard(["WIZARD_UIFILES/uninstall_uifile.sh"], "uninstall") is True
        )
        assert spk.has_wizard([], "install") is False

    def test_derive_startable_raw(self):
        assert spk.derive_startable_raw({}) is True
        assert spk.derive_startable_raw({"startable": "no"}) is False
        assert spk.derive_startable_raw({"ctl_stop": "no"}) is False
        assert spk.derive_startable_raw({"startable": "yes"}) is True


class TestDownloads:
    def test_classify(self):
        assert downloads.classify_source("x", 1) == "catalog"
        assert downloads.classify_source(None, 1) == "manual"
        assert downloads.classify_source("x", None) == "manual"

    def test_parse_today_injected(self):
        fixed = date(2020, 1, 2)
        _, _, _, rd, _, _ = downloads.parse_download({"url": "/p/1.spk"}, today=fixed)
        assert rd == fixed

    def test_aggregate_and_rows(self):
        parsed = [(("p", None, None, None, date(2020, 1, 1)), False, "manual")] * 2
        counts, noarchs, sources = downloads.aggregate_parsed(parsed)
        key = ("p", None, None, None, date(2020, 1, 1))
        assert counts[key] == 2
        rows = downloads.build_upsert_rows(counts, {key: 7}, noarchs, sources)
        assert rows[0]["count"] == 2
        assert rows[0]["build_id"] == 7

    @pytest.mark.parametrize(
        "value,expected",
        [("", True), ("bytes=0-100", True), ("bytes=5-", False), (None, True)],
    )
    def test_is_full_range(self, value, expected):
        assert downloads.is_full_range(value) is expected

    @pytest.mark.parametrize(
        "record,expected",
        [
            ({"url": "/p/1.spk", "response_status": 200}, True),
            ({"url": "/p/1.spk?a=1", "response_status": 200}, True),
            ({"url": "/p/1.spk", "response_status": 206}, True),
            ({"url": "/p/1.spk", "response_status": 206, "range": "bytes=0-99"}, True),
            ({"url": "/p/1.spk", "response_status": 206, "range": "bytes=5-"}, False),
            ({"url": "/p/1.spk", "response_status": 404}, False),
            ({"url": "/a.txt", "response_status": 200}, False),
            ({"url": "/a.spk"}, False),
            ({"url": "/a.spk", "response_status": "200"}, False),
        ],
    )
    def test_is_countable_download(self, record, expected):
        assert downloads.is_countable_download(record) is expected

    def test_parse_download_url_decoding(self):
        url_path, arch, fw, rd, tfw, noarch = downloads.parse_download(
            {
                "url": "/sab/81/sab.v81.f42661%5Bx86_64%5D.spk?x=1",
                "arch": "x86_64",
                "build": "1594",
                "timestamp": "2026-06-14T10:53:08",
            }
        )
        assert url_path == "sab/81/sab.v81.f42661[x86_64].spk"
        assert arch == "x86_64" and fw == 1594
        assert rd == date(2026, 6, 14)
        assert tfw == 42661 and noarch is False

    def test_parse_download_fallbacks(self):
        fixed = date(2020, 1, 1)
        # No-slash URL, integer build, missing timestamp -> injected date.
        path, arch, fw, rd, tfw, noarch = downloads.parse_download(
            {"url": "pkg.spk", "build": 1594}, today=fixed
        )
        assert path == "pkg.spk" and arch is None and fw == 1594
        assert rd == fixed and tfw is None and noarch is False
        # Empty/bad fields and falsy zeros fall back to None.
        _, arch, fw, _, tfw, noarch = downloads.parse_download(
            {"url": "/p/1.spk?x=1", "arch": "", "build": "bad", "timestamp": "bad"},
            today=date(2021, 5, 6),
        )
        assert arch is None and fw is None and tfw is None and noarch is False
        _, arch, fw, _, _, _ = downloads.parse_download(
            {"url": "/p/1.spk", "arch": 0, "build": 0}, today=fixed
        )
        assert arch is None and fw is None
        # Missing timestamp without an injected date falls back to today.
        _, _, _, rd, _, _ = downloads.parse_download({"url": "/p/1.spk"})
        assert rd == date.today()

    def test_aggregate_empty_last_write_and_defaults(self):
        counts, noarchs, sources = downloads.aggregate_parsed([])
        assert (counts, noarchs, sources) == ({}, {}, {})
        assert downloads.build_upsert_rows({}, {}, {}, {}) == []
        k1 = ("p", 1, 1, 1, date(2020, 1, 1))
        k2 = ("p", 2, 2, 2, date(2020, 1, 2))
        counts, noarchs, sources = downloads.aggregate_parsed(
            [(k1, False, "catalog"), (k1, True, "manual"), (k2, False, "catalog")]
        )
        assert counts[k1] == 2 and noarchs[k1] is True and sources[k1] == "manual"
        rows = downloads.build_upsert_rows(counts, {}, noarchs, sources)
        by_date = {r["date"]: r for r in rows}
        assert by_date[date(2020, 1, 1)]["target_noarch"] is True
        assert by_date[date(2020, 1, 2)]["target_noarch"] is False
        default_key = ("p", None, None, None, date(2021, 1, 1))
        rows = downloads.build_upsert_rows({default_key: 1}, {}, {}, {})
        assert rows[0]["build_id"] is None
        assert rows[0]["target_noarch"] is False
        assert rows[0]["download_source"] == "catalog"

    def test_iter_log_records_skips_bad_lines(self):
        valid = {"url": "/p/1.spk", "response_status": 200}
        lines = [
            json.dumps(valid).encode(),
            b"  ",
            b"not-json",
            b"\xff",
            b"123",
            "   " + json.dumps({"a": 1}) + "  ",
        ]
        assert list(downloads.iter_log_records(lines)) == [valid, {"a": 1}]

    def test_normalize_download_clears_manual_dimensions(self):
        today = date(2020, 1, 1)
        assert downloads.normalize_download(
            {"url": "/p/1.spk", "arch": "88f6281", "build": "1594"}, today=today
        ) == ("p/1.spk", "88f6281", 1594, today, None, False, "catalog")
        # Partial device context (arch without build) is still manual: clear both.
        assert downloads.normalize_download(
            {"url": "/p/1.spk?x=1", "arch": "88f6281"}, today=today
        ) == ("p/1.spk", None, None, today, None, False, "manual")

    def test_iter_downloads_filters_and_normalises(self):
        today = date(2020, 1, 1)
        lines = [
            json.dumps(
                {
                    "url": "/p/1.spk",
                    "response_status": 200,
                    "arch": "88f6281",
                    "build": "1594",
                }
            ),
            json.dumps({"url": "/p/1.spk", "response_status": 404}),
            b"garbage",
        ]
        assert list(downloads.iter_downloads(lines, today=today)) == [
            ("p/1.spk", "88f6281", 1594, today, None, False, "catalog")
        ]
        assert list(downloads.iter_downloads([], today=today)) == []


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


class TestVersions:
    def test_extract_version_metadata_truth_table(self):
        """Fake-based pins for extract_version_metadata (domain-owned)."""

        def _spk(info, wizards=frozenset(), license=None):
            return SimpleNamespace(info=info, wizards=set(wizards), license=license)

        m = _versions.extract_version_metadata(
            _spk(
                {
                    "version": "1.2.3-10",
                    "displayname": "G",
                    "install_dep_services": "a b",
                }
            )
        )
        assert m["displaynames"] == {"enu": "G"}
        assert m["upstream_version"] == "1.2.3"
        assert m["install_dep_services"] == {"a", "b"}
        assert "startable" not in m
        assert "install_wizard" not in m
        assert (
            _versions.extract_version_metadata(_spk({"version": "bad"}))[
                "upstream_version"
            ]
            is None
        )

    def test_extract_build_flags_truth_table(self):
        """Per-build flags are extracted separately from version metadata."""

        def _spk(info, wizards=frozenset()):
            return SimpleNamespace(info=info, wizards=set(wizards), license=None)

        assert _versions.extract_build_flags(_spk({"version": "1-1"})) == {
            "install_wizard": False,
            "upgrade_wizard": False,
            "startable": True,
        }
        assert _versions.extract_build_flags(
            _spk({"version": "1-1", "startable": False}, wizards={"install", "upgrade"})
        ) == {
            "install_wizard": True,
            "upgrade_wizard": True,
            "startable": False,
        }
        assert (
            _versions.extract_build_flags(_spk({"version": "1-1", "ctl_stop": False}))[
                "startable"
            ]
            is False
        )

    def test_extract_sidecar_metadata_matches_spk_extraction(self):
        """Sidecar-derived metadata must use the same field list as the SPK
        extractor (this parity is what the resync sibling check relies on)."""
        sidecar = {
            "info": {
                "version": "1.2.3-10",
                "displayname": "G",
                "install_dep_services": "a b",
                "report_url": "http://r",
            },
            "derived": {
                "install_wizard": True,
                "upgrade_wizard": False,
                "startable": True,
                "license": "MIT",
            },
        }
        meta = _versions.extract_sidecar_metadata(sidecar)
        assert meta["upstream_version"] == "1.2.3"
        assert meta["displaynames"] == {"enu": "G"}
        assert meta["install_dep_services"] == {"a", "b"}
        assert meta["report_url"] == "http://r"
        assert meta["license"] == "MIT"
        assert "install_wizard" not in meta
        assert "startable" not in meta

        # Parity: the SPK extractor over the equivalent parsed object matches
        # (per-build flags are intentionally excluded from version metadata).
        spk_like = SimpleNamespace(
            info=sidecar["info"], wizards={"install"}, license="MIT"
        )
        assert _versions.extract_version_metadata(
            spk_like
        ) == _versions.extract_sidecar_metadata(sidecar)

    def test_assert_version_metadata_matches_db_fakes(self):
        """Fake-based pins for the consistency check (no DB)."""

        def _svc(code):
            return SimpleNamespace(code=code)

        def _ver(**kw):
            base = dict(
                upstream_version="1.2.3",
                report_url=None,
                distributor=None,
                distributor_url=None,
                maintainer=None,
                maintainer_url=None,
                license=None,
                service_dependencies=[],
                displaynames={},
            )
            base.update(kw)
            return SimpleNamespace(**base)

        def _spk(info, wizards=frozenset(), license=None):
            return SimpleNamespace(info=info, wizards=set(wizards), license=license)

        ok_info = {"version": "1.2.3-4", "displayname": "G"}
        ok_spk = _spk(ok_info)
        _versions.assert_version_metadata_matches_db(
            _ver(displaynames={"enu": SimpleNamespace(displayname="G")}),
            ok_spk,
        )
        with pytest.raises(ValueError, match="displaynames"):
            _versions.assert_version_metadata_matches_db(
                _ver(displaynames={"enu": SimpleNamespace(displayname="X")}),
                ok_spk,
            )
        with pytest.raises(ValueError, match="upstream_version"):
            _versions.assert_version_metadata_matches_db(
                _ver(
                    upstream_version="9.9.9",
                    displaynames={"enu": SimpleNamespace(displayname="G")},
                ),
                ok_spk,
            )
        with pytest.raises(ValueError, match="service_dependencies"):
            _versions.assert_version_metadata_matches_db(
                _ver(
                    displaynames={"enu": SimpleNamespace(displayname="G")},
                    service_dependencies=[_svc("apache-web")],
                ),
                ok_spk,
            )
        # each remaining simple field mismatch is reported by name
        for field, spk_val in [
            ("report_url", "http://r"),
            ("distributor", "d"),
            ("distributor_url", "http://d"),
            ("maintainer", "m"),
            ("maintainer_url", "http://m"),
        ]:
            with pytest.raises(ValueError, match=field):
                _versions.assert_version_metadata_matches_db(
                    _ver(displaynames={"enu": SimpleNamespace(displayname="G")}),
                    _spk(dict(ok_info, **{field: spk_val})),
                )
        with pytest.raises(ValueError, match="license"):
            _versions.assert_version_metadata_matches_db(
                _ver(displaynames={"enu": SimpleNamespace(displayname="G")}),
                _spk(ok_info, license="lic"),
            )
        # Per-build flags are intentionally not part of version-level validation.
        _versions.assert_version_metadata_matches_db(
            _ver(displaynames={"enu": SimpleNamespace(displayname="G")}),
            _spk(ok_info, wizards={"install", "upgrade"}),
        )
        _versions.assert_version_metadata_matches_db(
            _ver(displaynames={"enu": SimpleNamespace(displayname="G")}),
            _spk(dict(ok_info, ctl_stop=False)),
        )
