# -*- coding: utf-8 -*-
import os

from flask import current_app, url_for

from spkrepo.ext import db
from spkrepo.models import Architecture, Package
from tests.base import BaseTestCase
from tests.factories import BuildFactory, DownloadStatFactory, PackageFactory
from tests.helpers import assert_view_access, create_image


class PackageTestCase(BaseTestCase):
    def test_access_matrix(self):
        assert_view_access(
            self,
            "package.index_view",
            [
                ((), 403),
                (("developer",), 403),
                (("package_admin",), 200),
                (("admin",), 403),
            ],
        )

    def test_on_model_create(self):
        self.assertEqual(len(db.session.execute(db.select(Package)).scalars().all()), 0)
        with self.logged_user("package_admin"):
            self.client.post(url_for("package.create_view"), data=dict(name="test"))
        self.assertEqual(len(db.session.execute(db.select(Package)).scalars().all()), 1)
        package = db.session.execute(db.select(Package)).scalars().one()
        package_path = os.path.join(current_app.config["DATA_PATH"], package.name)
        self.assertTrue(os.path.exists(package_path))

    def test_on_model_delete(self):
        package = PackageFactory()
        db.session.commit()
        self.assertEqual(len(db.session.execute(db.select(Package)).scalars().all()), 1)
        package_path = os.path.join(current_app.config["DATA_PATH"], package.name)
        self.assertTrue(os.path.exists(package_path))
        with self.logged_user("package_admin", "admin"):
            self.client.post(url_for("package.delete_view", id=str(package.id)))
        self.assertEqual(len(db.session.execute(db.select(Package)).scalars().all()), 0)
        self.assertTrue(not os.path.exists(package_path))

    def test_list_archived_filter(self):
        active_pkg = PackageFactory(name="zzz_active_only_pkg")
        archived_pkg = PackageFactory(name="zzz_archived_only_pkg")
        BuildFactory(version__package=active_pkg, active=True)
        BuildFactory(version__package=archived_pkg, active=False)
        db.session.commit()
        with self.logged_user("package_admin"):
            archived = self.client.get(url_for("package.index_view", archived="yes"))
            active = self.client.get(url_for("package.index_view", archived="no"))
        self.assert200(archived)
        archived_body = archived.data.decode()
        self.assertIn("zzz_archived_only_pkg", archived_body)
        self.assertNotIn("zzz_active_only_pkg", archived_body)
        self.assert200(active)
        active_body = active.data.decode()
        self.assertIn("zzz_active_only_pkg", active_body)
        self.assertNotIn("zzz_archived_only_pkg", active_body)


class ArchitectureValidationTestCase(BaseTestCase):
    def test_unsafe_architecture_code_is_rejected(self):
        user = self.create_user("package_admin")
        self.login(user.email, user.orig_pass)
        response = self.client.post(
            url_for("architecture.create_view"),
            data=dict(code="/../../../../tmp/pwn"),
        )
        self.assert200(response)
        self.assertIsNone(
            db.session.execute(
                db.select(Architecture).where(
                    Architecture.code == "/../../../../tmp/pwn"
                )
            ).scalar_one_or_none()
        )


class PackageDetailsBreakdownTestCase(BaseTestCase):
    def test_details_renders_arch_and_firmware_breakdowns(self):
        build = BuildFactory()
        DownloadStatFactory(build=build, count=1234)
        db.session.commit()
        with self.logged_user("package_admin"):
            response = self.client.get(
                url_for(
                    "package.details_view",
                    id=str(build.version.package_id),
                )
            )
        self.assert200(response)
        body = response.data.decode()
        self.assertIn(build.architectures[0].code, body)
        self.assertIn("1,234", body)

    def test_details_renders_empty_breakdown_state(self):
        package = PackageFactory()
        db.session.commit()
        with self.logged_user("package_admin"):
            response = self.client.get(
                url_for("package.details_view", id=str(package.id))
            )
        self.assert200(response)
        self.assertIn("No NAS downloads in the last 90 days", response.data.decode())


class ScreenshotTestCase(BaseTestCase):
    def test_access_matrix(self):
        assert_view_access(
            self,
            "screenshot.index_view",
            [
                ((), 403),
                (("developer",), 403),
                (("package_admin",), 200),
                (("admin",), 403),
            ],
        )

    def test_create(self):
        package = PackageFactory(add_screenshot=False)
        db.session.commit()
        self.assertEqual(len(package.screenshots), 0)
        with self.logged_user("package_admin"):
            self.client.post(
                url_for("screenshot.create_view"),
                data=dict(
                    package=str(package.id),
                    path=(create_image("Test", 1280, 1024), "test.png"),
                ),
            )
        self.assertEqual(len(package.screenshots), 1)
        self.assertTrue(package.screenshots[0].path.endswith("screenshot_1.png"))

    def test_delete_removes_file(self):
        package = PackageFactory(add_screenshot=False)
        db.session.commit()
        with self.logged_user("package_admin"):
            self.client.post(
                url_for("screenshot.create_view"),
                data=dict(
                    package=str(package.id),
                    path=(create_image("Delete Test", 1280, 1024), "test.png"),
                ),
            )
            db.session.expire_all()
            self.assertEqual(len(package.screenshots), 1)
            screenshot = package.screenshots[0]
            screenshot_path = os.path.join(
                current_app.config["DATA_PATH"], screenshot.path
            )
            self.assertTrue(os.path.exists(screenshot_path))

            self.client.post(url_for("screenshot.delete_view", id=str(screenshot.id)))
        db.session.expire_all()
        self.assertEqual(len(package.screenshots), 0)
        self.assertFalse(os.path.exists(screenshot_path))


class IndexTestCase(BaseTestCase):
    def test_anonymous_redirects_to_login(self):
        response = self.client.get(url_for("admin.index"), follow_redirects=False)
        self.assert302(response)
        self.assertRedirectsTo(response, url_for("security.login"))

    def test_access_matrix(self):
        assert_view_access(
            self,
            "admin.index",
            [
                ((), 403),
                (("developer",), 200),
                (("package_admin",), 200),
                (("admin",), 200),
            ],
            anonymous_status=None,
        )

    def test_renders_download_charts(self):
        """The index charts aggregate real download stats for privileged users."""
        build = BuildFactory()
        DownloadStatFactory(build=build, count=987654)
        db.session.commit()
        with self.logged_user("package_admin"):
            response = self.client.get(url_for("admin.index"))
        self.assert200(response)
        self.assertIn(b"987654", response.data)

    def test_renders_charts_for_developer(self):
        """The maintainer-scoped chart queries run for non-privileged users."""
        build = BuildFactory()
        DownloadStatFactory(build=build, count=987654)
        db.session.commit()
        with self.logged_user("developer"):
            response = self.client.get(url_for("admin.index"))
        self.assert200(response)
