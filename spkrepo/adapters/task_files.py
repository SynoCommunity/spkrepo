# -*- coding: utf-8 -*-
"""Local filesystem/SPK/sidecar adapter for background task use cases."""

import hashlib
import io
import json
import os
import tarfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from ..domain.spk import derive_startable_raw, has_wizard, parse_loose_info_text
from .spk_io import SPK


class LocalTaskFiles:
    """Filesystem, SPK parsing and atomic sidecar operations under DATA_PATH."""

    def __init__(self, data_path):
        self._data_path = data_path

    def local_path(self, path):
        return os.path.join(self._data_path, path)

    def _sidecar_path(self, path):
        return self.local_path(path) + ".json"

    def sidecar_exists(self, path):
        return os.path.exists(self._sidecar_path(path))

    def read_sidecar(self, path):
        with io.open(self._sidecar_path(path), "r", encoding="utf-8") as f:
            return json.load(f)

    def spk_exists(self, path):
        return os.path.exists(self.local_path(path))

    @contextmanager
    def open_spk(self, path):
        with io.open(self.local_path(path), "rb") as stream:
            yield SPK(stream)

    def spk_md5(self, path):
        file_path = self.local_path(path)
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found at path: {file_path}")
        md5_hash = hashlib.md5()
        with io.open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                md5_hash.update(chunk)
        return md5_hash.hexdigest()

    def spk_size(self, path):
        file_path = self.local_path(path)
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"File not found at path: {file_path}")
        return os.path.getsize(file_path)

    def write_upload_sidecar(self, path, object_key):
        spk_path = self.local_path(path)
        info = {}
        install_wizard = False
        upgrade_wizard = False
        license_text = None

        with tarfile.open(spk_path, "r:") as archive:
            names = archive.getnames()
            if "INFO" in names:
                info_stream = archive.extractfile("INFO")
                if info_stream:
                    raw = info_stream.read().decode("utf-8").strip()
                    info = parse_loose_info_text(raw)
            install_wizard = has_wizard(names, "install")
            upgrade_wizard = has_wizard(names, "upgrade")
            if "LICENSE" in names:
                lic_stream = archive.extractfile("LICENSE")
                if lic_stream:
                    # Lenient decode: a best-effort license string must not fail
                    # the upload (INFO stays strict and fails above instead).
                    license_text = (
                        lic_stream.read().decode("utf-8", errors="replace").strip()
                    )

        md5_hash = hashlib.md5()
        sha256_hash = hashlib.sha256()
        file_size = 0
        with io.open(spk_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                md5_hash.update(chunk)
                sha256_hash.update(chunk)
                file_size += len(chunk)

        sidecar = {
            "info": info,
            "derived": {
                "install_wizard": install_wizard,
                "upgrade_wizard": upgrade_wizard,
                "startable": derive_startable_raw(info),
                "license": license_text,
            },
            "calculated": {
                "md5": md5_hash.hexdigest(),
                "sha256": sha256_hash.hexdigest(),
                "size": file_size,
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
                "object_storage_key": object_key,
                "sidecar_version": 1,
            },
        }

        sidecar_path = self._sidecar_path(path)
        tmp_sidecar = os.path.join(
            os.path.dirname(sidecar_path), f".sidecar-{uuid.uuid4().hex}.tmp"
        )
        try:
            with io.open(tmp_sidecar, "w", encoding="utf-8") as f:
                json.dump(sidecar, f, indent=2, ensure_ascii=False)
            os.replace(tmp_sidecar, sidecar_path)
        except BaseException:
            if os.path.exists(tmp_sidecar):
                os.unlink(tmp_sidecar)
            raise
        return sidecar

    def remove_sidecar(self, path):
        os.remove(self._sidecar_path(path))

    def remove_spk(self, path):
        os.remove(self.local_path(path))
