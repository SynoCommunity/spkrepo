# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.application.charts."""

from spkrepo.application.charts import CHART_PALETTE, shape_package_chart


class TestShapePackageChart:
    def test_shapes_segments_colors_and_sorts_versions(self):
        rows = [
            ("pkg_a", "2.0", 5),
            ("pkg_b", "1.0", 3),
            ("pkg_a", "1.0", 4),
        ]
        chart = shape_package_chart(
            ["pkg_b", "pkg_a"], rows, palette=["red", "blue", "green"]
        )
        assert chart == {
            "packages": ["pkg_b", "pkg_a"],
            "versions": ["1.0", "2.0"],
            "segments": [[3, 4], [0, 5]],
            "colors": ["red", "blue"],
        }

    def test_palette_cycles_and_empty_rows(self):
        chart = shape_package_chart(
            ["p"],
            [("p", "1", 1), ("p", "2", 2), ("p", "3", "3")],
            palette=["a", "b"],
        )
        assert chart["versions"] == ["1", "2", "3"]
        assert chart["colors"] == ["a", "b", "a"]
        assert chart["segments"] == [[1], [2], [3]]
        assert shape_package_chart(["p"], []) == {
            "packages": ["p"],
            "versions": [],
            "segments": [],
            "colors": [],
        }
        assert shape_package_chart(["p"], [("p", "1", 1)])["colors"] == [
            CHART_PALETTE[0]
        ]
