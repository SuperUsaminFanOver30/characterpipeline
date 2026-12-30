"""Shared portable paths and helpers for the character_pipeline test suite."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1]
TESTS_DIR = PIPELINE_DIR / 'tests'
SRC_DIR = PIPELINE_DIR / 'src'
FIXTURES_DIR = TESTS_DIR / 'fixtures'

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from character_pipeline import util as _util

REPO_ROOT = Path(_util.REPO_ROOT) if _util.REPO_ROOT is not None else Path(_util.ROOT)
ROOT = REPO_ROOT
PIPELINE_REL = (PIPELINE_DIR.relative_to(REPO_ROOT).as_posix()
                if PIPELINE_DIR.is_relative_to(REPO_ROOT) else PIPELINE_DIR.as_posix())
TEMPLATES_ROOT = _util.templates_root()
TMP_ROOT = Path(tempfile.gettempdir()) / 'character_pipeline_tests'


def repo_rel(path) -> str:
    """Return path relative to the active repository root (forward slashes), if possible."""
    p = Path(path).resolve()
    try:
        return p.relative_to(REPO_ROOT.resolve()).as_posix()
    except ValueError:
        return str(p)


def fixture_rel(*parts) -> str:
    return repo_rel(FIXTURES_DIR.joinpath(*parts))

FIXTURES_AVAILABLE = (FIXTURES_DIR.is_dir()
                      and (FIXTURES_DIR / 'configs/legacy').is_dir()
                      and (FIXTURES_DIR / 'models').is_dir())

requires_fixtures = unittest.skipUnless(
    FIXTURES_AVAILABLE,
    f'fixture data missing ({FIXTURES_DIR}; only the README is committed); see tests/fixtures/README.md')


def expected_default_assetstudio() -> str:
    from character_pipeline import config
    name = 'AssetStudioModCLI.exe' if config.IS_WINDOWS else 'AssetStudioModCLI'
    return str((REPO_ROOT / 'tools' / 'AssetStudioModCli' / name).resolve())


def requires_repo_files(*relative_paths):
    """Skip a test/method when optional repo-local research/data files are missing."""
    missing = [rel for rel in relative_paths if not (REPO_ROOT / rel).exists()]
    return unittest.skipUnless(
        not missing,
        f'optional repo data missing: {", ".join(missing)}')
