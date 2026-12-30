"""Runtime helpers for the bundled unity_bundle_inspector library.

The inspector is vendored inside the character_pipeline package
(``character_pipeline._vendor.unity_bundle_inspector``) so pipeline workflows
do not depend on a sibling ``tools/unity_bundle_inspector`` checkout.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

INSPECTOR_MODULE = 'character_pipeline._vendor.unity_bundle_inspector'
INSPECTOR_TOOL_NAME = 'unity_bundle_inspector'


def inspector_package_dir() -> Path:
    """Return the filesystem directory of the bundled inspector package."""
    return Path(__file__).resolve().parents[1] / '_vendor' / 'unity_bundle_inspector'


def inspector_source_files() -> list[Path]:
    """Return deterministic sorted bundled inspector source files."""
    root = inspector_package_dir()
    return sorted((p for p in root.rglob('*.py') if p.is_file()),
                  key=lambda p: p.relative_to(root).as_posix())


def inspector_command(mode: str, *args) -> list[str]:
    """Build the subprocess command for one bundled inspector action."""
    return [sys.executable, '-m', INSPECTOR_MODULE, mode, *(str(a) for a in args)]


def inspector_env(env: dict | None = None) -> dict:
    """Return an environment that can import the bundled inspector in a child process.

    The pipeline is frequently started via the repository wrapper's PYTHONPATH or
    via a temporary sys.path entry; make sure the child Python process can still
    import the package (and therefore the vendored inspector) without pointing at
    any repository-sibling tool directory.
    """
    out = dict(env) if env else {}
    package_parent = str(Path(__file__).resolve().parents[2])
    existing = out.get('PYTHONPATH')
    if existing is None:
        existing = os.environ.get('PYTHONPATH', '')
    parts = [p for p in existing.split(os.pathsep) if p]
    if package_parent not in parts:
        parts.insert(0, package_parent)
    if parts:
        out['PYTHONPATH'] = os.pathsep.join(parts)
    return out
