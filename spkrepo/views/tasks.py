# -*- coding: utf-8 -*-
"""Celery ``ops``-queue tasks: metadata resync and storage round-trips.

Long-running operations triggered from the admin interface, tracked per
user via Redis for 24 hours and shown on
:ref:`the Task Status page <task-status>`. Sidecar/SPK decisions delegate
to :mod:`spkrepo.domain`; DB, filesystem, and Object Storage I/O stay here.
"""

import hashlib
import io
import json
import os
import tarfile
import uuid
from datetime import datetime, timezone

from flask import current_app

from .. import storage
from ..adapters.persistence import apply_info_from_spk, apply_sidecar_to_db
from ..adapters.spk_io import SPK
from ..domain.versions import (
    extract_build_flags,
    extract_sidecar_build_flags,
    extract_sidecar_metadata,
    extract_version_metadata,
    firmware_family,
)
from ..ext import celery, db
from ..models import Build
from .frontend import invalidate_packages_cache
from .nas import clear_catalog_cache


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def resync_build_metadata(self, build_id, build_label):
    """Re-read build metadata from sidecar or SPK and reapply to DB.

    If the build has a sidecar (Object Storage), reads metadata from the
    sidecar. Otherwise parses the local .spk file and checks consistency
    against siblings.
    """
    build = db.session.get(Build, build_id)
    if not build or not build.path:
        return {"status": "skipped", "build_id": build_id, "label": build_label}

    try:
        data_path = current_app.config["DATA_PATH"]
        sidecar_path = os.path.join(data_path, build.path + ".json")

        if os.path.exists(sidecar_path):
            with io.open(sidecar_path, "r", encoding="utf-8") as f:
                sidecar = json.load(f)
            apply_sidecar_to_db(db.session, build, sidecar)
            db.session.commit()
            invalidate_packages_cache()
            clear_catalog_cache()
            return {"status": "ok", "build_id": build_id, "label": build_label}

        # No sidecar — read from local .spk
        file_path = os.path.join(data_path, build.path)
        with io.open(file_path, "rb") as stream:
            spk = SPK(stream)
            incoming_meta = extract_version_metadata(spk)
            incoming_flags = extract_build_flags(spk)
            family = firmware_family(build.firmware_min) if build.firmware_min else None

            for sibling in build.version.builds:
                if sibling.id == build.id or not sibling.path:
                    continue
                sibling_spk_path = os.path.join(data_path, sibling.path)
                sibling_sidecar_path = sibling_spk_path + ".json"
                if os.path.exists(sibling_sidecar_path):
                    with io.open(sibling_sidecar_path, "r", encoding="utf-8") as s2:
                        sc = json.load(s2)
                    # Sibling only has a sidecar: reuse the domain extractor so
                    # its field list matches extract_version_metadata exactly.
                    sibling_meta = extract_sidecar_metadata(sc)
                    sibling_flags = extract_sidecar_build_flags(sc)
                elif os.path.exists(sibling_spk_path):
                    with io.open(sibling_spk_path, "rb") as s2:
                        sibling_spk = SPK(s2)
                        sibling_meta = extract_version_metadata(sibling_spk)
                        sibling_flags = extract_build_flags(sibling_spk)
                else:
                    continue
                if sibling_meta != incoming_meta:
                    raise ValueError(
                        "Version-level metadata mismatch between "
                        f"{os.path.basename(build.path)} and "
                        f"{os.path.basename(sibling.path)} — resync aborted."
                    )
                # Build-level flags must agree within one firmware family only
                same_family = (
                    family is not None
                    and sibling.firmware_min is not None
                    and firmware_family(sibling.firmware_min) == family
                )
                if same_family and sibling_flags != incoming_flags:
                    raise ValueError(
                        "Build-level metadata mismatch between "
                        f"{os.path.basename(build.path)} and "
                        f"{os.path.basename(sibling.path)} — resync aborted."
                    )

            md5 = spk.calculate_md5()
            apply_info_from_spk(db.session, build, spk, md5)
            db.session.commit()
            invalidate_packages_cache()
            clear_catalog_cache()

        return {"status": "ok", "build_id": build_id, "label": build_label}

    except (ValueError, FileNotFoundError) as exc:
        db.session.rollback()
        return {
            "status": "error",
            "build_id": build_id,
            "label": build_label,
            "error": str(exc),
        }

    except Exception as exc:
        db.session.rollback()
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {
                "status": "error",
                "build_id": build_id,
                "label": build_label,
                "error": str(exc),
            }


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def resync_build_file(self, build_id, build_label):
    """Recalculate md5 and size from sidecar or local file."""
    build = db.session.get(Build, build_id)
    if not build or not build.path:
        return {"status": "skipped", "build_id": build_id, "label": build_label}

    try:
        data_path = current_app.config["DATA_PATH"]
        sidecar_path = os.path.join(data_path, build.path + ".json")

        if os.path.exists(sidecar_path):
            with io.open(sidecar_path, "r", encoding="utf-8") as f:
                sidecar = json.load(f)
            build.md5 = sidecar["calculated"]["md5"]
            build.size = sidecar["calculated"]["size"]
        else:
            build.md5 = build.calculate_md5()
            build.size = build.calculate_size()

        db.session.commit()
        invalidate_packages_cache()
        clear_catalog_cache()
        return {"status": "ok", "build_id": build_id, "label": build_label}

    except (ValueError, FileNotFoundError) as exc:
        db.session.rollback()
        return {
            "status": "error",
            "build_id": build_id,
            "label": build_label,
            "error": str(exc),
        }

    except Exception as exc:
        db.session.rollback()
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {
                "status": "error",
                "build_id": build_id,
                "label": build_label,
                "error": str(exc),
            }


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def upload_to_storage(self, build_id, build_label):
    """Upload a signed local build to Object Storage and write its sidecar.

    Writes a ``<path>.json`` sidecar (INFO + derived flags + hashes) and
    flips ``storage`` to ``remote``. Does not require the build to be active:
    inactive builds may be uploaded to free local disk.

    The sidecar is written atomically through a short, directory-local temp
    name (rather than ``<sidecar>.tmp``) so the name stays independent of the
    build path and cannot exceed the filesystem's per-name length limit.
    ``io.open`` keeps the usual umask-based permissions.
    """
    build = db.session.get(Build, build_id)
    if not build or not build.path:
        return {
            "status": "skipped",
            "type": "upload",
            "build_id": build_id,
            "label": build_label,
        }

    data_path = current_app.config["DATA_PATH"]
    spk_path = os.path.join(data_path, build.path)
    object_key = build.path
    sidecar_path = spk_path + ".json"

    from ..domain.storage_policy import should_attempt_upload as _should_upload

    proceed, reason = _should_upload(build.path, os.path.exists(spk_path), build.signed)
    if not proceed:
        if reason == "missing-file":
            return {
                "status": "error",
                "type": "upload",
                "build_id": build_id,
                "label": build_label,
                "error": "File not found on disk",
            }
        return {
            "status": "error",
            "type": "upload",
            "build_id": build_id,
            "label": build_label,
            "error": "Build is not signed",
        }

    if os.path.exists(sidecar_path):
        if build.storage == "remote":
            return {
                "status": "skipped",
                "type": "upload",
                "build_id": build_id,
                "label": build_label,
                "error": "Already uploaded (sidecar exists)",
            }
        # Stale sidecar from a failed earlier attempt (still local): drop it
        # so this run regenerates metadata instead of skipping.
        os.remove(sidecar_path)

    try:
        from ..domain.spk import derive_startable_raw, has_wizard, parse_loose_info_text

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

        if not storage.upload(spk_path, object_key):
            os.remove(sidecar_path)
            return {
                "status": "error",
                "type": "upload",
                "build_id": build_id,
                "label": build_label,
                "error": "Upload to Object Storage failed",
            }

        build.md5 = sidecar["calculated"]["md5"]
        build.size = sidecar["calculated"]["size"]
        build.storage = "remote"
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        if os.path.exists(sidecar_path):
            os.remove(sidecar_path)
        return {
            "status": "error",
            "type": "upload",
            "build_id": build_id,
            "label": build_label,
            "error": str(exc),
        }

    try:
        os.remove(spk_path)
    except OSError:
        pass

    storage.purge_cdn("/" + object_key)
    return {
        "status": "ok",
        "type": "upload",
        "build_id": build_id,
        "label": build_label,
    }


@celery.task(bind=True, max_retries=3, default_retry_delay=10)
def rehome_from_storage(self, build_id, build_label):
    """Download a build from Object Storage back to local disk for editing."""
    build = db.session.get(Build, build_id)
    if not build or not build.path:
        return {
            "status": "skipped",
            "type": "rehome",
            "build_id": build_id,
            "label": build_label,
        }

    data_path = current_app.config["DATA_PATH"]
    local_path = os.path.join(data_path, build.path)

    try:
        if not storage.download(build.path, local_path):
            return {
                "status": "error",
                "type": "rehome",
                "build_id": build_id,
                "label": build_label,
                "error": "Download from Object Storage failed",
            }

        sidecar_path = local_path + ".json"
        if os.path.exists(sidecar_path):
            os.remove(sidecar_path)

        storage.delete(build.path)
        storage.purge_cdn("/" + build.path)

        build.storage = "local"
        db.session.commit()
        invalidate_packages_cache()
        clear_catalog_cache()
        return {
            "status": "ok",
            "type": "rehome",
            "build_id": build_id,
            "label": build_label,
        }

    except Exception as exc:
        db.session.rollback()
        try:
            raise self.retry(exc=exc)
        except self.MaxRetriesExceededError:
            return {
                "status": "error",
                "type": "rehome",
                "build_id": build_id,
                "label": build_label,
                "error": str(exc),
            }
