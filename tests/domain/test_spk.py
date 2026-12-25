# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.spk."""

import pytest

from spkrepo.domain import spk
from spkrepo.exceptions import SPKParseError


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
