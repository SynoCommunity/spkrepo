# -*- coding: utf-8 -*-
import base64
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from flask import current_app, url_for

from spkrepo import create_app
from spkrepo.exceptions import SPKSignError
from spkrepo.ext import db
from spkrepo.models import Architecture, Build, Firmware, Role
from spkrepo.tests.common import (
    BaseTestCase,
    BuildFactory,
    IconFactory,
    PackageFactory,
    UserFactory,
    create_info,
    create_spk,
)
from spkrepo.views import api


def get_only_build():
    """Return the single Build row expected to exist after a test upload."""
    return db.session.execute(db.select(Build)).unique().scalars().one()


def authorization_header(user):
    auth_str = user.api_key + ":"
    encoded_auth = base64.b64encode(auth_str.encode("utf-8")).decode("ascii")
    return {"Authorization": "Basic " + encoded_auth}


class PackagesTestCase(BaseTestCase):
    def assertBuildInserted(self, inserted_build, build, publisher):
        # build
        self.assertEqual(inserted_build.architectures, build.architectures)
        self.assertIs(inserted_build.firmware_min, build.firmware_min)
        self.assertIs(inserted_build.firmware_max, build.firmware_max)
        self.assertIs(inserted_build.publisher, publisher)
        self.assertIsNotNone(inserted_build.size)
        self.assertGreater(inserted_build.size, 0)
        self.assertAlmostEqual(
            inserted_build.insert_date,
            datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None),
            delta=timedelta(seconds=10),
        )
        self.assertFalse(inserted_build.active)

        # version
        self.assertEqual(inserted_build.version.version, build.version.version)
        self.assertEqual(
            inserted_build.version.upstream_version, build.version.upstream_version
        )
        self.assertEqual(inserted_build.changelog, build.changelog)
        self.assertEqual(inserted_build.version.report_url, build.version.report_url)
        self.assertEqual(inserted_build.version.distributor, build.version.distributor)
        self.assertEqual(
            inserted_build.version.distributor_url, build.version.distributor_url
        )
        self.assertEqual(inserted_build.version.maintainer, build.version.maintainer)
        self.assertEqual(
            inserted_build.version.maintainer_url, build.version.maintainer_url
        )
        self.assertEqual(
            inserted_build.version.service_dependencies,
            build.version.service_dependencies,
        )
        self.assertDictEqual(
            {
                language: displayname.displayname
                for language, displayname in inserted_build.version.displaynames.items()
            },
            {
                language: displayname.displayname
                for language, displayname in build.version.displaynames.items()
            },
        )
        self.assertDictEqual(
            {
                language: description.description
                for language, description in inserted_build.descriptions.items()
            },
            {
                language: description.description
                for language, description in build.descriptions.items()
            },
        )
        self.assertEqual(
            set(inserted_build.version.icons.keys()), set(build.version.icons.keys())
        )
        self.assertEqual(inserted_build.install_wizard, build.install_wizard)
        self.assertEqual(inserted_build.upgrade_wizard, build.upgrade_wizard)
        # The SPK path defaults startable=True when INFO omits the key, so a
        # factory build with startable=None is inserted as startable=True.
        expected_startable = True if build.startable is None else build.startable
        self.assertEqual(inserted_build.startable, expected_startable)
        self.assertEqual(inserted_build.version.license, build.version.license)

        # manifest
        self.assertIsNotNone(inserted_build.buildmanifest)
        self.assertEqual(
            inserted_build.buildmanifest.dependencies,
            build.buildmanifest.dependencies,
        )
        self.assertEqual(
            inserted_build.buildmanifest.conflicts,
            build.buildmanifest.conflicts,
        )
        self.assertEqual(
            inserted_build.buildmanifest.conf_dependencies,
            build.buildmanifest.conf_dependencies,
        )
        self.assertEqual(
            inserted_build.buildmanifest.conf_conflicts,
            build.buildmanifest.conf_conflicts,
        )
        self.assertEqual(
            inserted_build.buildmanifest.conf_privilege,
            build.buildmanifest.conf_privilege,
        )
        self.assertEqual(
            inserted_build.buildmanifest.conf_resource,
            build.buildmanifest.conf_resource,
        )

        # package
        self.assertEqual(
            inserted_build.version.package.name, build.version.package.name
        )

        # filesystem
        for icon in inserted_build.version.icons.values():
            self.assertTrue(
                os.path.exists(os.path.join(current_app.config["DATA_PATH"], icon.path))
            )
        self.assertTrue(
            os.path.exists(
                os.path.join(current_app.config["DATA_PATH"], inserted_build.path)
            )
        )

    def test_post_anonymous_user(self):
        self.assert401(self.client.post(url_for("api.packages")))

    def test_post_api_blueprint_is_csrf_exempt(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        response = self.client.post(url_for("api.packages"))
        self.assert401(response)

    def test_post_rate_limited(self):
        for _ in range(60):
            response = self.client.post(url_for("api.packages"))
            self.assert401(response)
        response = self.client.post(url_for("api.packages"))
        self.assertEqual(response.status_code, 429)

    def test_post_simple_user(self):
        # A user with a valid api_key but no developer role must be rejected.
        user = UserFactory(roles=[])
        db.session.commit()

        self.assert401(
            self.client.post(
                url_for("api.packages"), headers=authorization_header(user)
            )
        )

    def test_post_no_data(self):
        user = UserFactory(roles=[Role.find("developer")])
        db.session.commit()

        response = self.client.post(
            url_for("api.packages"), headers=authorization_header(user)
        )
        self.assert400(response)
        self.assertIn("No data to process", response.data.decode())

    def test_post_minimum(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_conflict(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        architectures = [Architecture.find("88f628x"), Architecture.find("cedarview")]
        build = BuildFactory.build(architectures=architectures)
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
            spk.seek(0)
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert409(response)
        self.assertIn(
            "Conflicting architectures: 88f628x, cedarview",
            response.data.decode(),
        )

    def test_post_allows_different_arch_same_version(self):
        """Single no-conflict wiring probe (disjoint arch → 201).

        Range/arch truth tables live in domain units (detect_conflicts)."""
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        template = BuildFactory.build(
            architectures=[Architecture.find("88f628x")],
            firmware_min=Firmware.find(1594),
            version__report_url=None,
        )
        with create_spk(template) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        info = create_info(template)
        info["arch"] = "cedarview"
        with create_spk(template, info=info) as spk2:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk2.read(),
                )
            )
        builds = db.session.execute(db.select(Build)).unique().scalars().all()
        self.assertEqual(len(builds), 2)

    def test_post_existing_package_not_author_not_maintainer_user(self):
        # Single 403 wiring probe (PermissionError -> 403 mapping); the
        # decision table lives in domain units (authorize_upload).
        user = UserFactory(roles=[Role.find("developer")])
        package = PackageFactory()
        db.session.commit()

        with create_spk(BuildFactory.build(version__package=package)) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert403(response)
        self.assertIn(
            "Insufficient permissions on this package",
            response.data.decode(),
        )

    def test_post_existing_package_maintainer_user(self):
        user = UserFactory(roles=[Role.find("developer")])
        package = PackageFactory(maintainers=[user])
        db.session.commit()

        build = BuildFactory.build(version__package=package)
        db.session.expire(package)
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

    def test_post_unknown_architecture(self):
        user = UserFactory(roles=[Role.find("developer")])
        db.session.commit()

        build = BuildFactory.build(architectures=[Architecture(code="newarch")])
        with create_spk(build) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("Unknown architecture: newarch", response.data.decode())

    def test_post_firmware_errors(self):
        user = UserFactory(roles=[Role.find("developer")])
        db.session.commit()

        with self.subTest(case="invalid_firmware"):
            build = BuildFactory.build(firmware_min=Firmware(version="1.0", build=42))
            with create_spk(build) as spk:
                response = self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            self.assert422(response)
            self.assertIn("Invalid firmware", response.data.decode())

        with self.subTest(case="unknown_firmware"):
            build = BuildFactory.build(firmware_min=Firmware(version="1.0", build=421))
            with create_spk(build) as spk:
                response = self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            self.assert422(response)
            self.assertIn("Unknown firmware", response.data.decode())

    def test_post_icons_in_info_only(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        with create_spk(build, with_package_icons=False, with_info_icons=True) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_icons_in_both(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        with create_spk(build, with_package_icons=True, with_info_icons=True) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_no_license(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(version__license=None)
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_version_flags_passthrough(self):
        """Single wiring probe: wizard/startable flags flow SPK -> DB.

        Branch logic lives in domain units (derive_quick_flags,
        derive_startable); other upload tests already assert the
        default (False/None) path via assertBuildInserted.
        """
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            install_wizard=True,
            upgrade_wizard=True,
            startable=False,
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_120_icon(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__icons={"120": IconFactory.build(size="120")}
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_wrong_info_language(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        for info_key, expected in (
            ("displayname_zzz", "Unknown INFO displayname language"),
            ("description_zzz", "Unknown INFO description language"),
        ):
            with self.subTest(info_key=info_key):
                build = BuildFactory.build()
                info = create_info(build)
                info[info_key] = info_key
                with create_spk(build, info=info) as spk:
                    response = self.client.post(
                        url_for("api.packages"),
                        headers=authorization_header(user),
                        data=spk.read(),
                    )
                self.assert422(response)
                self.assertIn(expected, response.data.decode())

    def test_post_wrong_version(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        info = create_info(build)
        info["version"] = "1.2.3~4"
        with create_spk(build, info=info) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("Invalid version", response.data.decode())

    def test_post_signed(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        with create_spk(build, signature="signature") as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("Package contains a signature", response.data.decode())

    def test_post_invalid_spk(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build()
        with create_spk(build) as spk:
            spk.seek(100)
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("Invalid SPK", response.data.decode())

    def test_post_signing_failure_returns_500_with_details(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()
        build = BuildFactory.build()
        self.app.config["GNUPG_PATH"] = "/tmp/gnupg-test"
        try:
            with create_spk(build) as spk:
                with patch(
                    "spkrepo.adapters.spk_io.SPK.sign",
                    side_effect=SPKSignError("timestamp failed"),
                ):
                    response = self.client.post(
                        url_for("api.packages"),
                        headers=authorization_header(user),
                        data=spk.read(),
                    )
        finally:
            self.app.config["GNUPG_PATH"] = None

        self.assert500(response)
        body = response.data.decode()
        self.assertIn("Failed to sign package", body)
        self.assertIn("timestamp failed", body)
        self.assertEqual(
            db.session.execute(db.select(Build)).scalars().unique().all(), []
        )

    def test_post_save_failure_returns_500_and_cleans_up_filesystem(self):
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()
        build = BuildFactory.build()
        package_name = build.version.package.name
        data_path = current_app.config["DATA_PATH"]

        with create_spk(build) as spk:
            with patch.object(Build, "save", side_effect=OSError("disk full")):
                response = self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )

        self.assert500(response)
        body = response.data.decode()
        self.assertIn("Failed to save files", body)
        self.assertIn("disk full", body)
        self.assertFalse(os.path.exists(os.path.join(data_path, package_name)))
        self.assertEqual(
            db.session.execute(db.select(Build)).scalars().unique().all(), []
        )

    def test_post_existing_version_matching_metadata(self):
        # A second build for the same version with identical metadata must succeed.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__upstream_version="1.0.0",
            architectures=[Architecture.find("88f6281", syno=True)],
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        new_build = BuildFactory.build(
            version=build.version,
            architectures=[Architecture.find("cedarview", syno=True)],
        )
        with create_spk(new_build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

    def test_post_existing_version_mismatched_upstream(self):
        # A second build with a different upstream_version must be rejected with 422.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__upstream_version="1.0.0",
            architectures=[Architecture.find("88f6281", syno=True)],
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        new_build = BuildFactory.build(
            version__upstream_version="2.0.0",
            version__version=build.version.version,
            version__package=build.version.package,
            architectures=[Architecture.find("cedarview", syno=True)],
        )
        with create_spk(new_build) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("upstream_version", response.data.decode())

    def test_post_existing_version_mismatched_displayname_rejected(self):
        # A second build with a different displayname must be rejected with 422.
        # Also verify the DB is not partially modified on rejection.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            architectures=[Architecture.find("88f628x")],
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        # Fetch the persisted version from the DB.
        persisted_version = get_only_build().version
        existing_displayname = persisted_version.displaynames["enu"].displayname

        # Second build: different arch to avoid conflict, modified displayname.
        new_build = BuildFactory.build(
            version=persisted_version,
            architectures=[Architecture.find("cedarview")],
        )
        info = create_info(new_build)
        info["displayname"] = existing_displayname + " MODIFIED"
        info["displayname_enu"] = existing_displayname + " MODIFIED"
        with create_spk(new_build, info=info) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn("displaynames", response.data.decode())

        db.session.expire_all()
        self.assertEqual(
            get_only_build().version.displaynames["enu"].displayname,
            existing_displayname,
        )

    def test_post_existing_version_different_changelog_allowed(self):
        # A second build with a different changelog must be accepted since
        # changelog is now per-build.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__upstream_version="1.0.0",
            architectures=[Architecture.find("88f6281", syno=True)],
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        persisted_build = get_only_build()
        existing_changelog = persisted_build.changelog or ""

        new_build = BuildFactory.build(
            version=build.version,
            architectures=[Architecture.find("cedarview", syno=True)],
        )
        info = create_info(new_build)
        info["changelog"] = existing_changelog + " MODIFIED"
        with create_spk(new_build, info=info) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

    def test_post_existing_version_different_description_allowed(self):
        # A second build with a different description must be accepted since
        # descriptions are now per-build.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__upstream_version="1.0.0",
            architectures=[Architecture.find("88f6281", syno=True)],
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        persisted_build = get_only_build()
        existing_description = persisted_build.descriptions["enu"].description

        new_build = BuildFactory.build(
            version=build.version,
            architectures=[Architecture.find("cedarview", syno=True)],
        )
        info = create_info(new_build)
        info["description"] = existing_description + " MODIFIED"
        info["description_enu"] = existing_description + " MODIFIED"
        with create_spk(new_build, info=info) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

    def test_post_existing_version_different_wizard_startable_allowed(self):
        # Wizards/startability are per-build: same-arch DSM 6 and DSM 7
        # variants of one version may differ (e.g. openssh's install guard).
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            version__upstream_version="1.0.0",
            architectures=[Architecture.find("88f6281", syno=True)],
            firmware_min=Firmware.find(23739),
            install_wizard=False,
            upgrade_wizard=False,
            startable=True,
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        new_build = BuildFactory.build(
            version=build.version,
            architectures=[Architecture.find("88f6281", syno=True)],
            firmware_min=Firmware.find(42661),
            install_wizard=True,
            upgrade_wizard=True,
            startable=False,
        )
        with create_spk(new_build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )

        builds = (
            db.session.execute(db.select(Build).order_by(Build.id))
            .scalars()
            .unique()
            .all()
        )
        self.assertEqual(
            [(b.install_wizard, b.upgrade_wizard, b.startable) for b in builds],
            [(False, False, True), (True, True, False)],
        )

    def test_post_201_response_body(self):
        # The 201 response body must contain package, version, firmware, architectures.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            architectures=[Architecture.find("88f628x")],
            firmware_min=Firmware.find(1594),
        )
        with create_spk(build) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert201(response)
        body = json.loads(response.data.decode())
        self.assertEqual(body["package"], build.version.package.name)
        self.assertEqual(body["version"], build.version.version_string)
        self.assertEqual(body["firmware"], build.firmware_min.firmware_string)
        self.assertEqual(body["architectures"], ["88f628x"])

    def test_post_with_firmware_max(self):
        # A build with firmware_max set should be accepted and stored correctly.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(
            firmware_min=Firmware.find(1594),
            firmware_max=Firmware.find(4458),
        )
        with create_spk(build) as spk:
            self.assert201(
                self.client.post(
                    url_for("api.packages"),
                    headers=authorization_header(user),
                    data=spk.read(),
                )
            )
        self.assertBuildInserted(get_only_build(), build, user)

    def test_post_firmware_max_errors(self):
        # os_max_ver that doesn't match the firmware regex returns 422;
        # valid format but unknown build number returns 422.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        for os_max_ver, expected in (
            ("not-a-firmware", "Invalid firmware value"),
            ("5.0-9999", "Unknown firmware"),
        ):
            with self.subTest(os_max_ver=os_max_ver):
                build = BuildFactory.build(firmware_min=Firmware.find(1594))
                info = create_info(build)
                info["os_max_ver"] = os_max_ver
                with create_spk(build, info=info) as spk:
                    response = self.client.post(
                        url_for("api.packages"),
                        headers=authorization_header(user),
                        data=spk.read(),
                    )
                self.assert422(response)
                self.assertIn(expected, response.data.decode())

    def test_post_firmware_max_less_than_firmware_min(self):
        # os_max_ver < firmware returns 422.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        # firmware_min=4458, firmware_max=1594 (max < min)
        build = BuildFactory.build(firmware_min=Firmware.find(4458))
        info = create_info(build)
        info["os_max_ver"] = Firmware.find(1594).firmware_string
        with create_spk(build, info=info) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn(
            "Maximum firmware must be greater than or equal to minimum firmware",
            response.data.decode(),
        )

    def test_post_unknown_install_dep_service(self):
        # An unknown install_dep_services value returns 422.
        user = UserFactory(roles=[Role.find("developer"), Role.find("package_admin")])
        db.session.commit()

        build = BuildFactory.build(version__service_dependencies=[])
        info = create_info(build)
        info["install_dep_services"] = "no-such-service"
        with create_spk(build, info=info) as spk:
            response = self.client.post(
                url_for("api.packages"),
                headers=authorization_header(user),
                data=spk.read(),
            )
        self.assert422(response)
        self.assertIn(
            "Unknown dependent service: no-such-service", response.data.decode()
        )


class CleanupOnFailureTestCase(BaseTestCase):
    """FS cleanup branches after a failed SPK save (filesystem boundary)."""

    def test_removes_package_dir_when_package_created(self):
        from spkrepo.adapters.upload_files import _cleanup_on_failure

        data_path = current_app.config["DATA_PATH"]
        package_dir = os.path.join(data_path, "newpkg")
        os.makedirs(os.path.join(package_dir, "1"))
        _cleanup_on_failure(data_path, "newpkg", 1, "newpkg/1/x.spk", True, False)
        self.assertFalse(os.path.exists(package_dir))

    def test_removes_version_dir_when_version_created(self):
        from spkrepo.adapters.upload_files import _cleanup_on_failure

        data_path = current_app.config["DATA_PATH"]
        version_dir = os.path.join(data_path, "pkg", "2")
        sibling_dir = os.path.join(data_path, "pkg", "1")
        os.makedirs(version_dir)
        os.makedirs(sibling_dir)
        _cleanup_on_failure(data_path, "pkg", 2, "pkg/2/x.spk", False, True)
        self.assertFalse(os.path.exists(version_dir))
        self.assertTrue(os.path.exists(sibling_dir))

    def test_removes_only_the_failed_build_file(self):
        from spkrepo.adapters.upload_files import _cleanup_on_failure

        data_path = current_app.config["DATA_PATH"]
        version_dir = os.path.join(data_path, "pkg", "3")
        os.makedirs(version_dir)
        failed = os.path.join(version_dir, "a.spk")
        kept = os.path.join(version_dir, "b.spk")
        for path in (failed, kept):
            with open(path, "wb") as f:
                f.write(b"x")
        _cleanup_on_failure(data_path, "pkg", 3, "pkg/3/a.spk", False, False)
        self.assertFalse(os.path.exists(failed))
        self.assertTrue(os.path.exists(kept))
        self.assertTrue(os.path.exists(version_dir))

    def test_missing_build_file_does_not_raise(self):
        from spkrepo.adapters.upload_files import _cleanup_on_failure

        data_path = current_app.config["DATA_PATH"]
        os.makedirs(os.path.join(data_path, "pkg", "4"))
        _cleanup_on_failure(data_path, "pkg", 4, "pkg/4/missing.spk", False, False)


class DeferredBlueprintApiTestCase(BaseTestCase):
    """Production WSGI creates the app without blueprints, then registers api."""

    def create_app(self):
        self.DATA_PATH = tempfile.mkdtemp("spkrepo")
        self.SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.DATA_PATH}/test.db"
        app = create_app(config=self, register_blueprints=False, init_admin=False)
        app.register_blueprint(api, url_prefix="/api")
        return app

    def test_api_rate_limit_applies_after_deferred_registration(self):
        for _ in range(60):
            response = self.client.post(url_for("api.packages"))
            self.assert401(response)
        response = self.client.post(url_for("api.packages"))
        self.assertEqual(response.status_code, 429)

    def test_deferred_api_blueprint_is_csrf_exempt(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        response = self.client.post(url_for("api.packages"))
        self.assert401(response)
