# -*- coding: utf-8 -*-
"""Pure package-browsing rules: architecture filter selection and detail
version/build filtering. No Flask/DB/FS imports."""

from .catalog import group_builds_per_dsm
from .shared_kernel import translate_arch_from_syno


def resolve_arch_filter(query_param, cookie, is_known_arch):
    """Resolve the requested frontend architecture filter.

    Returns ``(selected_arch, clear_cookie)``. An explicit query parameter wins
    over the cookie; an unknown query value raises :exc:`ValueError` (the
    adapter maps it to 404), while an invalid remembered cookie is ignored.
    """
    if query_param is not None:
        if query_param in ("", "all"):
            return None, True
        canonical = translate_arch_from_syno(query_param)
        if not is_known_arch(canonical):
            raise ValueError(f"Unknown architecture: {query_param}")
        return canonical, False
    if cookie and cookie not in ("", "all"):
        canonical = translate_arch_from_syno(cookie)
        if is_known_arch(canonical):
            return canonical, False
    return None, False


def _build_matches(build, wanted):
    return any(arch.code in wanted for arch in build.architectures)


def filter_package_versions(versions, selected_arch):
    """Filter a package's versions/builds for a selected architecture.

    Returns ``(display_versions, version_build_groups, header_version)``. When
    unfiltered, ``display_versions`` and ``version_build_groups`` are ``None``
    and ``header_version`` is the newest version. When filtered, only versions
    with a build for ``selected_arch`` (or ``noarch``) are kept, their groups
    contain only matching builds, and ``header_version`` is ``None`` if nothing
    matches.
    """
    versions = list(versions)
    if selected_arch is None:
        return None, None, versions[-1] if versions else None
    wanted = {selected_arch, "noarch"}
    display_versions = [
        version
        for version in versions
        if any(_build_matches(build, wanted) for build in version.builds)
    ]
    version_build_groups = {
        version.id: group_builds_per_dsm(
            [build for build in version.builds if _build_matches(build, wanted)]
        )
        for version in display_versions
    }
    header_version = display_versions[-1] if display_versions else None
    return display_versions, version_build_groups, header_version
