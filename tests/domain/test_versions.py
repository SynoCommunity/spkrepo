# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.domain.versions."""

from types import SimpleNamespace

import pytest

from spkrepo.domain import versions as _versions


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
