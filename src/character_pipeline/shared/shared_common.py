"""Shared project constants, error type, locking and path helpers."""
from __future__ import annotations

import hashlib
import re
from contextlib import contextmanager
from pathlib import Path

from character_pipeline.core.errors import PipelineError
from character_pipeline.core.locking import ProjectLockError, project_lock, target_state_digest
from character_pipeline.runner import WORK_PROFILE_CANDIDATE_ASSETS
from character_pipeline.core.util import ROOT, read_json, resolve_user_path, workspace_root, resource_path

SHARED_NAMESPACE = 'CharacterPipeline'
SHARED_CODE_ROOT = 'Assets/CharacterPipeline'
SHARED_PAYLOAD_VERSION = 'm14-shared-v1'
PREFAB_LAYOUT_VERSION = 2
UNITY_AVATAR_SETUP_VERSION = '1.1.0'
UNITY_AVATAR_SETUP_CODE_DIR = f'{SHARED_CODE_ROOT}/Editor/UnityAvatarSetup'
SHARED_FEATURES = ('unity_avatar_setup',)
CANDIDATE_WORK_PROFILE = WORK_PROFILE_CANDIDATE_ASSETS
CANDIDATE_WORK_STAGES = ('01_discovery', '02_analysis', '03_geometry', '04_materials', '05_animation')
WORK_CACHE_SCHEMA_VERSION = 3
SOURCE_SNAPSHOT_FILENAME = 'source_snapshot.json'
SOURCE_SNAPSHOT_SCHEMA_VERSION = 1
SHARED_STATE_DIR = 'Pipeline'
SHARED_MANIFEST = 'Pipeline/shared_project.json'
COSTUME_MANIFEST_DIR = 'Pipeline/costumes'
MIGRATION_DIR = 'Pipeline/migration'
VALIDATION_REPORT = 'Pipeline/validation/shared_validation.json'
UPGRADE_BACKUP_DIR = 'Pipeline/backups'
STAGING_DIR = 'Pipeline/staging'
DEFAULT_SHARED_TEMPLATES = resource_path('templates')

UNITY_IGNORED_DIRS = {'Library', 'Temp', 'Logs', 'UserSettings', 'obj', '.git', 'MemoryCaptures', 'Recordings', '.vs', '.vscode', '.idea'}
UNITY_IGNORED_FILES = {'*.csproj', '*.sln', '*.user', '*.suo'}
FOLDER_META_KIND = 'folder_meta'
STATUS_VALUES = ('PASSED', 'FAILED', 'DISABLED', 'NOT_APPLICABLE', 'NOT_TESTED')

class SharedProjectError(PipelineError):
    def __init__(self, message: str, *, differences=None, details=None):
        super().__init__(message)
        self.differences = list(differences or [])
        self.details = details or {}


def _fail(message: str, **details):
    raise SharedProjectError(message, details=details)


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _rel(project: Path, path: Path) -> str:
    return Path(path).resolve().relative_to(Path(project).resolve()).as_posix()

def _project_path(project, workspace=None) -> Path:
    if project is None or str(project) == '':
        return workspace_root(workspace) / 'projects' / 'shared_unity_project'
    return resolve_user_path(project)

def unity_lock_path(project: Path) -> Path:
    return Path(project) / 'Temp/UnityLockfile'

def assert_not_locked(project: Path, operation: str):
    lock = unity_lock_path(project)
    if lock.exists():
        raise SharedProjectError(
            f'refusing to {operation}: Unity project appears open '
            f'(Temp/UnityLockfile exists: {lock}). Close Unity and retry.')

@contextmanager
def _project_mutation_lock(project: Path, operation: str, *, workspace=None, timeout: float = 0.0):
    try:
        with project_lock(project, operation, workspace=workspace, timeout=timeout) as metadata:
            yield metadata
    except ProjectLockError as exc:
        raise SharedProjectError(
            str(exc),
            details={'code': 'PROJECT_BUSY', 'operation': operation,
                     'target': exc.target, 'lock_path': exc.lock_path, 'holder': exc.holder},
        ) from exc

def _shared_state_digest(project: Path) -> str:
    return target_state_digest(project, ignore_top_dirs=UNITY_IGNORED_DIRS,
                               ignore_prefixes=(STAGING_DIR,))

def _require_initialized(project: Path):
    manifest = project / SHARED_MANIFEST
    if not manifest.is_file():
        _fail(f'shared project is not initialized: missing {SHARED_MANIFEST} in {project}')
    try:
        data = read_json(manifest)
    except Exception as exc:
        raise SharedProjectError(
            f'corrupt shared project manifest {SHARED_MANIFEST}: invalid JSON: {exc}',
            details={'code': 'CORRUPT_SHARED_MANIFEST', 'path': SHARED_MANIFEST,
                     'reason': 'invalid_json', 'error': str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise SharedProjectError(
            f'invalid shared project manifest {SHARED_MANIFEST}: expected JSON object',
            details={'code': 'INVALID_SHARED_MANIFEST', 'path': SHARED_MANIFEST,
                     'reason': 'expected_object'},
        )
    return data

def _is_folder_meta(project: Path, rel: str) -> bool:
    if not rel.endswith('.meta'):
        return False
    sibling = project / rel[:-5]
    return sibling.is_dir()

def _extract_guid(text: str) -> str | None:
    m = re.search(r'^guid: ([0-9a-f]{32})$', text, re.M)
    return m.group(1) if m else None