# -*- coding: utf-8 -*-
"""SQLAlchemy repository/persistence adapter for the SPK upload use case."""

import os

from sqlalchemy.exc import IntegrityError

from ..application.upload import UploadConflictError
from ..domain.shared_kernel import map_descriptions, map_displaynames
from ..models import (
    Build,
    BuildDescription,
    BuildManifest,
    DisplayName,
    Icon,
    Package,
    Version,
)
from .persistence import assign_build_flags, assign_version_common_fields
from .repositories import (
    resolve_architectures,
    resolve_description_languages,
    resolve_displayname_languages,
    resolve_firmware,
)


class SqlAlchemyUploadStore:
    """Session-backed implementation of the upload use-case store port."""

    def __init__(self, session):
        self._session = session

    def resolve_architectures(self, arch_string):
        return resolve_architectures(self._session, arch_string)

    def resolve_firmware(self, value, allow_none=False):
        return resolve_firmware(self._session, value, allow_none=allow_none)

    def find_package(self, name):
        return Package.find(name)

    def new_package(self, name, actor):
        return Package(name=name, author=actor)

    def new_version(self, package, version_number):
        return Version(package=package, upstream_version="", version=version_number)

    def apply_version_common_fields(self, version, spk):
        assign_version_common_fields(version, spk)

    def attach_displaynames(self, version, spk):
        with self._session.no_autoflush:
            displaynames = resolve_displayname_languages(spk.info)
            raw_names = map_displaynames(spk.info)
            for code, language in displaynames.items():
                version.displaynames[language.code] = DisplayName(
                    language=language, displayname=raw_names[code]
                )

    def attach_version_icons(self, version, spk):
        for size in spk.icons:
            version.icons[size] = Icon(
                path=os.path.join(
                    version.package.name,
                    str(version.version),
                    f"icon_{size}.png",
                ),
                size=size,
            )

    def existing_build_snapshots(self, version):
        return [
            {
                "archs": {a.code for a in build.architectures},
                "min": build.firmware_min.build,
                "max": (
                    build.firmware_max.build
                    if build.firmware_max
                    else build.firmware_min.build
                ),
            }
            for build in version.builds
        ]

    def create_build(
        self,
        *,
        version,
        architectures,
        firmware_min,
        firmware_max,
        publisher,
        path,
        spk,
    ):
        build = Build(
            version=version,
            architectures=architectures,
            firmware_min=firmware_min,
            firmware_max=firmware_max,
            publisher=publisher,
            path=path,
            checksum=spk.info.get("checksum"),
            changelog=spk.info.get("changelog"),
        )
        assign_build_flags(build, spk)

        with self._session.no_autoflush:
            desc_langs = resolve_description_languages(spk.info)
            raw_desc = map_descriptions(spk.info)
            for code, language in desc_langs.items():
                build.descriptions[language.code] = BuildDescription(
                    language=language, description=raw_desc[code]
                )

        build.buildmanifest = BuildManifest(
            dependencies=spk.info.get("install_dep_packages"),
            conf_dependencies=spk.conf_dependencies,
            conflicts=spk.info.get("install_conflict_packages"),
            conf_conflicts=spk.conf_conflicts,
            conf_privilege=spk.conf_privilege,
            conf_resource=spk.conf_resource,
        )
        return build

    def commit(self, build):
        self._session.add(build)
        try:
            self._session.commit()
        except IntegrityError as exc:
            self._session.rollback()
            package_name = build.version.package.name
            if "version_package_id_version_key" in str(exc):
                message = (
                    f"Version {build.version.version_string} already exists"
                    f" for {package_name}"
                )
            elif "package_name_key" in str(exc):
                message = f"Package {package_name} was created by another request"
            else:
                message = "Database constraint violation"
            raise UploadConflictError(message) from exc
