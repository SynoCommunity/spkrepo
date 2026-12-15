# -*- coding: utf-8 -*-
"""Architectural guard: pure subpackages must import without the web stack.

Runs in a subprocess so the parent test session's already-imported Flask/
SQLAlchemy modules cannot mask a regression.
"""

import subprocess
import sys
from pathlib import Path

import pytest

BOUNDARIES = (
    "flask",
    "sqlalchemy",
    "boto3",
    "celery",
    "gnupg",
    "requests",
    "spkrepo.app",
    "spkrepo.ext",
    "spkrepo.models",
)

PROBE = (
    "import sys\n"
    "import spkrepo.{mod}\n"
    "bad = [m for m in {boundaries!r} if m in sys.modules]\n"
    "print(','.join(bad))\n"
)


PURE_PACKAGES = ("domain", "application")


def _pure_modules():
    """Discover every module in the pure domain/application packages.

    Derived from the package tree so new modules are guarded automatically
    instead of relying on a manually maintained list.
    """
    package_root = Path(__file__).resolve().parents[1]
    modules = []
    for package in PURE_PACKAGES:
        modules.append(package)
        modules.extend(
            f"{package}.{path.stem}"
            for path in sorted((package_root / package).glob("*.py"))
            if path.name != "__init__.py"
        )
    return modules


@pytest.mark.parametrize("module", _pure_modules())
def test_pure_subpackage_import_is_isolated(module):
    """Importing a pure module must not preload Flask/DB/boto3/Celery."""
    result = subprocess.run(
        [sys.executable, "-c", PROBE.format(mod=module, boundaries=BOUNDARIES)],
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = [m for m in result.stdout.strip().split(",") if m]
    assert loaded == [], f"importing spkrepo.{module} preloaded {loaded}"
