# -*- coding: utf-8 -*-
"""Shared integration-test helpers for building SPKs, images, and flows."""

import base64
import hashlib
import io
import json
import subprocess
import tarfile
from configparser import ConfigParser
from unittest.mock import patch

from flask import g, url_for

from spkrepo.domain.shared_kernel import translate_arch_to_syno
from spkrepo.ext import db
from spkrepo.models import Build


def get_only_build():
    """Return the single Build row expected to exist after a test upload."""
    return db.session.execute(db.select(Build)).unique().scalars().one()


def authorization_header(user):
    auth_str = user.api_key + ":"
    encoded_auth = base64.b64encode(auth_str.encode("utf-8")).decode("ascii")
    return {"Authorization": "Basic " + encoded_auth}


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
