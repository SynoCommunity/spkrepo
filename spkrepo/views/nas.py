# -*- coding: utf-8 -*-
"""Device catalog adapter for DSM/SRM ``package_update`` clients.

SQL read queries live in :mod:`spkrepo.adapters.catalog_repository`; response
shaping delegates to :mod:`spkrepo.domain.catalog`.
"""

import gnupg
from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    json,
    redirect,
    request,
    send_from_directory,
    url_for,
)

from ..adapters.catalog_repository import architecture_exists
from ..adapters.catalog_repository import (
    catalog_major_for_build as _catalog_major_for_build,
)
from ..adapters.catalog_repository import language_exists, load_catalog_builds
from ..domain.catalog import catalog_envelope, parse_catalog_query
from ..ext import cache

nas = Blueprint("nas", __name__)


@cache.memoize(timeout=600)
def is_valid_arch(arch):
    """Return True if arch is a known Architecture code."""
    return architecture_exists(arch)


@cache.memoize(timeout=600)
def is_valid_language(language):
    """Return True if language is a known Language code."""
    return language_exists(language)


@cache.memoize(timeout=1800)
def get_catalog(arch, build, major, language, beta):
    """Build the package catalog for one (arch, build, major, language,
    beta) combination.

    Returns a list of package dicts for DSM < 5.1, or a dict with
    "packages" (and "keyrings" for DSM 6 only) otherwise. Memoized for
    30 minutes; clear_catalog_cache() invalidates all entries when build,
    version, or download-count data changes.
    """
    latest_builds, counts_by_package = load_catalog_builds(arch, build, major, beta)

    # Construct response with "packages"
    packages = [
        build_package_entry(b, language, arch, build, counts_by_package)
        for b in latest_builds
    ]

    keyrings = []
    if (
        5004 <= build < 40000 and current_app.config["GNUPG_PATH"] is not None
    ):  # pragma: no cover
        gpg = gnupg.GPG(gnupghome=current_app.config["GNUPG_PATH"])
        keyrings.append(
            gpg.export_keys(current_app.config["GNUPG_FINGERPRINT"]).strip()
        )
    return catalog_envelope(packages, build, keyrings)


def build_package_entry(b, language, arch, build, counts_by_package):
    """Build one package's catalog dict entry from a Build, in the shape
    expected by DSM/SRM package_update clients.

    Flask adapter: resolves URLs/ORM objects, then delegates pure shaping to
    :func:`spkrepo.domain.catalog.build_entry_data`.
    """
    from ..domain.catalog import build_entry_data

    counts = counts_by_package.get(b.version.package_id)
    link = url_for(
        ".data",
        path=b.path,
        arch=arch,
        build=build,
        _external=True,
    )
    thumbnails = [
        url_for(".data", path=icon.path, _external=True)
        for icon in b.version.icons.values()
    ]
    snapshots = (
        [
            url_for(".data", path=screenshot.path, _external=True)
            for screenshot in b.version.package.screenshots
        ]
        if b.version.package.screenshots
        else []
    )
    retina_icon = b.version.icons.get("256")
    retina_url = (
        url_for(".data", path=retina_icon.path, _external=True) if retina_icon else None
    )
    return build_entry_data(
        package_name=b.version.package.name,
        version_string=b.version.version_string,
        displayname=b.version.displaynames.get(
            language, b.version.displaynames["enu"]
        ).displayname,
        description=b.descriptions.get(language, b.descriptions["enu"]).description,
        link=link,
        thumbnails=thumbnails,
        snapshots=snapshots,
        license_text=b.version.license,
        install_wizard=b.install_wizard,
        upgrade_wizard=b.upgrade_wizard,
        startable=b.startable,
        dependencies=b.buildmanifest.dependencies if b.buildmanifest else None,
        conflicts=b.buildmanifest.conflicts if b.buildmanifest else None,
        download_count=counts.download_count if counts else 0,
        recent_download_count=counts.recent_download_count if counts else 0,
        report_url=b.version.report_url,
        changelog=b.changelog,
        distributor=b.version.distributor,
        distributor_url=b.version.distributor_url,
        maintainer=b.version.maintainer,
        maintainer_url=b.version.maintainer_url,
        md5=b.md5,
        size=b.size,
        retina_url=retina_url,
    )


def clear_catalog_cache():
    """Invalidate all memoized NAS catalog cache entries.

    Called by admin actions and background tasks whenever build metadata
    or activation state changes, so Synology devices see fresh data
    without waiting for the memoize timeout to expire.
    """
    cache.delete_memoized(get_catalog)


@nas.route("/", methods=["POST", "GET"])
def catalog():
    """Return the package catalog for a DSM/SRM device.

    This is the endpoint DSM/SRM devices poll to discover packages
    available for their architecture, firmware, and language. The
    response shape depends on the ``build`` firmware number: builds
    below ``5004`` get a bare list, builds from ``5004`` up to (but not
    including) ``40000`` (DSM 6) additionally get a ``keyrings`` entry,
    and DSM 7+ builds (``40000`` and above) get ``packages`` only.

    :query build: the device's firmware build number (required)
    :query arch: the device's CPU architecture code, as reported by
        DSM/SRM (required)
    :query language: the device's language code, e.g. ``enu`` (required)
    :query major: the DSM/SRM major version; inferred from ``build``
        against known firmware if omitted
    :query package_update_channel: set to ``beta`` to include beta
        packages (DSM < 7 only; ignored otherwise)

    **Example response** (DSM 7+):

    .. sourcecode:: http

        HTTP/1.1 200 OK
        Content-Type: application/json

        {
            "packages": [
                {
                    "package": "git",
                    "version": "2.1.2-4",
                    "dname": "Git",
                    "desc": "Distributed version control system.",
                    "link": "https://example.com/.../git.v4.f64570%5Bx86_64%5D.spk",
                    "thumbnail": ["https://example.com/nas/git/4/icon_72.png"],
                    "qinst": true,
                    "qupgrade": true,
                    "qstart": false,
                    "download_count": 1024,
                    "recent_download_count": 87
                }
            ]
        }

    :statuscode 200: catalog returned
    :statuscode 400: a required parameter is missing and the client did
        not request an HTML response (browsers are redirected instead)
    :statuscode 422: ``language``, ``arch``, or ``build`` is invalid
    """
    if (
        "build" not in request.values
        or "arch" not in request.values
        or "language" not in request.values
    ):
        if request.accept_mimetypes.accept_html:
            return redirect(url_for("frontend.packages"))
        abort(400)

    try:
        arch, build, major, language, beta = parse_catalog_query(
            request.values,
            is_valid_language,
            is_valid_arch,
            _catalog_major_for_build,
        )
    except ValueError:
        abort(422)

    result = get_catalog(arch, build, major, language, beta)
    return Response(json.dumps(result), mimetype="application/json")


@nas.route("/<path:path>")
def data(path):
    """Serve a file (SPK, icon, or screenshot) from local storage.

    :param path: relative file path under DATA_PATH, as returned by the
        catalog's ``link``/``thumbnail``/``snapshot`` URLs
    :statuscode 200: file returned
    :statuscode 404: no file exists at the given path
    """
    return send_from_directory(current_app.config["DATA_PATH"], path)
