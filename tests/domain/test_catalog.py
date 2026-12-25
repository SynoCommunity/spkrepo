# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.catalog."""

import pytest

from spkrepo.domain import catalog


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
