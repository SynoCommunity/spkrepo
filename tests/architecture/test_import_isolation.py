# -*- coding: utf-8 -*-
"""Architecture guards for pure layers and transport adapter imports.

Pure modules must import without the web stack; transports must wire adapters
through composition. Subprocess probes avoid masking regressions with modules
already loaded by the test session.
"""

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "spkrepo"

BOUNDARIES = (
    "flask",
    "sqlalchemy",
    "boto3",
    "celery",
    "gnupg",
    "requests",
    "click",
    "spkrepo.adapters",
    "spkrepo.app",
    "spkrepo.cli",
    "spkrepo.composition",
    "spkrepo.ext",
    "spkrepo.models",
    "spkrepo.views",
)

PROBE = (
    "import sys\n"
    "import spkrepo.{mod}\n"
    "bad = [m for m in {boundaries!r} if m in sys.modules]\n"
    "print(','.join(bad))\n"
)


PURE_PACKAGES = ("domain", "application")
BOUNDARIES_BY_PACKAGE = {
    "domain": (*BOUNDARIES, "spkrepo.application"),
    "application": BOUNDARIES,
}


def _pure_modules():
    """Discover every module in the pure domain/application packages.

    Recursive discovery guards future nested packages automatically instead
    of relying on a manually maintained list.
    """
    modules = []
    for package in PURE_PACKAGES:
        modules.append(package)
        for path in sorted((PACKAGE_ROOT / package).rglob("*.py")):
            rel = path.relative_to(PACKAGE_ROOT).with_suffix("")
            if rel.parts[-1] == "__init__":
                continue
            modules.append(".".join(rel.parts))
    return modules


def _package_sources(package):
    """Return ``(module_name, path)`` pairs for every module in *package*."""
    sources = []
    for path in sorted((PACKAGE_ROOT / package).rglob("*.py")):
        rel = path.relative_to(PACKAGE_ROOT).with_suffix("")
        parts = rel.parts[:-1] if rel.parts[-1] == "__init__" else rel.parts
        sources.append((".".join(parts), path))
    return sources


def _transport_sources():
    """Return ``(module_name, path)`` pairs for Flask views and CLI."""
    return [
        *_package_sources("views"),
        ("spkrepo.cli", PACKAGE_ROOT / "cli.py"),
    ]


def _package_for(path):
    rel = path.parent.relative_to(PACKAGE_ROOT)
    return "spkrepo" if rel == Path(".") else "spkrepo." + ".".join(rel.parts)


def _imported_modules(path):
    """Return absolute module names imported by *path* (including relative)."""
    tree = ast.parse(path.read_text())
    package = _package_for(path)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                relative = "." * node.level + (node.module or "")
                target = importlib.util.resolve_name(relative, package)
            else:
                target = node.module or ""
            imported.add(target)
            if target == "spkrepo":
                imported.update(f"spkrepo.{alias.name}" for alias in node.names)
    return imported


@pytest.mark.parametrize("module", _pure_modules())
def test_pure_subpackage_import_is_isolated(module):
    """Importing a pure module must not preload infrastructure/outer layers."""
    boundaries = BOUNDARIES_BY_PACKAGE[module.split(".", 1)[0]]
    result = subprocess.run(
        [sys.executable, "-c", PROBE.format(mod=module, boundaries=boundaries)],
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = [m for m in result.stdout.strip().split(",") if m]
    assert loaded == [], f"importing spkrepo.{module} preloaded {loaded}"


def test_transports_do_not_import_adapters_directly():
    """Transports must wire adapters through the composition root."""
    violations = []
    for module, path in _transport_sources():
        for imported in _imported_modules(path):
            if imported.startswith("spkrepo.adapters"):
                violations.append(f"{module} -> {imported}")
    assert violations == []


def test_adapters_do_not_import_transports_or_composition():
    """Adapters must stay beneath transports and the composition root."""
    forbidden = ("spkrepo.app", "spkrepo.cli", "spkrepo.composition", "spkrepo.views")
    violations = []
    for module, path in _package_sources("adapters"):
        for imported in _imported_modules(path):
            if any(
                imported == prefix or imported.startswith(prefix + ".")
                for prefix in forbidden
            ):
                violations.append(f"{module} -> {imported}")
    assert violations == []
