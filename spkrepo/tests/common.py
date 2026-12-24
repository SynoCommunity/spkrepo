# -*- coding: utf-8 -*-
import base64
import datetime
import hashlib
import io
import itertools
import json
import os
import random
import shutil
import subprocess
import tarfile
import tempfile
from configparser import ConfigParser
from contextlib import contextmanager
from unittest.mock import patch

import factory
import factory.alchemy
import factory.fuzzy
import faker
from factory.alchemy import SQLAlchemyModelFactory
from flask import current_app, g, url_for
from flask_security import hash_password
from flask_testing import TestCase

from spkrepo import create_app
from spkrepo.adapters.seed import populate_reference_data
from spkrepo.domain.shared_kernel import translate_arch_to_syno
from spkrepo.ext import db
from spkrepo.models import (
    Architecture,
    Build,
    BuildDescription,
    BuildManifest,
    DisplayName,
    DownloadStat,
    Firmware,
    Icon,
    Language,
    Package,
    Role,
    Screenshot,
    Service,
    User,
    Version,
)

fake = faker.Faker()


class QueryFactory(factory.DictFactory):
    timezone = fake.timezone().split("/")[1]
    language = factory.LazyAttribute(
        lambda x: random.choice(
            [
                language.code
                for language in db.session.execute(db.select(Language)).scalars()
            ]
        )
    )
    arch = factory.LazyAttribute(
        lambda x: random.choice(
            [
                translate_arch_to_syno(a.code)
                for a in db.session.execute(
                    db.select(Architecture).filter(Architecture.code != "noarch")
                ).scalars()
            ]
        )
    )
    build = factory.LazyAttribute(
        lambda x: random.choice(
            [f.build for f in db.session.execute(db.select(Firmware)).scalars()]
        )
    )
    major = factory.LazyAttribute(
        lambda x: int(Firmware.find(x.build).version.split(".")[0])
    )
    minor = factory.LazyAttribute(
        lambda x: int(Firmware.find(x.build).version.split(".")[1])
    )
    unique = factory.LazyAttribute(
        lambda x: (
            f"synology_{x.arch}_"
            f"{random.choice([1, 2, 4, 15, 18, 24])}"
            f"{random.choice([12, 13, 14, 15])}"
            f"{random.choice(['', 'j', '+'])}"
        )
    )
    package_update_channel = factory.fuzzy.FuzzyChoice(["stable", "beta"])


class UserFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = User

    username = factory.LazyAttribute(lambda x: fake.user_name())
    email = factory.LazyAttribute(lambda x: fake.email())
    password = factory.LazyAttribute(lambda x: fake.password())
    api_key = factory.LazyAttribute(lambda x: fake.sha256())
    github_access_token = None
    fs_uniquifier = factory.LazyAttribute(lambda x: fake.md5())
    active = True
    # Use LazyAttribute so each user gets the time of their creation,
    # not class load time
    confirmed_at = factory.LazyAttribute(lambda x: datetime.datetime.now())

    @factory.post_generation
    def hashed_password(obj, create, extracted, **kwargs):
        if create:
            obj.orig_pass = obj.password
            obj.password = hash_password(obj.password)


class IconFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = Icon

    size = factory.fuzzy.FuzzyChoice(["72", "120"])


class ScreenshotFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = Screenshot


class DisplayNameFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = DisplayName

    language = factory.LazyAttribute(lambda x: Language.find("enu"))
    displayname = factory.LazyAttribute(lambda x: " ".join(fake.words(nb=2)).title())


class BuildDescriptionFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = BuildDescription

    language = factory.LazyAttribute(lambda x: Language.find("enu"))
    description = factory.LazyAttribute(lambda x: " ".join(fake.sentences(nb=5)))


class PackageFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = Package

    name = factory.Sequence(lambda n: f"test_{n}")

    @factory.post_generation
    def add_screenshot(self, create, extracted, **kwargs):
        if extracted is None or extracted:
            if not self.screenshots:
                screenshot_path = os.path.join(self.name, "screenshot_0.png")
                self.screenshots.append(
                    ScreenshotFactory.simple_generate(create, path=screenshot_path)
                )

    @classmethod
    def _after_postgeneration(cls, obj, create, results=None):
        if not create:
            return
        os.mkdir(os.path.join(current_app.config["DATA_PATH"], obj.name))
        for screenshot in obj.screenshots:
            screenshot_path = os.path.join(
                current_app.config["DATA_PATH"], screenshot.path
            )
            if not os.path.exists(screenshot_path):
                screenshot.save(create_image(f"Screenshot {obj.name}"))


class VersionFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = Version

    package = factory.SubFactory(PackageFactory)
    version = factory.Sequence(lambda n: n)
    upstream_version = factory.LazyAttribute(
        lambda x: (
            f"{fake.random_int(0, 5)}.{fake.random_int(0, 10)}.{fake.random_int(0, 15)}"
        )
    )
    report_url = factory.LazyAttribute(lambda x: fake.url())
    distributor = factory.LazyAttribute(lambda x: fake.name())
    distributor_url = factory.LazyAttribute(lambda x: fake.url())
    maintainer = factory.LazyAttribute(lambda x: fake.name())
    maintainer_url = factory.LazyAttribute(lambda x: fake.url())
    license = factory.LazyAttribute(lambda x: fake.text())
    service_dependencies = factory.LazyAttribute(
        lambda x: [
            random.choice(db.session.execute(db.select(Service)).scalars().all())
        ]
    )

    @factory.post_generation
    def add_displayname(self, create, extracted, **kwargs):
        if extracted is None or extracted:
            if "enu" not in self.displaynames:
                displayname = self.package.name.replace("_", " ").title()
                self.displaynames["enu"] = DisplayNameFactory.simple_generate(
                    create, language=Language.find("enu"), displayname=displayname
                )

    @factory.post_generation
    def add_icon(self, create, extracted, **kwargs):
        if extracted is None or extracted:
            if "72" not in self.icons:
                icon_path = os.path.join(
                    self.package.name, str(self.version), "icon_72.png"
                )
                self.icons["72"] = IconFactory.simple_generate(
                    create, path=icon_path, size="72"
                )

    @classmethod
    def _after_postgeneration(cls, obj, create, results=None):
        if not create:
            return
        os.mkdir(
            os.path.join(
                current_app.config["DATA_PATH"], obj.package.name, str(obj.version)
            )
        )
        for size, icon in obj.icons.items():
            icon_path = os.path.join(current_app.config["DATA_PATH"], icon.path)
            if not os.path.exists(icon_path):
                icon.save(create_icon(obj.displaynames["enu"].displayname, int(size)))


class BuildFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = Build

    version = factory.SubFactory(VersionFactory)
    firmware_min = factory.LazyAttribute(
        lambda x: random.choice(db.session.execute(db.select(Firmware)).scalars().all())
    )
    firmware_max = None
    changelog = factory.LazyAttribute(lambda x: fake.sentence())
    install_wizard = False
    upgrade_wizard = False
    startable = None
    architectures = factory.LazyAttribute(
        lambda x: [
            random.choice(
                db.session.execute(
                    db.select(Architecture).filter(Architecture.code != "noarch")
                )
                .scalars()
                .all()
            )
        ]
    )

    @factory.post_generation
    def buildmanifest(self, create, extracted, **kwargs):
        if extracted is False:
            return

        default_manifest = {
            "dependencies": fake.word(),
            "conf_dependencies": json.dumps({fake.word(): {"dsm_min_ver": "5.0-4300"}}),
            "conflicts": fake.word(),
            "conf_conflicts": json.dumps({fake.word(): {"dsm_min_ver": "5.0-4300"}}),
            "conf_privilege": json.dumps({"defaults": {"run-as": "root"}}),
            "conf_resource": json.dumps(
                {
                    "usr-local-linker": {
                        "lib": ["lib/foo"],
                        "bin": ["bin/foo"],
                        "etc": ["etc/foo"],
                    }
                }
            ),
        }

        manifest_kwargs = dict(default_manifest)

        if isinstance(extracted, dict):
            manifest_kwargs.update(extracted)
        elif extracted not in (None, True):
            raise ValueError("buildmanifest expects a dict, True, False, or None")

        if kwargs:
            manifest_kwargs.update(kwargs)

        manifest = BuildManifest(**manifest_kwargs)
        self.buildmanifest = manifest

    @factory.post_generation
    def add_description(self, create, extracted, **kwargs):
        if extracted is None or extracted:
            if "enu" not in self.descriptions:
                self.descriptions["enu"] = BuildDescriptionFactory.simple_generate(
                    create, language=Language.find("enu")
                )

    @factory.post_generation
    def create_spk(self, create, extracted, **kwargs):
        if not create:
            return
        build_filename = Build.generate_filename(
            self.version.package, self.version, self.firmware_min, self.architectures
        )
        self.path = os.path.join(
            self.version.package.name, str(self.version.version), build_filename
        )
        with create_spk(self) as spk_stream:
            self.save(spk_stream)
            if self.md5 is None:
                self.md5 = self.calculate_md5()
            if self.size is None:
                self.size = self.calculate_size()
        spk_stream.close()

    @classmethod
    def create_batch(cls, size, **kwargs):
        if (
            "version" in kwargs
            and "firmware_min" not in kwargs
            and "architectures" not in kwargs
        ):
            combinations = itertools.product(
                db.session.execute(db.select(Firmware)).scalars().all(),
                db.session.execute(
                    db.select(Architecture).filter(Architecture.code != "noarch")
                )
                .scalars()
                .all(),
            )
            batch = []
            for _ in range(size):
                firmware, architecture = next(combinations)
                batch.append(
                    cls.create(
                        architectures=[architecture],
                        firmware_min=firmware,
                        **kwargs,
                    )
                )
            return batch
        return super(BuildFactory, cls).create_batch(size, **kwargs)


class DownloadStatFactory(SQLAlchemyModelFactory):
    class Meta:
        sqlalchemy_session = db.session
        model = DownloadStat

    package = factory.LazyAttribute(lambda x: x.build.version.package)
    build = factory.SubFactory(BuildFactory)
    architecture = factory.LazyAttribute(lambda x: x.build.architectures[0])
    firmware_build = factory.LazyAttribute(
        lambda x: random.choice(
            [f.build for f in db.session.execute(db.select(Firmware)).scalars()]
        )
    )
    date = factory.LazyAttribute(lambda x: fake.date_this_month())
    count = factory.LazyAttribute(lambda x: random.randint(1, 1000))


class BaseTestCase(TestCase):
    DEBUG = True
    TESTING = True
    CACHE_TYPE = "SimpleCache"
    LOGIN_DISABLED = False
    WTF_CSRF_ENABLED = False
    CACHE_NO_NULL_WARNING = True
    # Rate limiter uses isolated in-memory storage per test app (each test
    # builds a fresh app, so counters never leak between tests).
    RATELIMIT_STORAGE_URI = "memory://"
    # Keep the production sha512_crypt scheme but lower its rounds: every user
    # create/login in the suite pays the KDF and production cost isn't under test.
    SECURITY_PASSWORD_HASH_PASSLIB_OPTIONS = {"sha512_crypt__rounds": 1000}

    def create_app(self):
        self.DATA_PATH = tempfile.mkdtemp("spkrepo")
        self.SQLALCHEMY_DATABASE_URI = f"sqlite:///{self.DATA_PATH}/test.db"
        return create_app(config=self)

    def setUp(self):
        db.drop_all()
        db.create_all()
        populate_reference_data()
        db.session.commit()
        db.session.autoflush = False

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        db.engine.dispose()
        db.session.autoflush = True
        shutil.rmtree(self.DATA_PATH)

    def login(self, email, password):
        return self.client.post(
            url_for("security.login"),
            data=dict(email=email, password=password),
            follow_redirects=False,
        )

    def logout(self):
        return self.client.post(url_for("security.logout"), follow_redirects=True)

    def create_user(self, *args, **kwargs):
        user = UserFactory(
            roles=[
                db.session.execute(db.select(Role).filter_by(name=role)).scalars().one()
                for role in args
            ],
            **kwargs,
        )
        db.session.commit()
        return user

    @contextmanager
    def logged_user(self, *args, **kwargs):
        user = self.create_user(*args, **kwargs)
        self.login(user.email, user.orig_pass)
        yield user
        self.logout()

    def assert201(self, response, message=None):
        self.assertStatus(response, 201, message)

    def assert302(self, response, message=None):
        self.assertStatus(response, 302, message)

    def assertRedirectsTo(self, response, location, message=None):
        self.assertEqual(response.location, location, message)

    def assert409(self, response, message=None):
        self.assertStatus(response, 409, message)

    def assert422(self, response, message=None):
        self.assertStatus(response, 422, message)

    def assertHeader(self, response, header, value, message=None):
        self.assertIn(header, response.headers, message)
        self.assertEqual(response.headers[header], value, message)


def run_task_sync(task):
    """Return a mock for .delay() that runs the task synchronously in-process.

    Usage:
        with patch_resync_info(), patch_resync_file():
            ...

    Calls the Celery *task object* (not ``.run``) so the FlaskTask
    ``__call__`` path — including its app-context binding — is exercised,
    matching how a worker dispatches the task. The mock captures the
    build_id/build_label args the action passes to .delay() and returns a
    fake result id, so DB state is updated before assertions run — no broker.
    """

    def fake_delay(build_id, build_label=""):
        task(build_id, build_label)

        class FakeResult:
            id = "fake-task-id"

        return FakeResult()

    return fake_delay


def patch_resync_info():
    from spkrepo.views.tasks import resync_build_metadata

    return patch.object(
        resync_build_metadata,
        "delay",
        side_effect=run_task_sync(resync_build_metadata),
    )


def patch_resync_file():
    from spkrepo.views.tasks import resync_build_file

    return patch.object(
        resync_build_file, "delay", side_effect=run_task_sync(resync_build_file)
    )


def create_info(build):
    """
    Create a dict to emulate the INFO file of a SPK.

    :param build: build to use to construct the info dict
    :type build: :class:`~spkrepo.models.Build`
    :return: the info dict
    """
    info = {
        "package": build.version.package.name,
        "version": build.version.version_string,
        "arch": " ".join(translate_arch_to_syno(a.code) for a in build.architectures),
        "displayname": build.version.displaynames["enu"].displayname,
        "description": build.descriptions["enu"].description,
        "firmware": build.firmware_min.firmware_string,
    }
    if build.firmware_max:
        info["os_max_ver"] = build.firmware_max.firmware_string
    if build.changelog:
        info["changelog"] = build.changelog
    if build.version.report_url:
        info["report_url"] = build.version.report_url
    if build.version.distributor:
        info["distributor"] = build.version.distributor
    if build.version.distributor_url:
        info["distributor_url"] = build.version.distributor_url
    if build.version.maintainer:
        info["maintainer"] = build.version.maintainer
    if build.version.maintainer_url:
        info["maintainer_url"] = build.version.maintainer_url
    if build.buildmanifest and build.buildmanifest.dependencies:
        info["install_dep_packages"] = build.buildmanifest.dependencies
    if build.buildmanifest and build.buildmanifest.conflicts:
        info["install_conflict_packages"] = build.buildmanifest.conflicts
    if build.version.service_dependencies:
        # Space-separated to match the .split() parsing in
        # adapters.repositories.resolve_services
        info["install_dep_services"] = " ".join(
            s.code for s in build.version.service_dependencies
        )
    if build.startable is not None:
        info["startable"] = "yes" if build.startable else "no"
    for language, displayname in build.version.displaynames.items():
        info[f"displayname_{language}"] = displayname.displayname
    for language, description in build.descriptions.items():
        info[f"description_{language}"] = description.description
    if build.buildmanifest and any(
        getattr(build.buildmanifest, attr) is not None
        for attr in (
            "conf_dependencies",
            "conf_conflicts",
            "conf_privilege",
            "conf_resource",
        )
    ):
        info["support_conf_folder"] = "yes"
    return info


def create_icon(text, size=72):
    """
    Create a square icon with some `text` and the given `size`.

    :param text: text to display in the icon
    :param int size: size of the icon
    :return: the icon stream
    """
    return create_image(text, size, size)


def create_image(text, width=640, height=480):
    """
    Create an image with some `text` and the given `width` and `height`.
    The caller owns the returned stream and is responsible for closing it.

    :param text: text to display in the image
    :param int width: width of the image
    :param int height: height of the image
    :return: the image stream
    """
    command = [
        "convert",
        "-size",
        f"{width}x{height}",
        "canvas:none",
        "-gravity",
        "Center",
        "-fill",
        "grey",
        "-draw",
        f"roundRectangle 0,0 {width},{height} 15,15",
        "-fill",
        "black",
        "-pointsize",
        "12",
        "-draw",
        f"text 0,0 '{text}'",
        "png:-",
    ]
    screenshot_stream = io.BytesIO()
    process = subprocess.Popen(command, stdout=subprocess.PIPE)
    screenshot_stream.write(process.communicate()[0])
    screenshot_stream.seek(0)
    return screenshot_stream


def create_spk(
    build,
    info=None,
    signature=None,
    with_checksum=False,
    with_package_icons=True,
    with_info_icons=False,
    with_info=True,
    with_package=True,
    with_scripts=True,
    with_conf=False,
    info_encoding="utf-8",
    license_encoding="utf-8",
    signature_encoding="ascii",
    conf_dependencies_encoding="utf-8",
    conf_conflicts_encoding="utf-8",
    conf_privilege_encoding="utf-8",
    conf_resource_encoding="utf-8",
):
    """
    Create a valid SPK file.

    :param build: base build on which the SPK will be built
    :type build: :class:`~spkrepo.models.Build`
    :param info: INFO dict or `None` to use the result of :func:`create_info`
    :type info: dict or io.BytesIO
    :param signature: content of the syno_signature.asc file, if any
    :param bool with_checksum: whether to include the checksum in the INFO
    :param bool with_package_icons: whether to include the icons in the SPK
    :param bool with_info_icons: whether to include the icons in the INFO
    :param bool with_info: whether to include the INFO file
    :param bool with_package: whether to include the package.tgz file
    :param bool with_scripts: whether to include the scripts folder
    :param bool with_conf: whether to include the conf folder
    :param info_encoding: encoding for the INFO file
    :param license_encoding: encoding for the LICENSE file
    :param signature_encoding: encoding for the syno_signature.asc file
    :param conf_dependencies_encoding: encoding for the conf/PKG_DEPS file
    :param conf_conflicts_encoding: encoding for the conf/PKG_CONX file
    :param conf_privilege_encoding: encoding for the conf/privilege file
    :param conf_resource_encoding: encoding for the conf/resource file
    :return: the created SPK stream
    """
    info = info or create_info(build)

    spk_stream = io.BytesIO()
    spk = tarfile.TarFile(fileobj=spk_stream, mode="w")

    # license
    if build.version.license:
        license_stream = io.BytesIO(build.version.license.encode(license_encoding))
        license_tarinfo = tarfile.TarInfo("LICENSE")
        license_stream.seek(0, io.SEEK_END)
        license_tarinfo.size = license_stream.tell()
        license_stream.seek(0)
        spk.addfile(license_tarinfo, fileobj=license_stream)

    # signature
    if signature is not None:
        signature_stream = io.BytesIO(signature.encode(signature_encoding))
        signature_tarinfo = tarfile.TarInfo("syno_signature.asc")
        signature_stream.seek(0, io.SEEK_END)
        signature_tarinfo.size = signature_stream.tell()
        signature_stream.seek(0)
        spk.addfile(signature_tarinfo, fileobj=signature_stream)

    # conf
    manifest = build.buildmanifest
    include_conf_folder = (
        with_conf
        or (manifest and manifest.conf_dependencies is not None)
        or (manifest and manifest.conf_conflicts is not None)
        or (manifest and manifest.conf_privilege is not None)
        or (manifest and manifest.conf_resource is not None)
    )

    if include_conf_folder and not isinstance(info, io.BytesIO):
        info["support_conf_folder"] = "yes"

    if include_conf_folder:
        conf_folder_tarinfo = tarfile.TarInfo("conf")
        conf_folder_tarinfo.type = tarfile.DIRTYPE
        conf_folder_tarinfo.mode = 0o755
        spk.addfile(conf_folder_tarinfo)
        if manifest and manifest.conf_dependencies is not None:
            conf_tarinfo = tarfile.TarInfo("conf/PKG_DEPS")
            config = ConfigParser()
            config.read_dict(json.loads(manifest.conf_dependencies))
            conf_stream = io.StringIO()
            config.write(conf_stream)
            conf_stream_bytes = io.BytesIO(
                conf_stream.getvalue().encode(conf_dependencies_encoding)
            )
            conf_stream_bytes.seek(0, io.SEEK_END)
            conf_tarinfo.size = conf_stream_bytes.tell()
            conf_stream_bytes.seek(0)
            spk.addfile(conf_tarinfo, fileobj=conf_stream_bytes)
        if manifest and manifest.conf_conflicts is not None:
            conf_tarinfo = tarfile.TarInfo("conf/PKG_CONX")
            config = ConfigParser()
            config.read_dict(json.loads(manifest.conf_conflicts))
            conf_stream = io.StringIO()
            config.write(conf_stream)
            conf_stream_bytes = io.BytesIO(
                conf_stream.getvalue().encode(conf_conflicts_encoding)
            )
            conf_stream_bytes.seek(0, io.SEEK_END)
            conf_tarinfo.size = conf_stream_bytes.tell()
            conf_stream_bytes.seek(0)
            spk.addfile(conf_tarinfo, fileobj=conf_stream_bytes)
        if manifest and manifest.conf_privilege is not None:
            conf_tarinfo = tarfile.TarInfo("conf/privilege")
            conf_stream_bytes = io.BytesIO(
                manifest.conf_privilege.encode(conf_privilege_encoding)
            )
            conf_stream_bytes.seek(0, io.SEEK_END)
            conf_tarinfo.size = conf_stream_bytes.tell()
            conf_stream_bytes.seek(0)
            spk.addfile(conf_tarinfo, fileobj=conf_stream_bytes)
        if manifest and manifest.conf_resource is not None:
            conf_tarinfo = tarfile.TarInfo("conf/resource")
            conf_stream_bytes = io.BytesIO(
                manifest.conf_resource.encode(conf_resource_encoding)
            )
            conf_stream_bytes.seek(0, io.SEEK_END)
            conf_tarinfo.size = conf_stream_bytes.tell()
            conf_stream_bytes.seek(0)
            spk.addfile(conf_tarinfo, fileobj=conf_stream_bytes)

    # wizards
    wizards = []
    if build.install_wizard:
        wizards.append("install")
    if build.upgrade_wizard:
        wizards.append("upgrade")
    if wizards:
        wizard_folder_tarinfo = tarfile.TarInfo("WIZARD_UIFILES")
        wizard_folder_tarinfo.type = tarfile.DIRTYPE
        wizard_folder_tarinfo.mode = 0o755
        spk.addfile(wizard_folder_tarinfo)
        for wizard in wizards:
            wizard_tarinfo = tarfile.TarInfo(f"WIZARD_UIFILES/{wizard}_uifile")
            wizard_stream = io.BytesIO(wizard.encode("utf-8"))
            wizard_stream.seek(0, io.SEEK_END)
            wizard_tarinfo.size = wizard_stream.tell()
            wizard_stream.seek(0)
            spk.addfile(wizard_tarinfo, fileobj=wizard_stream)

    # scripts
    if with_scripts:
        scripts_folder_tarinfo = tarfile.TarInfo("scripts")
        scripts_folder_tarinfo.type = tarfile.DIRTYPE
        scripts_folder_tarinfo.mode = 0o755
        spk.addfile(scripts_folder_tarinfo)
        for script in (
            "preinst",
            "postinst",
            "preuninst",
            "postuninst",
            "preupgrade",
            "postupgrade",
            "start-stop-status",
        ):
            script_tarinfo = tarfile.TarInfo(f"scripts/{script}")
            script_stream = io.BytesIO(script.encode("utf-8"))
            script_stream.seek(0, io.SEEK_END)
            script_tarinfo.size = script_stream.tell()
            script_stream.seek(0)
            spk.addfile(script_tarinfo, fileobj=script_stream)

    # package
    if with_package:
        package_stream = io.BytesIO()
        package = tarfile.TarFile(fileobj=package_stream, mode="w")
        arch_codes = "-".join(a.code for a in build.architectures)
        unique = (
            f"{build.version.package.name}-{build.version.version}-"
            f"{build.firmware_min.build}-[{arch_codes}]"
        )
        unique_stream = io.BytesIO(unique.encode("utf-8"))
        unique_tarinfo = tarfile.TarInfo("unique")
        unique_stream.seek(0, io.SEEK_END)
        unique_tarinfo.size = unique_stream.tell()
        unique_stream.seek(0)
        package.addfile(unique_tarinfo, fileobj=unique_stream)
        unique_stream.close()
        package.close()
        package_tarinfo = tarfile.TarInfo("package.tgz")
        package_stream.seek(0, io.SEEK_END)
        package_tarinfo.size = package_stream.tell()
        package_stream.seek(0)
        spk.addfile(package_tarinfo, fileobj=package_stream)
        if "checksum" not in info and with_checksum:
            checksum = hashlib.md5()
            package_stream.seek(0)
            for chunk in iter(lambda: package_stream.read(io.DEFAULT_BUFFER_SIZE), b""):
                checksum.update(chunk)
            info["checksum"] = checksum.hexdigest().decode("utf-8")
        package_stream.close()

    # icons
    if with_package_icons or with_info_icons:
        for size, icon in build.version.icons.items():
            with create_icon(build.version.package.name, int(size)) as f:
                suffix = "" if size == "72" else f"_{size}"
                if with_package_icons:
                    icon_tarinfo = tarfile.TarInfo(f"PACKAGE_ICON{suffix}.PNG")
                    f.seek(0, io.SEEK_END)
                    icon_tarinfo.size = f.tell()
                    f.seek(0)
                    spk.addfile(icon_tarinfo, fileobj=f)
                if with_info_icons:
                    f.seek(0)
                    info[f"package_icon{suffix}"] = base64.b64encode(f.read()).decode(
                        "utf-8"
                    )

    # info
    if with_info:
        if isinstance(info, io.BytesIO):
            info_stream = info
        else:
            b = "\n".join([f'{k}="{v}"' for k, v in info.items()]).encode(info_encoding)
            info_stream = io.BytesIO(b)
        info_tarinfo = tarfile.TarInfo("INFO")
        info_stream.seek(0, io.SEEK_END)
        info_tarinfo.size = info_stream.tell()
        info_stream.seek(0)
        spk.addfile(info_tarinfo, fileobj=info_stream)

    spk.close()
    spk_stream.seek(0)

    return spk_stream


def assert_view_access(case, endpoint, expectations, anonymous_status=403):
    """Assert HTTP status for anonymous and per-role GETs to ``endpoint``.

    ``expectations`` is an iterable of ``((roles...), status)``; an empty roles
    tuple is a plain authenticated user. Pass ``anonymous_status=None`` to skip
    the anonymous check when a test asserts its redirect separately.
    """
    if anonymous_status is not None:
        response = case.client.get(url_for(endpoint))
        case.assertEqual(
            response.status_code, anonymous_status, f"anonymous {endpoint}"
        )
    for roles, expected in expectations:
        with case.subTest(endpoint=endpoint, roles=roles or ("user",)):
            user = case.create_user(*roles)
            with case.client.session_transaction() as sess:
                sess["_user_id"] = user.get_id()
                sess["_fresh"] = True
            # The test harness keeps one app context alive; drop Flask-Login /
            # Flask-Principal's per-context caches so the next role takes effect.
            g.pop("_login_user", None)
            g.pop("identity", None)
            response = case.client.get(url_for(endpoint))
            case.assertEqual(response.status_code, expected, endpoint)
            with case.client.session_transaction() as sess:
                sess.clear()
