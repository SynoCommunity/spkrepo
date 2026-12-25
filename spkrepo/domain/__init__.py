# -*- coding: utf-8 -*-
"""Pure domain core: no Flask, no DB, no I/O.

Hexagonal rule: everything in this package must be importable without
an app context, database, filesystem, network, or config.
Adapters (views/tasks/cli/adapters) inject data and call these functions.
"""

from . import (  # noqa: F401
    access,
    browsing,
    catalog,
    downloads,
    registration,
    shared_kernel,
    spk,
    storage_policy,
    upload,
    versions,
)

__all__ = [
    "access",
    "browsing",
    "catalog",
    "downloads",
    "registration",
    "shared_kernel",
    "spk",
    "storage_policy",
    "upload",
    "versions",
]
