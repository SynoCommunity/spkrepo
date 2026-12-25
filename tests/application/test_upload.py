# -*- coding: utf-8 -*-
"""Pure unit tests for spkrepo.application.upload."""

from types import SimpleNamespace

import pytest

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
