# -*- coding: utf-8 -*-
"""Local filesystem persistence adapter for the SPK upload use case."""

import os
import shutil


def _cleanup_on_failure(
    data_path, package_name, version_number, build_path, create_package, create_version
):
    """Remove partially saved files after a failed SPK save."""
    if create_package:
        shutil.rmtree(os.path.join(data_path, package_name), ignore_errors=True)
    elif create_version:
        shutil.rmtree(
            os.path.join(data_path, package_name, str(version_number)),
            ignore_errors=True,
        )
    else:
        try:
            os.remove(os.path.join(data_path, build_path))
        except OSError:
            pass


class LocalUploadFiles:
    """Filesystem implementation of the upload use-case files port."""

    def __init__(self, data_path):
        self._data_path = data_path

    def save_build(self, build, spk, *, create_package, create_version):
        package_name = build.version.package.name
        version_number = build.version.version
        try:
            if create_package:
                os.makedirs(os.path.join(self._data_path, package_name), exist_ok=True)
            if create_version:
                os.makedirs(
                    os.path.join(self._data_path, package_name, str(version_number)),
                    exist_ok=True,
                )
                for size, icon in build.version.icons.items():
                    icon.save(spk.icons[size])
            build.save(spk.stream)
            md5 = build.calculate_md5()
            size = build.calculate_size()
        except Exception:
            _cleanup_on_failure(
                self._data_path,
                package_name,
                version_number,
                build.path,
                create_package,
                create_version,
            )
            raise
        return md5, size
