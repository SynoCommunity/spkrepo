# -*- coding: utf-8 -*-
"""Cheap use-case units for spkrepo.application — no app, DB, or network."""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from spkrepo.application.activation import plan_activation
from spkrepo.application.charts import CHART_PALETTE, shape_package_chart
from spkrepo.application.ingest import LogSourceError, ingest_download_logs
from spkrepo.application.signing import plan_sign, plan_unsign
from spkrepo.application.tasks import (
    TaskOutcome,
    rehome_from_storage,
    resync_build_file,
    resync_build_metadata,
    upload_to_storage,
)
from spkrepo.application.upload import (
    UploadConflictError,
    UploadPermissionError,
    UploadResult,
    UploadSigningError,
    UploadStorageError,
    UploadValidationError,
    create_upload,
)
from spkrepo.exceptions import SPKSignError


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


def _build(build_id, path, **attrs):
    defaults = {
        "id": build_id,
        "path": path,
        "storage": "local",
        "signed": False,
        "md5": None,
        "size": None,
    }
    defaults.update(attrs)
    return SimpleNamespace(**defaults)


class _FakeSPK:
    def __init__(self, info, license=None, md5="digest"):
        self.info = info
        self.license = license
        self._md5 = md5
        self.calculate_md5_calls = 0

    def calculate_md5(self):
        self.calculate_md5_calls += 1
        return self._md5


class _FakeTaskStore:
    def __init__(
        self,
        builds=None,
        siblings=None,
        errors=None,
    ):
        self.builds = builds or {}
        self._siblings = siblings or {}
        self.errors = errors or {}
        self.commits = 0
        self.rollbacks = 0
        self.applied_sidecars = []
        self.applied_spks = []

    def _raise(self, operation):
        exc = self.errors.get(operation)
        if exc is not None:
            raise exc

    def get_build(self, build_id):
        self._raise("get_build")
        return self.builds.get(build_id)

    def siblings(self, build):
        self._raise("siblings")
        return self._siblings.get(build.id, [])

    def apply_sidecar(self, build, sidecar):
        self._raise("apply_sidecar")
        self.applied_sidecars.append((build, sidecar))

    def apply_spk_metadata(self, build, spk, md5):
        self._raise("apply_spk_metadata")
        self.applied_spks.append((build, spk, md5))

    def commit(self):
        self._raise("commit")
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class _FakeTaskFiles:
    def __init__(
        self,
        sidecars=None,
        spks=None,
        existing_spks=None,
        md5="digest",
        size=42,
        upload_sidecar=None,
        errors=None,
    ):
        self.sidecars = sidecars or {}
        self.spks = spks or {}
        self.existing_spks = set(
            existing_spks if existing_spks is not None else self.spks
        )
        self.md5 = md5
        self.size = size
        self.upload_sidecar = upload_sidecar or {
            "calculated": {"md5": "uploaded-md5", "size": 99},
            "derived": {},
            "info": {},
        }
        self.errors = errors or {}
        self.opened_spks = []
        self.read_sidecars = []
        self.md5_calls = []
        self.size_calls = []
        self.written = []
        self.removed_sidecars = []
        self.removed_spks = []

    def _raise(self, operation):
        exc = self.errors.get(operation)
        if exc is not None:
            raise exc

    def local_path(self, path):
        return f"/data/{path}"

    def sidecar_exists(self, path):
        return path in self.sidecars

    def read_sidecar(self, path):
        self._raise("read_sidecar")
        self.read_sidecars.append(path)
        return self.sidecars[path]

    def spk_exists(self, path):
        return path in self.existing_spks

    @contextmanager
    def open_spk(self, path):
        self._raise("open_spk")
        self.opened_spks.append(path)
        yield self.spks[path]

    def spk_md5(self, path):
        self._raise("spk_md5")
        self.md5_calls.append(path)
        return self.md5

    def spk_size(self, path):
        self._raise("spk_size")
        self.size_calls.append(path)
        return self.size

    def write_upload_sidecar(self, path, object_key):
        self._raise("write_upload_sidecar")
        self.written.append((path, object_key))
        self.sidecars[path] = self.upload_sidecar
        return self.upload_sidecar

    def remove_sidecar(self, path):
        self._raise("remove_sidecar")
        self.sidecars.pop(path, None)
        self.removed_sidecars.append(path)

    def remove_spk(self, path):
        self._raise("remove_spk")
        self.existing_spks.discard(path)
        self.removed_spks.append(path)


class _FakeStorage:
    def __init__(self, upload_result=True, download_result=True, errors=None):
        self.upload_result = upload_result
        self.download_result = download_result
        self.errors = errors or {}
        self.uploads = []
        self.downloads = []
        self.deletes = []

    def _raise(self, operation):
        exc = self.errors.get(operation)
        if exc is not None:
            raise exc

    def upload(self, local_path, object_key):
        self._raise("upload")
        self.uploads.append((local_path, object_key))
        return self.upload_result

    def download(self, object_key, local_path):
        self._raise("download")
        self.downloads.append((object_key, local_path))
        return self.download_result

    def delete(self, object_key):
        self._raise("delete")
        self.deletes.append(object_key)


class _FakeCdn:
    def __init__(self):
        self.purges = []

    def purge_cdn(self, url_path):
        self.purges.append(url_path)


class _FakeCache:
    def __init__(self):
        self.packages = 0
        self.catalog = 0

    def invalidate_packages(self):
        self.packages += 1

    def invalidate_catalog(self):
        self.catalog += 1


class TestTaskOutcome:
    def test_to_dict_includes_only_populated_optionals(self):
        assert TaskOutcome("ok", 1, "build").to_dict() == {
            "status": "ok",
            "build_id": 1,
            "label": "build",
        }
        assert TaskOutcome(
            "error", 2, "other", type="upload", error="failed"
        ).to_dict() == {
            "status": "error",
            "build_id": 2,
            "label": "other",
            "type": "upload",
            "error": "failed",
        }


class TestResyncBuildMetadataUseCase:
    @pytest.mark.parametrize("build", [None, _build(1, None)])
    def test_skipped_without_build_or_path(self, build):
        store = _FakeTaskStore(builds={1: build} if build else {})
        cache = _FakeCache()
        result = resync_build_metadata(
            1, "label", store=store, files=_FakeTaskFiles(), cache=cache
        )
        assert result == TaskOutcome("skipped", 1, "label")
        assert store.commits == 0
        assert cache.packages == 0 and cache.catalog == 0

    def test_sidecar_path_applies_metadata_and_commits(self):
        build = _build(1, "pkg/a.spk")
        sidecar = {"info": {}, "derived": {}, "calculated": {}}
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(sidecars={"pkg/a.spk": sidecar})
        cache = _FakeCache()

        result = resync_build_metadata(
            1, "label", store=store, files=files, cache=cache
        )

        assert result == TaskOutcome("ok", 1, "label")
        assert store.applied_sidecars == [(build, sidecar)]
        assert store.applied_spks == []
        assert store.commits == 1
        assert cache.packages == 1 and cache.catalog == 1
        assert files.opened_spks == []

    def test_spk_path_compares_siblings_and_applies_md5(self):
        same_info = {"version": "1.0.0-1", "displayname": "Same"}
        build = _build(1, "pkg/a.spk")
        own_spk = _FakeSPK(same_info, md5="own-md5")
        sidecar_info = {"info": same_info, "derived": {"license": None}}
        spk_objects = {
            "pkg/a.spk": own_spk,
            "pkg/spk.spk": _FakeSPK(same_info),
        }
        files = _FakeTaskFiles(
            sidecars={"pkg/side.spk": sidecar_info},
            spks=spk_objects,
            existing_spks=set(spk_objects),
        )
        siblings = [
            _build(1, "pkg/a.spk"),  # self: ignored
            _build(2, "pkg/side.spk"),
            _build(3, "pkg/spk.spk"),
            _build(4, "pkg/missing.spk"),
            _build(5, None),
        ]
        store = _FakeTaskStore(builds={1: build}, siblings={1: siblings})
        cache = _FakeCache()

        result = resync_build_metadata(
            1, "label", store=store, files=files, cache=cache
        )

        assert result == TaskOutcome("ok", 1, "label")
        assert files.opened_spks == ["pkg/a.spk", "pkg/spk.spk"]
        assert own_spk.calculate_md5_calls == 1
        assert store.applied_spks == [(build, own_spk, "own-md5")]
        assert store.commits == 1
        assert cache.packages == 1 and cache.catalog == 1

    def test_spk_metadata_mismatch_aborts_and_rolls_back(self):
        info = {"version": "1.0.0-1", "displayname": "Same"}
        other = {"version": "1.0.0-1", "displayname": "Different"}
        build = _build(1, "pkg/a.spk")
        spks = {
            "pkg/a.spk": _FakeSPK(info),
            "pkg/other.spk": _FakeSPK(other),
        }
        files = _FakeTaskFiles(spks=spks, existing_spks=set(spks))
        store = _FakeTaskStore(
            builds={1: build}, siblings={1: [_build(2, "pkg/other.spk")]}
        )
        cache = _FakeCache()

        result = resync_build_metadata(
            1, "label", store=store, files=files, cache=cache
        )

        assert result.status == "error"
        assert "mismatch" in result.error
        assert "a.spk" in result.error and "other.spk" in result.error
        assert store.rollbacks == 1
        assert store.commits == 0
        assert store.applied_spks == []
        assert cache.packages == 0 and cache.catalog == 0

    @pytest.mark.parametrize("exc", [ValueError("bad data"), FileNotFoundError("gone")])
    def test_expected_errors_return_error_and_roll_back(self, exc):
        build = _build(1, "pkg/a.spk")
        store = _FakeTaskStore(builds={1: build}, errors={"apply_sidecar": exc})
        files = _FakeTaskFiles(sidecars={"pkg/a.spk": {}})
        cache = _FakeCache()

        result = resync_build_metadata(
            1, "label", store=store, files=files, cache=cache
        )

        assert result.status == "error"
        assert result.error == str(exc)
        assert store.rollbacks == 1
        assert store.commits == 0
        assert cache.packages == 0 and cache.catalog == 0

    def test_unexpected_error_rolls_back_and_propagates_for_retry(self):
        build = _build(1, "pkg/a.spk")
        store = _FakeTaskStore(
            builds={1: build}, errors={"commit": RuntimeError("db down")}
        )
        files = _FakeTaskFiles(sidecars={"pkg/a.spk": {}})
        cache = _FakeCache()

        with pytest.raises(RuntimeError, match="db down"):
            resync_build_metadata(1, "label", store=store, files=files, cache=cache)

        assert store.rollbacks == 1
        assert cache.packages == 0 and cache.catalog == 0


class TestResyncBuildFileUseCase:
    @pytest.mark.parametrize("build", [None, _build(1, None)])
    def test_skipped_without_build_or_path(self, build):
        store = _FakeTaskStore(builds={1: build} if build else {})
        result = resync_build_file(
            1, "label", store=store, files=_FakeTaskFiles(), cache=_FakeCache()
        )
        assert result == TaskOutcome("skipped", 1, "label")
        assert store.commits == 0

    @pytest.mark.parametrize("use_sidecar", [True, False])
    def test_success_from_sidecar_or_local_file(self, use_sidecar):
        build = _build(1, "pkg/a.spk")
        sidecars = (
            {"pkg/a.spk": {"calculated": {"md5": "side-md5", "size": 7}}}
            if use_sidecar
            else {}
        )
        files = _FakeTaskFiles(
            sidecars=sidecars, md5="file-md5", size=8, existing_spks={"pkg/a.spk"}
        )
        store = _FakeTaskStore(builds={1: build})
        cache = _FakeCache()

        result = resync_build_file(1, "label", store=store, files=files, cache=cache)

        assert result == TaskOutcome("ok", 1, "label")
        assert (build.md5, build.size) == (
            ("side-md5", 7) if use_sidecar else ("file-md5", 8)
        )
        assert store.commits == 1
        assert cache.packages == 1 and cache.catalog == 1

    @pytest.mark.parametrize("exc", [ValueError("bad size"), FileNotFoundError("gone")])
    def test_expected_errors_return_error_and_roll_back(self, exc):
        build = _build(1, "pkg/a.spk")
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(existing_spks={"pkg/a.spk"}, errors={"spk_size": exc})
        cache = _FakeCache()

        result = resync_build_file(1, "label", store=store, files=files, cache=cache)

        assert result.status == "error"
        assert result.error == str(exc)
        assert store.rollbacks == 1
        assert store.commits == 0
        assert cache.packages == 0 and cache.catalog == 0

    def test_unexpected_error_rolls_back_and_propagates_for_retry(self):
        build = _build(1, "pkg/a.spk")
        store = _FakeTaskStore(
            builds={1: build}, errors={"commit": RuntimeError("db down")}
        )
        files = _FakeTaskFiles(
            sidecars={"pkg/a.spk": {"calculated": {"md5": "m", "size": 1}}}
        )
        cache = _FakeCache()

        with pytest.raises(RuntimeError, match="db down"):
            resync_build_file(1, "label", store=store, files=files, cache=cache)

        assert store.rollbacks == 1
        assert cache.packages == 0 and cache.catalog == 0


class TestUploadToStorageUseCase:
    @pytest.mark.parametrize("build", [None, _build(1, None)])
    def test_skipped_without_build_or_path(self, build):
        store = _FakeTaskStore(builds={1: build} if build else {})
        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=_FakeTaskFiles(),
            storage=_FakeStorage(),
            cdn=_FakeCdn(),
        )
        assert result == TaskOutcome("skipped", 1, "label", type="upload")

    @pytest.mark.parametrize(
        "signed,existing,message",
        [
            (True, set(), "File not found on disk"),
            (False, {"pkg/a.spk"}, "Build is not signed"),
        ],
    )
    def test_preflight_errors(self, signed, existing, message):
        build = _build(1, "pkg/a.spk", signed=signed)
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(existing_spks=existing)
        storage = _FakeStorage()
        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=_FakeCdn(),
        )
        assert result == TaskOutcome("error", 1, "label", type="upload", error=message)
        assert files.written == []
        assert storage.uploads == []

    def test_remote_sidecar_skips_without_touching_files(self):
        build = _build(1, "pkg/a.spk", signed=True, storage="remote")
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(existing_spks={"pkg/a.spk"}, sidecars={"pkg/a.spk": {}})
        storage = _FakeStorage()
        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=_FakeCdn(),
        )
        assert result == TaskOutcome(
            "skipped",
            1,
            "label",
            type="upload",
            error="Already uploaded (sidecar exists)",
        )
        assert files.removed_sidecars == []
        assert storage.uploads == []

    def test_success_uploads_writes_sidecar_removes_local_and_purges(self):
        build = _build(1, "pkg/a.spk", signed=True)
        store = _FakeTaskStore(builds={1: build})
        # Stale sidecar from an earlier failed local upload is dropped first.
        files = _FakeTaskFiles(existing_spks={"pkg/a.spk"}, sidecars={"pkg/a.spk": {}})
        storage = _FakeStorage()
        cdn = _FakeCdn()

        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
        )

        assert result == TaskOutcome("ok", 1, "label", type="upload")
        assert files.removed_sidecars == ["pkg/a.spk"]
        assert files.written == [("pkg/a.spk", "pkg/a.spk")]
        assert storage.uploads == [("/data/pkg/a.spk", "pkg/a.spk")]
        assert (build.md5, build.size, build.storage) == (
            "uploaded-md5",
            99,
            "remote",
        )
        assert store.commits == 1
        assert files.removed_spks == ["pkg/a.spk"]
        assert cdn.purges == ["/pkg/a.spk"]

    def test_upload_failure_cleans_sidecar_and_keeps_local(self):
        build = _build(1, "pkg/a.spk", signed=True)
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(existing_spks={"pkg/a.spk"})
        storage = _FakeStorage(upload_result=False)
        cdn = _FakeCdn()

        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
        )

        assert result == TaskOutcome(
            "error",
            1,
            "label",
            type="upload",
            error="Upload to Object Storage failed",
        )
        assert files.removed_sidecars == ["pkg/a.spk"]
        assert store.commits == 0 and store.rollbacks == 0
        assert files.removed_spks == []
        assert cdn.purges == []
        assert build.storage == "local"

    def test_unexpected_error_rolls_back_and_removes_sidecar(self):
        build = _build(1, "pkg/a.spk", signed=True)
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(existing_spks={"pkg/a.spk"})
        storage = _FakeStorage(errors={"upload": RuntimeError("boom")})
        cdn = _FakeCdn()

        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
        )

        assert result.status == "error"
        assert result.type == "upload"
        assert result.error == "boom"
        assert store.rollbacks == 1
        assert files.removed_sidecars == ["pkg/a.spk"]
        assert files.removed_spks == []
        assert cdn.purges == []

    def test_sidecar_write_error_rolls_back_without_cleanup(self):
        build = _build(1, "pkg/a.spk", signed=True)
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(
            existing_spks={"pkg/a.spk"},
            errors={"write_upload_sidecar": ValueError("bad archive")},
        )
        storage = _FakeStorage()
        cdn = _FakeCdn()

        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
        )

        assert result == TaskOutcome(
            "error",
            1,
            "label",
            type="upload",
            error="bad archive",
        )
        assert store.rollbacks == 1
        assert store.commits == 0
        assert files.removed_sidecars == []
        assert storage.uploads == []
        assert cdn.purges == []

    def test_local_file_removal_oserror_is_ignored(self):
        build = _build(1, "pkg/a.spk", signed=True)
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(
            existing_spks={"pkg/a.spk"}, errors={"remove_spk": OSError("busy")}
        )
        cdn = _FakeCdn()

        result = upload_to_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=_FakeStorage(),
            cdn=cdn,
        )

        assert result == TaskOutcome("ok", 1, "label", type="upload")
        assert store.commits == 1
        assert cdn.purges == ["/pkg/a.spk"]


class TestRehomeFromStorageUseCase:
    @pytest.mark.parametrize("build", [None, _build(1, None)])
    def test_skipped_without_build_or_path(self, build):
        store = _FakeTaskStore(builds={1: build} if build else {})
        result = rehome_from_storage(
            1,
            "label",
            store=store,
            files=_FakeTaskFiles(),
            storage=_FakeStorage(),
            cdn=_FakeCdn(),
            cache=_FakeCache(),
        )
        assert result == TaskOutcome("skipped", 1, "label", type="rehome")

    @pytest.mark.parametrize("has_sidecar", [True, False])
    def test_success_restores_local_build_and_invalidates_caches(self, has_sidecar):
        build = _build(1, "pkg/a.spk", storage="remote")
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles(sidecars={"pkg/a.spk": {}} if has_sidecar else {})
        storage = _FakeStorage(download_result=True)
        cdn = _FakeCdn()
        cache = _FakeCache()

        result = rehome_from_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
            cache=cache,
        )

        assert result == TaskOutcome("ok", 1, "label", type="rehome")
        assert storage.downloads == [("pkg/a.spk", "/data/pkg/a.spk")]
        assert files.removed_sidecars == (["pkg/a.spk"] if has_sidecar else [])
        assert storage.deletes == ["pkg/a.spk"]
        assert cdn.purges == ["/pkg/a.spk"]
        assert build.storage == "local"
        assert store.commits == 1
        assert cache.packages == 1 and cache.catalog == 1

    def test_download_failure_returns_error_without_side_effects(self):
        build = _build(1, "pkg/a.spk", storage="remote")
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles()
        storage = _FakeStorage(download_result=False)
        cdn = _FakeCdn()
        cache = _FakeCache()

        result = rehome_from_storage(
            1,
            "label",
            store=store,
            files=files,
            storage=storage,
            cdn=cdn,
            cache=cache,
        )

        assert result == TaskOutcome(
            "error",
            1,
            "label",
            type="rehome",
            error="Download from Object Storage failed",
        )
        assert store.commits == 0 and store.rollbacks == 0
        assert storage.deletes == []
        assert cdn.purges == []
        assert cache.packages == 0 and cache.catalog == 0
        assert build.storage == "remote"

    def test_unexpected_error_rolls_back_and_propagates_for_retry(self):
        build = _build(1, "pkg/a.spk", storage="remote")
        store = _FakeTaskStore(builds={1: build})
        files = _FakeTaskFiles()
        storage = _FakeStorage(errors={"delete": RuntimeError("s3 down")})
        cdn = _FakeCdn()
        cache = _FakeCache()

        with pytest.raises(RuntimeError, match="s3 down"):
            rehome_from_storage(
                1,
                "label",
                store=store,
                files=files,
                storage=storage,
                cdn=cdn,
                cache=cache,
            )

        assert store.rollbacks == 1
        assert store.commits == 0
        assert cache.packages == 0 and cache.catalog == 0


def _actor(*roles):
    return SimpleNamespace(roles=[SimpleNamespace(name=role) for role in roles])


def _arch(code):
    return SimpleNamespace(code=code)


def _fw(build, firmware_string=None):
    return SimpleNamespace(
        build=build,
        firmware_string=firmware_string or f"6.2-{build}",
    )


def _version(number=1, version_string="1.0.0-1", **attrs):
    defaults = {
        "version": number,
        "version_string": version_string,
        "upstream_version": "1.0.0",
        "report_url": None,
        "distributor": None,
        "distributor_url": None,
        "maintainer": None,
        "maintainer_url": None,
        "license": None,
        "service_dependencies": [],
        "displaynames": {},
        "builds": [],
    }
    defaults.update(attrs)
    return SimpleNamespace(**defaults)


def _upload_spk(info=None, **attrs):
    base_info = {
        "package": "pkg",
        "version": "1.0.0-1",
        "arch": "88f628x",
        "firmware": "6.2-23739",
        "displayname": "Pkg",
        "description": "Desc",
    }
    if info:
        base_info.update(info)
    defaults = {
        "info": base_info,
        "signature": None,
        "icons": {"72": object()},
        "conf_dependencies": "deps",
        "conf_conflicts": "conflicts",
        "conf_privilege": "priv",
        "conf_resource": "res",
        "license": None,
        "wizards": set(),
    }
    defaults.update(attrs)
    return SimpleNamespace(**defaults)


class _FakeUploadStore:
    def __init__(
        self,
        packages=None,
        architectures=None,
        firmwares=None,
        snapshots=None,
        errors=None,
        firmware_errors=None,
        new_version_string="1.0.0-1",
    ):
        self.packages = packages or {}
        self.architectures = (
            architectures
            if architectures is not None
            else {"88f628x": [_arch("88f628x")]}
        )
        self.firmwares = (
            firmwares
            if firmwares is not None
            else {
                "6.2-23739": _fw(23739),
                "7.1-42661": _fw(42661),
            }
        )
        self.snapshots = snapshots or []
        self.errors = errors or {}
        self.firmware_errors = firmware_errors or {}
        self.new_version_string = new_version_string
        self.calls = []
        self.build_kwargs = None
        self.created_build = None
        self.committed = None

    def _raise(self, operation):
        exc = self.errors.get(operation)
        if exc is not None:
            raise exc

    def resolve_architectures(self, arch_string):
        self.calls.append(("resolve_architectures", arch_string))
        self._raise("resolve_architectures")
        if arch_string not in self.architectures:
            raise ValueError(f"Unknown architecture: {arch_string}")
        return self.architectures[arch_string]

    def resolve_firmware(self, value, allow_none=False):
        self.calls.append(("resolve_firmware", value, allow_none))
        self._raise("resolve_firmware")
        if value in self.firmware_errors:
            raise self.firmware_errors[value]
        if value not in self.firmwares:
            raise ValueError(f"Unknown firmware: {value}")
        return self.firmwares[value]

    def find_package(self, name):
        self.calls.append(("find_package", name))
        self._raise("find_package")
        return self.packages.get(name)

    def new_package(self, name, actor):
        self.calls.append(("new_package", name))
        self._raise("new_package")
        return SimpleNamespace(name=name, versions=[], maintainers=[], author=actor)

    def new_version(self, package, version_number):
        self.calls.append(("new_version", version_number))
        self._raise("new_version")
        return _version(
            number=version_number,
            version_string=self.new_version_string,
            package=package,
        )

    def apply_version_common_fields(self, version, spk):
        self.calls.append(("apply_version_common_fields", version))
        self._raise("apply_version_common_fields")

    def attach_displaynames(self, version, spk):
        self.calls.append(("attach_displaynames", version))
        self._raise("attach_displaynames")

    def attach_version_icons(self, version, spk):
        self.calls.append(("attach_version_icons", version))
        self._raise("attach_version_icons")

    def existing_build_snapshots(self, version):
        self.calls.append(("existing_build_snapshots", version))
        self._raise("existing_build_snapshots")
        return list(self.snapshots)

    def create_build(self, **kwargs):
        self.build_kwargs = kwargs
        self.calls.append(("create_build", kwargs))
        self._raise("create_build")
        build = SimpleNamespace(
            version=kwargs["version"],
            architectures=kwargs["architectures"],
            firmware_min=kwargs["firmware_min"],
            firmware_max=kwargs["firmware_max"],
            publisher=kwargs["publisher"],
            path=kwargs["path"],
            signed=False,
            md5=None,
            size=None,
        )
        self.created_build = build
        return build

    def commit(self, build):
        self.calls.append(("commit", build))
        self._raise("commit")
        self.committed = build


class _FakeUploadFiles:
    def __init__(self, md5="md5", size=10, error=None):
        self.md5 = md5
        self.size = size
        self.error = error
        self.calls = []

    def save_build(self, build, spk, *, create_package, create_version):
        self.calls.append((build, spk, create_package, create_version))
        if self.error is not None:
            raise self.error
        return self.md5, self.size


class _UploadSigner:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def __call__(self, spk):
        self.calls.append(spk)
        if self.error is not None:
            raise self.error
        spk.signature = "signature"


class TestCreateUploadUseCase:
    def test_new_package_and_version_success(self):
        actor = _actor("developer", "package_admin")
        spk = _upload_spk()
        store = _FakeUploadStore()
        files = _FakeUploadFiles(md5="saved-md5", size=123)

        result = create_upload(spk, actor, store=store, files=files)

        assert result == UploadResult(
            package="pkg",
            version="1.0.0-1",
            firmware="6.2-23739",
            architectures=["88f628x"],
        )
        assert result.to_dict() == {
            "package": "pkg",
            "version": "1.0.0-1",
            "firmware": "6.2-23739",
            "architectures": ["88f628x"],
        }
        assert store.build_kwargs["path"] == ("pkg/1/pkg.v1.f23739[88f628x].spk")
        assert store.build_kwargs["firmware_max"] is None
        assert files.calls == [(store.created_build, spk, True, True)]
        assert (store.created_build.md5, store.created_build.size) == (
            "saved-md5",
            123,
        )
        assert store.created_build.signed is False
        assert store.committed is store.created_build
        assert [call[0] for call in store.calls] == [
            "resolve_architectures",
            "resolve_firmware",
            "find_package",
            "new_package",
            "new_version",
            "apply_version_common_fields",
            "attach_displaynames",
            "attach_version_icons",
            "existing_build_snapshots",
            "create_build",
            "commit",
        ]

    def test_firmware_max_and_os_min_fallback_are_used(self):
        actor = _actor("package_admin")
        spk = _upload_spk(
            info={
                "firmware": None,
                "os_min_ver": "6.2-23739",
                "os_max_ver": "7.1-42661",
            }
        )
        store = _FakeUploadStore()
        files = _FakeUploadFiles()

        result = create_upload(spk, actor, store=store, files=files)

        assert result.firmware == "6.2-23739"
        assert store.build_kwargs["firmware_min"].build == 23739
        assert store.build_kwargs["firmware_max"].build == 42661

    def test_existing_package_maintainer_and_version_success(self):
        actor = _actor("developer")
        version = _version(displaynames={"enu": SimpleNamespace(displayname="Pkg")})
        package = SimpleNamespace(name="pkg", versions=[version], maintainers=[actor])
        store = _FakeUploadStore(
            packages={"pkg": package},
            snapshots=[{"archs": {"cedarview"}, "min": 1, "max": 999999}],
        )
        files = _FakeUploadFiles()
        spk = _upload_spk()

        result = create_upload(spk, actor, store=store, files=files)

        assert result.package == "pkg"
        assert files.calls == [(store.created_build, spk, False, False)]
        # The existing version/build objects are reused.
        assert store.calls[2] == ("find_package", "pkg")
        assert ("new_version", 1) not in store.calls
        assert ("apply_version_common_fields", version) not in store.calls
        assert ("create_build", store.build_kwargs) in store.calls
        assert store.build_kwargs["version"] is version
        assert store.committed is store.created_build

    def test_existing_version_metadata_mismatch_is_validation_error(self):
        actor = _actor("developer")
        version = _version(displaynames={"enu": SimpleNamespace(displayname="Old")})
        package = SimpleNamespace(name="pkg", versions=[version], maintainers=[actor])
        store = _FakeUploadStore(packages={"pkg": package})
        files = _FakeUploadFiles()

        with pytest.raises(UploadValidationError, match="displaynames"):
            create_upload(_upload_spk(), actor, store=store, files=files)

        assert store.created_build is None
        assert files.calls == []
        assert store.committed is None

    def test_existing_package_non_maintainer_is_permission_error(self):
        actor = _actor("developer")
        package = SimpleNamespace(name="pkg", versions=[], maintainers=[])
        store = _FakeUploadStore(packages={"pkg": package})
        files = _FakeUploadFiles()

        with pytest.raises(
            UploadPermissionError,
            match="Insufficient permissions on this package",
        ):
            create_upload(_upload_spk(), actor, store=store, files=files)

        assert files.calls == []
        assert store.created_build is None

    @pytest.mark.parametrize("actor", [None, _actor()])
    def test_no_roles_cannot_create_new_package(self, actor):
        store = _FakeUploadStore()
        with pytest.raises(
            UploadPermissionError,
            match="Insufficient permissions to create new packages",
        ):
            create_upload(_upload_spk(), actor, store=store, files=_FakeUploadFiles())
        assert ("new_package", "pkg") not in store.calls

    def test_signed_spk_is_rejected_before_other_work(self):
        store = _FakeUploadStore()
        with pytest.raises(UploadValidationError, match="Package contains a signature"):
            create_upload(
                _upload_spk(signature="sig"),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
        assert store.calls == []

    @pytest.mark.parametrize(
        "architectures, info, expected",
        [
            ({}, {}, "Unknown architecture: 88f628x"),
            (None, {"firmware": "5.0-9999"}, "Unknown firmware: 5.0-9999"),
            (
                None,
                {"os_max_ver": "5.0-9999"},
                "Unknown firmware: 5.0-9999",
            ),
        ],
    )
    def test_architecture_and_firmware_validation_errors(
        self, architectures, info, expected
    ):
        store = _FakeUploadStore(architectures=architectures)
        with pytest.raises(UploadValidationError) as exc:
            create_upload(
                _upload_spk(info=info),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
        assert str(exc.value) == expected
        assert store.created_build is None

    def test_firmware_range_error_is_validation_error(self):
        firmwares = {
            "6.2-4458": _fw(4458, "6.2-4458"),
            "6.2-1594": _fw(1594, "6.2-1594"),
        }
        store = _FakeUploadStore(firmwares=firmwares)
        spk = _upload_spk(info={"firmware": "6.2-4458", "os_max_ver": "6.2-1594"})
        with pytest.raises(
            UploadValidationError,
            match="Maximum firmware must be greater",
        ):
            create_upload(
                spk,
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )

    @pytest.mark.parametrize("version", ["bad", None, "missing"])
    def test_invalid_version_is_validation_error(self, version):
        spk = _upload_spk(info={} if version == "missing" else {"version": version})
        if version == "missing":
            del spk.info["version"]
        store = _FakeUploadStore()
        with pytest.raises(UploadValidationError, match="Invalid version"):
            create_upload(
                spk,
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
        assert store.created_build is None

    def test_new_version_field_error_is_validation_error(self):
        store = _FakeUploadStore(
            errors={
                "apply_version_common_fields": ValueError(
                    "Unknown dependent service: no-such"
                )
            }
        )
        with pytest.raises(
            UploadValidationError,
            match="Unknown dependent service: no-such",
        ):
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
        assert ("attach_displaynames",) not in [call[:1] for call in store.calls]

    def test_unknown_displayname_language_is_validation_error(self):
        store = _FakeUploadStore(
            errors={"attach_displaynames": ValueError("bad language")}
        )
        with pytest.raises(
            UploadValidationError,
            match="Unknown INFO displayname language",
        ):
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
        assert ("attach_version_icons",) not in [call[:1] for call in store.calls]

    def test_unknown_description_language_is_validation_error(self):
        store = _FakeUploadStore(
            errors={"create_build": ValueError("bad description language")}
        )
        with pytest.raises(
            UploadValidationError,
            match="Unknown INFO description language",
        ):
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )

    def test_architecture_conflict_is_conflict_error_before_signing(self):
        store = _FakeUploadStore(
            snapshots=[{"archs": {"88f628x"}, "min": 1, "max": 999999}]
        )
        signer = _UploadSigner()
        files = _FakeUploadFiles()

        with pytest.raises(
            UploadConflictError,
            match="Conflicting architectures: 88f628x",
        ):
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=files,
                signer=signer,
            )

        assert store.created_build is None
        assert signer.calls == []
        assert files.calls == []
        assert store.committed is None

    def test_signer_marks_build_signed(self):
        store = _FakeUploadStore()
        signer = _UploadSigner()
        spk = _upload_spk()

        result = create_upload(
            spk,
            _actor("package_admin"),
            store=store,
            files=_FakeUploadFiles(),
            signer=signer,
        )

        assert result.package == "pkg"
        assert signer.calls == [spk]
        assert store.created_build.signed is True

    def test_signing_error_is_typed_and_aborts_before_save(self):
        store = _FakeUploadStore()
        files = _FakeUploadFiles()
        signer = _UploadSigner(error=SPKSignError("timestamp failed"))

        with pytest.raises(UploadSigningError) as exc:
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=files,
                signer=signer,
            )

        assert str(exc.value) == "Failed to sign package"
        assert exc.value.details == "timestamp failed"
        assert files.calls == []
        assert store.committed is None

    def test_save_error_is_typed_and_skips_commit(self):
        store = _FakeUploadStore()
        files = _FakeUploadFiles(error=RuntimeError("disk full"))

        with pytest.raises(UploadStorageError) as exc:
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=files,
            )

        assert str(exc.value) == "Failed to save files"
        assert exc.value.details == "disk full"
        assert store.committed is None

    def test_commit_conflict_propagates(self):
        store = _FakeUploadStore(
            errors={
                "commit": UploadConflictError("Version 1.0.0-1 already exists for pkg")
            }
        )
        with pytest.raises(
            UploadConflictError,
            match="Version 1.0.0-1 already exists for pkg",
        ):
            create_upload(
                _upload_spk(),
                _actor("package_admin"),
                store=store,
                files=_FakeUploadFiles(),
            )
