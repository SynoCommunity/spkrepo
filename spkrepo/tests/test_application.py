# -*- coding: utf-8 -*-
"""Cheap use-case units for spkrepo.application — no app, DB, or network."""

import json

from spkrepo.application.activation import plan_activation
from spkrepo.application.charts import CHART_PALETTE, shape_package_chart
from spkrepo.application.ingest import LogSourceError, ingest_download_logs
from spkrepo.application.signing import plan_sign, plan_unsign


class TestPlanActivation:
    def test_empty(self):
        assert plan_activation([], True) == {
            "to_activate": [],
            "not_signed": [],
            "to_upload": [],
        }

    def test_signed_local_queues_upload(self):
        b = {"id": 1, "label": "b", "signed": True, "storage": "local"}
        plan = plan_activation([b], True)
        assert plan["to_activate"] == [b]
        assert plan["not_signed"] == []
        assert plan["to_upload"] == [b]

    def test_unsigned_rejected(self):
        b = {"id": 1, "label": "b", "signed": False, "storage": "local"}
        plan = plan_activation([b], True)
        assert plan["to_activate"] == []
        assert plan["not_signed"] == [b]
        assert plan["to_upload"] == []

    def test_remote_skips_upload(self):
        b = {"id": 1, "label": "b", "signed": True, "storage": "remote"}
        assert plan_activation([b], True)["to_upload"] == []

    def test_storage_disabled_skips_upload(self):
        b = {"id": 1, "label": "b", "signed": True, "storage": "local"}
        plan = plan_activation([b], False)
        assert plan["to_activate"] == [b]
        assert plan["to_upload"] == []

    def test_mixed_batch(self):
        ok = {"id": 1, "label": "a", "signed": True, "storage": "local"}
        remote = {"id": 2, "label": "b", "signed": True, "storage": "remote"}
        bad = {"id": 3, "label": "c", "signed": False, "storage": "local"}
        plan = plan_activation([ok, remote, bad], True)
        assert plan["to_activate"] == [ok, remote]
        assert plan["not_signed"] == [bad]
        assert plan["to_upload"] == [ok]

    def test_missing_keys_use_defaults(self):
        # Missing storage -> "local" (uploadable); missing signed -> rejected.
        bare = {"id": 1, "label": "a"}
        assert plan_activation([bare], True)["not_signed"] == [bare]
        no_storage = {"id": 2, "label": "b", "signed": True}
        plan = plan_activation([no_storage], True)
        assert plan["to_activate"] == [no_storage]
        assert plan["to_upload"] == [no_storage]


class _FakeLogSource:
    def __init__(
        self, objects=None, list_error=None, read_errors=None, delete_errors=None
    ):
        self.objects = objects or {}
        self.list_error = list_error
        self.read_errors = read_errors or {}
        self.delete_errors = delete_errors or {}
        self.deleted = []

    def list_keys(self):
        if self.list_error is not None:
            raise LogSourceError(self.list_error)
        return list(self.objects)

    def iter_lines(self, key):
        if key in self.read_errors:
            raise LogSourceError(self.read_errors[key])
        yield from self.objects[key]

    def delete(self, key):
        if key in self.delete_errors:
            raise LogSourceError(self.delete_errors[key])
        self.deleted.append(key)


class _FakeStore:
    def __init__(self, builds=None, arches=None, upsert_error=None, refresh_error=None):
        self.builds = builds or {}
        self.arches = arches or {}
        self.upsert_error = upsert_error
        self.refresh_error = refresh_error
        self.build_lookups = []
        self.arch_lookups = []
        self.upserted = []
        self.refreshed = 0

    def find_build(self, url_path):
        self.build_lookups.append(url_path)
        return self.builds.get(url_path)

    def find_architecture_id(self, arch_code):
        self.arch_lookups.append(arch_code)
        return self.arches.get(arch_code)

    def upsert(self, rows):
        if self.upsert_error is not None:
            raise RuntimeError(self.upsert_error)
        self.upserted.extend(rows)

    def refresh_counts(self):
        if self.refresh_error is not None:
            raise RuntimeError(self.refresh_error)
        self.refreshed += 1


def _line(url, **overrides):
    record = {
        "url": url,
        "arch": "88f6281",
        "build": "1594",
        "response_status": 200,
        "timestamp": "2026-06-14T10:53:08",
    }
    record.update(overrides)
    return json.dumps(record).encode()


class TestIngestDownloadLogs:
    def test_ingests_aggregates_deletes_refreshes_and_invalidates(self):
        source = _FakeLogSource(
            {
                "logs/a.jsonl": [
                    _line("/pkg/1/a.spk"),
                    _line("/pkg/1/a.spk"),
                    _line("/missing.spk"),
                    _line("/pkg/1/a.spk", arch="", build=""),
                ]
            }
        )
        store = _FakeStore(builds={"pkg/1/a.spk": (10, 20)}, arches={"88f6281": 3})
        invalidated = []

        ingest_download_logs(source, store, lambda: invalidated.append(True))

        assert source.deleted == ["logs/a.jsonl"]
        assert store.refreshed == 1
        assert invalidated == [True]
        by_source = {row["download_source"]: row for row in store.upserted}
        catalog = by_source["catalog"]
        assert catalog["count"] == 2
        assert catalog["build_id"] == 10
        assert catalog["package_id"] == 20
        assert catalog["architecture_id"] == 3
        assert catalog["firmware_build"] == 1594
        assert catalog["date"].isoformat() == "2026-06-14"
        manual = by_source["manual"]
        assert manual["count"] == 1
        assert manual["build_id"] == 10
        assert manual["architecture_id"] is None
        assert manual["firmware_build"] is None
        # Lookups are cached per path/code; the unknown path is skipped.
        assert store.build_lookups == ["pkg/1/a.spk", "missing.spk"]
        assert store.arch_lookups == ["88f6281"]

    def test_empty_bucket_returns_without_side_effects(self):
        source = _FakeLogSource({})
        store = _FakeStore()
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert store.upserted == []
        assert store.refreshed == 0
        assert invalidated == []
        assert source.deleted == []

    def test_list_error_is_swallowed(self):
        source = _FakeLogSource(list_error="denied")
        store = _FakeStore()
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert store.upserted == []
        assert store.refreshed == 0
        assert invalidated == []

    def test_read_error_skips_object_and_continues(self):
        source = _FakeLogSource(
            {
                "logs/bad.jsonl": [_line("/p/1/a.spk")],
                "logs/good.jsonl": [_line("/p/1/a.spk")],
            },
            read_errors={"logs/bad.jsonl": "boom"},
        )
        store = _FakeStore(builds={"p/1/a.spk": (1, 2)}, arches={"88f6281": 3})
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert source.deleted == ["logs/good.jsonl"]
        assert store.upserted[0]["count"] == 1
        assert store.refreshed == 1
        assert invalidated == [True]

    def test_delete_error_is_logged_and_continues(self):
        source = _FakeLogSource(
            {
                "logs/a.jsonl": [_line("/p/1/a.spk")],
                "logs/b.jsonl": [_line("/p/1/a.spk")],
            },
            delete_errors={"logs/a.jsonl": "nope"},
        )
        store = _FakeStore(builds={"p/1/a.spk": (1, 2)}, arches={"88f6281": 3})
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert source.deleted == ["logs/b.jsonl"]
        assert store.upserted[0]["count"] == 2
        assert invalidated == [True]

    def test_upsert_error_aborts_before_delete_refresh_and_cache(self):
        source = _FakeLogSource({"logs/a.jsonl": [_line("/p/1/a.spk")]})
        store = _FakeStore(
            builds={"p/1/a.spk": (1, 2)},
            arches={"88f6281": 3},
            upsert_error="db down",
        )
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert source.deleted == []
        assert store.refreshed == 0
        assert invalidated == []

    def test_refresh_error_still_invalidates_cache(self):
        source = _FakeLogSource({"logs/a.jsonl": [_line("/p/1/a.spk")]})
        store = _FakeStore(
            builds={"p/1/a.spk": (1, 2)},
            arches={"88f6281": 3},
            refresh_error="refresh failed",
        )
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert source.deleted == ["logs/a.jsonl"]
        assert invalidated == [True]

    def test_processed_file_without_downloads_still_deletes_and_refreshes(self):
        source = _FakeLogSource(
            {"logs/none.jsonl": [_line("/p/1/a.spk", response_status=404)]}
        )
        store = _FakeStore()
        invalidated = []
        ingest_download_logs(source, store, lambda: invalidated.append(True))
        assert source.deleted == ["logs/none.jsonl"]
        assert store.upserted == []
        assert store.refreshed == 1
        assert invalidated == [True]


class TestPlanSign:
    def test_categorises_builds(self):
        remote = {
            "label": "remote",
            "storage": "remote",
            "signed": False,
            "has_signature": True,
            "gnupg_configured": True,
        }
        recovered = {
            "label": "recover",
            "storage": "local",
            "signed": False,
            "has_signature": True,
            "gnupg_configured": True,
        }
        already_signed = {
            "label": "signed",
            "storage": "local",
            "signed": True,
            "has_signature": True,
            "gnupg_configured": False,
        }
        missing_gnupg = {
            "label": "missing",
            "storage": "local",
            "signed": False,
            "has_signature": False,
            "gnupg_configured": False,
        }
        to_sign = {
            "label": "sign",
            "storage": "local",
            "signed": False,
            "has_signature": False,
            "gnupg_configured": True,
        }
        plan = plan_sign([remote, recovered, already_signed, missing_gnupg, to_sign])
        assert plan == {
            "not_local": [remote],
            "recovered": [recovered],
            "already_signed": [already_signed],
            "missing_gnupg": [missing_gnupg],
            "to_sign": [to_sign],
        }


class TestPlanUnsign:
    def test_categorises_builds(self):
        remote = {
            "label": "remote",
            "storage": "remote",
            "active": False,
            "has_signature": True,
        }
        active = {
            "label": "active",
            "storage": "local",
            "active": True,
            "has_signature": True,
        }
        not_signed = {
            "label": "unsigned",
            "storage": "local",
            "active": False,
            "has_signature": False,
        }
        to_unsign = {
            "label": "signed",
            "storage": "local",
            "active": False,
            "has_signature": True,
        }
        plan = plan_unsign([remote, active, not_signed, to_unsign])
        assert plan == {
            "not_local": [remote],
            "active_skipped": [active],
            "not_signed": [not_signed],
            "to_unsign": [to_unsign],
        }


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
