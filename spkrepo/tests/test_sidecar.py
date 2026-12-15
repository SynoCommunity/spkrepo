# -*- coding: utf-8 -*-
from spkrepo.adapters.persistence import apply_sidecar_to_db
from spkrepo.ext import db
from spkrepo.models import Build
from spkrepo.tests.common import BaseTestCase, BuildFactory


class ApplySidecarToDBTestCase(BaseTestCase):
    def _make_sidecar(self, **overrides):
        sidecar = {
            "info": {
                "version": "1.2.3-4",
                "changelog": "Initial release",
                "checksum": "abc123",
                "report_url": "https://example.com/beta",
                "distributor": "Test Distributor",
                "distributor_url": "https://dist.example.com",
                "maintainer": "Maintainer",
                "maintainer_url": "https://maint.example.com",
            },
            "derived": {
                "install_wizard": True,
                "upgrade_wizard": False,
                "startable": True,
                "license": "MIT",
            },
            "calculated": {
                "md5": "d41d8cd98f00b204e9800998ecf8427e",
                "size": 1024,
            },
        }
        sidecar["info"].update(overrides.pop("info", {}))
        sidecar["derived"].update(overrides.pop("derived", {}))
        sidecar["calculated"].update(overrides.pop("calculated", {}))
        return sidecar

    def test_applies_full_sidecar(self):
        build = BuildFactory()
        db.session.commit()
        apply_sidecar_to_db(db.session, build, self._make_sidecar())
        db.session.expire_all()
        refreshed = db.session.get(Build, build.id)
        assert refreshed.version.upstream_version == "1.2.3"
        assert refreshed.version.report_url == "https://example.com/beta"
        assert refreshed.version.distributor == "Test Distributor"
        assert refreshed.version.distributor_url == "https://dist.example.com"
        assert refreshed.version.maintainer == "Maintainer"
        assert refreshed.version.maintainer_url == "https://maint.example.com"
        assert refreshed.version.license == "MIT"
        assert refreshed.install_wizard is True
        assert refreshed.upgrade_wizard is False
        assert refreshed.startable is True
        assert refreshed.changelog == "Initial release"
        assert refreshed.checksum == "abc123"
        assert refreshed.md5 == "d41d8cd98f00b204e9800998ecf8427e"
        assert refreshed.size == 1024
        assert refreshed.signed is True
        assert refreshed.storage == "remote"

    def test_flush_within_session(self):
        build = BuildFactory(changelog=None)
        db.session.commit()
        assert build.changelog is None
        apply_sidecar_to_db(db.session, build, self._make_sidecar())
        assert build.changelog == "Initial release"
        assert build.signed is True
