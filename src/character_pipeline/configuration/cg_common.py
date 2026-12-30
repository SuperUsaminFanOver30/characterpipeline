"""Shared exception and naming helpers for config_generator."""
from __future__ import annotations

import re
from pathlib import Path

from character_pipeline.core.errors import SourceAnalysisError
from character_pipeline.core.util import ROOT, sha256_file

class InitConfigError(SourceAnalysisError):
    """Configuration generation failed (ambiguous source, unsupported input or validation error)."""

    def __init__(self, message: str, *, ambiguities=None):
        super().__init__(message)
        self.ambiguities = list(ambiguities or [{'message': message}])

def _fail(message: str, **details):
    raise InitConfigError(message, ambiguities=[{'message': message, **details}])

def _slug(name: str) -> str:
    value = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
    if not value:
        _fail(f'cannot derive slug from name {name!r}')
    return value

def _asset_prefix(name: str) -> str:
    value = re.sub(r'[^A-Za-z0-9]', '', name)
    if not value:
        _fail(f'cannot derive Unity asset prefix from character name {name!r}')
    return value

def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except Exception:
        return str(path)

def _sha(path: Path) -> str:
    return sha256_file(Path(path))