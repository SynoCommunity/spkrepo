# -*- coding: utf-8 -*-
"""Pure admin dashboard chart shaping. Query data is supplied by adapters."""

CHART_PALETTE = [
    "rgba(91,155,213,0.8)",
    "rgba(230,126,34,0.8)",
    "rgba(46,204,113,0.8)",
    "rgba(155,89,182,0.8)",
    "rgba(231,76,60,0.8)",
    "rgba(52,152,219,0.8)",
    "rgba(26,188,156,0.8)",
    "rgba(241,196,15,0.8)",
    "rgba(149,165,166,0.8)",
    "rgba(44,62,80,0.8)",
    "rgba(231,76,60,0.6)",
    "rgba(52,152,219,0.6)",
    "rgba(46,204,113,0.6)",
    "rgba(155,89,182,0.6)",
    "rgba(241,196,15,0.6)",
    "rgba(230,126,34,0.6)",
]


def shape_package_chart(package_names, rows, palette=CHART_PALETTE):
    """Shape the stacked package-download chart for one time window.

    :param package_names: top packages in leaderboard order (x-axis labels)
    :param rows: iterable of ``(package_name, version_label, count)``
    :param palette: colours cycled per sorted version label
    :returns: dict with ``packages``, sorted ``versions``, aligned
        ``segments`` and ``colors``
    """
    package_names = list(package_names)
    rows = list(rows)
    versions = sorted({version for _, version, _ in rows})
    colors = {
        version: palette[i % len(palette)] for i, version in enumerate(versions)
    }
    data = {version: [0] * len(package_names) for version in versions}
    name_index = {name: index for index, name in enumerate(package_names)}
    for name, version, count in rows:
        data[version][name_index[name]] = int(count)
    return {
        "packages": package_names,
        "versions": versions,
        "segments": [data[version] for version in versions],
        "colors": [colors[version] for version in versions],
    }
