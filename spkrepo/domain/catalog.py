# -*- coding: utf-8 -*-
"""Pure catalog domain: compat predicate, quick-install flags, entry shaping.

All URL generation stays in the Flask adapter; this module takes
pre-resolved link/thumbnail/snapshot strings.
"""

from collections.abc import Iterable

from .shared_kernel import translate_arch_from_syno


def firmware_in_range(build: int, min_build: int, max_build: int | None) -> bool:
    """True if device fw ``build`` is served by [min, max] (None = unbounded)."""
    if build < min_build:
        return False
    if max_build is not None and build > max_build:
        return False
    return True


def parse_catalog_query(values, is_valid_language, is_valid_arch, major_for_build):
    """Validate and normalise catalog request ``values``.

    Required keys are ``build``, ``arch`` and ``language``; optional ``major``
    and ``package_update_channel``. ``major_for_build(build)`` resolves the
    DSM/SRM major from the firmware table when ``major`` is omitted and returns
    None if unknown. Beta channel requests are honoured only for DSM < 7.

    :returns: ``(arch, build, major, language, beta)`` with canonical arch
    :raises ValueError: if any supplied value is missing or invalid
    """
    for key in ("build", "arch", "language"):
        if key not in values:
            raise ValueError(f"Missing catalog parameter: {key}")
    language = values["language"]
    if not is_valid_language(language):
        raise ValueError("Invalid language")
    arch = translate_arch_from_syno(values["arch"])
    if not is_valid_arch(arch):
        raise ValueError("Invalid architecture")
    try:
        build = int(values["build"])
    except (TypeError, ValueError):
        raise ValueError("Invalid build")
    beta = build < 40000 and values.get("package_update_channel") == "beta"
    if "major" in values:
        try:
            major = int(values["major"])
        except (TypeError, ValueError):
            raise ValueError("Invalid major")
    else:
        major = major_for_build(build)
        if major is None:
            raise ValueError("Unknown firmware")
    return arch, build, major, language, beta


def catalog_envelope(packages, build, keyrings=()):
    """Shape the catalog response for a firmware ``build``.

    DSM < 5.1 (build < 5004) gets the bare package list. DSM 5.1+ gets
    ``{"packages": packages}``; DSM 6 (build < 40000) also carries
    ``"keyrings"`` (exported by the adapter), DSM 7+ omits it.
    """
    if build < 5004:
        return packages
    result = {"packages": packages}
    if build < 40000:
        result["keyrings"] = list(keyrings)
    return result


def derive_quick_flags(
    license_text: str | None,
    install_wizard: bool | None,
    upgrade_wizard: bool | None,
    startable: bool | None,
) -> tuple[bool, bool, bool]:
    """Derive (qinst, qupgrade, qstart) exactly as DSM clients expect.

    Quiet install/upgrade require no license and no wizard; ``startable``
    uses ``is not False`` so an unset (None) flag still allows start.
    """
    qinst = license_text is None and install_wizard is False
    qupgrade = license_text is None and upgrade_wizard is False
    qstart = license_text is None and install_wizard is False and startable is not False
    return qinst, qupgrade, qstart


def set_if_truthy(entry: dict, key: str, value: object) -> None:
    """Set entry[key] = value only if truthy (pure helper)."""
    if value:
        entry[key] = value


def _firmware_sort_key(version: str) -> tuple:
    """Sort key for '7.2' style versions: numeric parts numerically.

    Plain string sort would order '7.10' before '7.2'; int() parts fix that.
    """
    return tuple(int(p) if p.isdigit() else p for p in version.split("."))


def group_builds_per_dsm(builds: Iterable) -> dict:
    """Group builds by DSM/SRM major version, newest-first.

    Duck-typed on ``build.firmware_min.version`` so ORM and fakes both work.
    Single owner (was ``models.group_builds_per_dsm``); models re-exports.
    """
    groups: dict = {}
    for build in builds:
        major = build.firmware_min.version.split(".")[0]
        groups.setdefault(major, []).append(build)
    for grouped in groups.values():
        grouped.sort(
            key=lambda b: _firmware_sort_key(b.firmware_min.version), reverse=True
        )
    return dict(
        sorted(
            groups.items(),
            key=lambda item: int(item[0]) if item[0].isdigit() else item[0],
            reverse=True,
        )
    )


def build_entry_data(
    *,
    package_name: str,
    version_string: str,
    displayname: str,
    description: str,
    link: str,
    thumbnails: list[str],
    snapshots: list[str],
    license_text: str | None,
    install_wizard: bool | None,
    upgrade_wizard: bool | None,
    startable: bool | None,
    dependencies: str | None,
    conflicts: str | None,
    download_count: int,
    recent_download_count: int,
    report_url: str | None = None,
    changelog: str | None = None,
    distributor: str | None = None,
    distributor_url: str | None = None,
    maintainer: str | None = None,
    maintainer_url: str | None = None,
    md5: str | None = None,
    size: int | None = None,
    retina_url: str | None = None,
) -> dict:
    """Build one catalog entry dict from plain values (no ORM/Flask)."""
    qinst, qupgrade, qstart = derive_quick_flags(
        license_text, install_wizard, upgrade_wizard, startable
    )
    entry: dict = {
        "package": package_name,
        "version": version_string,
        "dname": displayname,
        "desc": description,
        "link": link,
        "thumbnail": thumbnails,
        "qinst": qinst,
        "qupgrade": qupgrade,
        "qstart": qstart,
        "deppkgs": dependencies,
        "conflictpkgs": conflicts,
        "download_count": download_count,
        "recent_download_count": recent_download_count,
        "snapshot": snapshots,
    }
    if report_url:
        entry["report_url"] = report_url
        entry["beta"] = True
    set_if_truthy(entry, "changelog", changelog)
    set_if_truthy(entry, "distributor", distributor)
    set_if_truthy(entry, "distributor_url", distributor_url)
    set_if_truthy(entry, "maintainer", maintainer)
    set_if_truthy(entry, "maintainer_url", maintainer_url)
    set_if_truthy(entry, "md5", md5)
    set_if_truthy(entry, "size", size)
    if retina_url:
        entry["thumbnail_retina"] = [retina_url, retina_url]
    if startable is not None:
        entry["startable"] = "yes" if startable else "no"
    return entry
