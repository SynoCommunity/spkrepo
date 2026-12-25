# -*- coding: utf-8 -*-
"""Factory Boy model factories for integration tests."""

import datetime
import itertools
import json
import os
import random

import factory
import factory.alchemy
import factory.fuzzy
import faker
from factory.alchemy import SQLAlchemyModelFactory
from flask import current_app
from flask_security import hash_password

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
    Screenshot,
    Service,
    User,
    Version,
)
from tests.helpers import create_icon, create_image, create_spk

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
