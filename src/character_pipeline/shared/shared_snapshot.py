"""Shared project snapshot, drift detection and collision registry."""
from __future__ import annotations

import fnmatch
import json
from pathlib import Path

from character_pipeline.core.util import sha256_file
from character_pipeline.shared.shared_common import COSTUME_MANIFEST_DIR, FOLDER_META_KIND, MIGRATION_DIR, STAGING_DIR, UNITY_IGNORED_DIRS, UNITY_IGNORED_FILES, SharedProjectError, _extract_guid, _is_folder_meta, _project_path, _require_initialized
from character_pipeline.shared.shared_avatar_setup import is_avatar_setup_config_path


def _is_unity_character_artifact(rel: str) -> bool:
    """Unity/VRChat-owned character assets whose bytes may change on import/save."""
    return rel.startswith('Assets/Characters/') and (rel.endswith('.prefab') or rel.endswith('.fbx.meta'))


def _is_unity_character_material(rel: str) -> bool:
    return rel.startswith('Assets/Characters/') and rel.endswith('.mat')


def _is_generated_avatar_setup_report(rel: str) -> bool:
    return rel.startswith('Reports/avatar_setup/')

class ProjectSnapshot:
    """Single-walk index of a shared project with lazy hash/text/guid caches.

    One snapshot is created per operation; files are enumerated once while
    excluding Unity-generated top-level directories. All validation/drift views
    reuse the same snapshot while it remains valid for that locked operation.
    """

    def __init__(self, project: Path):
        self.project = Path(project).resolve()
        self._paths = {}
        self._sha = {}
        self._text = {}
        self._guid = {}
        if self.project.is_dir():
            for p in sorted(self.project.rglob('*')):
                if not p.is_file():
                    continue
                rel = p.relative_to(self.project).as_posix()
                parts = rel.split('/')
                if parts and parts[0] in UNITY_IGNORED_DIRS:
                    continue
                if any(fnmatch.fnmatch(p.name, pattern) for pattern in UNITY_IGNORED_FILES):
                    continue
                if _is_generated_avatar_setup_report(rel):
                    continue
                self._paths[rel] = p
        self._sorted = sorted(self._paths)

    def paths(self) -> list[str]:
        return list(self._sorted)

    def exists(self, rel: str) -> bool:
        return rel in self._paths

    def path(self, rel: str) -> Path:
        return self._paths[rel]

    def drift_paths(self) -> list[str]:
        return [
            rel for rel in self._sorted
            if not rel.startswith('Pipeline/')
            and not rel.endswith('.tmp')
            and rel.split('/', 1)[0] != 'Pipeline'
        ]

    def sha256(self, rel: str) -> str:
        if rel not in self._sha:
            self._sha[rel] = sha256_file(self._paths[rel])
        return self._sha[rel]

    def text(self, rel: str) -> str:
        if rel not in self._text:
            self._text[rel] = self._paths[rel].read_text(encoding='utf-8', errors='replace')
        return self._text[rel]

    def guid(self, rel: str) -> str | None:
        if rel not in self._guid:
            self._guid[rel] = _extract_guid(self.text(rel)) if rel.endswith(('.meta', '.asset')) else None
        return self._guid[rel]


def _project_files(project: Path, snapshot: ProjectSnapshot | None = None) -> list[str]:
    snap = snapshot or ProjectSnapshot(project)
    return snap.drift_paths()

def _read_json_manifest(snap: ProjectSnapshot, rel: str, *, kind: str, id_key: str) -> dict:
    corrupt_code = f'CORRUPT_{kind.upper()}_MANIFEST'
    invalid_code = f'INVALID_{kind.upper()}_MANIFEST'
    try:
        data = json.loads(snap.text(rel))
    except Exception as exc:
        raise SharedProjectError(
            f'corrupt {kind} manifest {rel}: invalid JSON: {exc}',
            details={'code': corrupt_code, 'path': rel, 'reason': 'invalid_json', 'error': str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise SharedProjectError(
            f'invalid {kind} manifest {rel}: expected JSON object',
            details={'code': invalid_code, 'path': rel, 'reason': 'expected_object'},
        )
    record_id = data.get(id_key)
    if not isinstance(record_id, str) or not record_id:
        raise SharedProjectError(
            f'invalid {kind} manifest {rel}: missing or invalid {id_key}',
            details={'code': invalid_code, 'path': rel, 'reason': 'missing_id', 'id_key': id_key},
        )
    expected_id = Path(rel).stem
    if record_id != expected_id:
        raise SharedProjectError(
            f'invalid {kind} manifest {rel}: {id_key} {record_id!r} does not match filename {expected_id!r}',
            details={'code': invalid_code, 'path': rel, 'reason': 'filename_mismatch',
                     'id_key': id_key, 'value': record_id, 'expected': expected_id},
        )
    return data


def _read_manifests(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    out = {}
    snap = snapshot or ProjectSnapshot(project)
    for rel in snap.paths():
        if not rel.startswith(COSTUME_MANIFEST_DIR + '/') or not rel.endswith('.json'):
            continue
        if len(rel[len(COSTUME_MANIFEST_DIR) + 1:].split('/')) != 1:
            continue
        m = _read_json_manifest(snap, rel, kind='costume', id_key='shared_id')
        out[m['shared_id']] = m
    return out


def _read_migrations(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    out = {}
    snap = snapshot or ProjectSnapshot(project)
    for rel in snap.paths():
        if not rel.startswith(MIGRATION_DIR + '/') or not rel.endswith('.json'):
            continue
        if len(rel[len(MIGRATION_DIR) + 1:].split('/')) != 1:
            continue
        m = _read_json_manifest(snap, rel, kind='migration', id_key='costume_id')
        out[m['costume_id']] = m
    return out

def _is_vrchat_package_path(rel: str) -> bool:
    """VRChat Creator Companion / VPM managed package files."""
    if rel.startswith('Packages/'):
        rest = rel[len('Packages/'):]
        if rest.startswith('com.vrchat'):
            return True
        return rest in ('manifest.json', 'vpm-manifest.json', 'vpm-lock.json', '.gitignore')
    for prefix in ('Assets/VRCSDK/', 'Assets/VRChatExamples/', 'Assets/Plugins/VRCSDK/'):
        if rel.startswith(prefix):
            return True
    return rel in ('Assets/VRCSDK', 'Assets/VRChatExamples', 'Assets/Plugins/VRCSDK')


def _classify_forbidden(rel: str, *, guid_changed=False) -> str:
    if guid_changed:
        return 'guid'
    if rel.endswith(('.mat', '.mat.meta')):
        return 'material'
    if rel.endswith(('.cs', '.cs.meta')):
        return 'code'
    if rel.endswith(('.shader', '.shader.meta', '.cginc', '.cginc.meta')):
        return 'shader'
    if rel.endswith('.meta'):
        return 'import_settings'
    if rel.startswith('ProjectSettings/'):
        return 'projectsettings'
    return 'unexpected_change'


def check_project_drift(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    project = _project_path(project)
    snap = snapshot or ProjectSnapshot(project)
    shared_manifest = _require_initialized(project)
    expected = {}
    for rel, rec in (shared_manifest.get('shared_payload') or {}).items():
        expected[rel] = {'sha256': rec['sha256'], 'guid': rec.get('guid'), 'kind': rec.get('kind'),
                         'owner': 'shared', 'asset_kind': rec.get('asset_kind')}
    for rel, rec in (shared_manifest.get('project_files') or {}).items():
        expected[rel] = {'sha256': rec.get('sha256'), 'guid': rec.get('guid'), 'kind': rec.get('kind', 'project_file'), 'owner': 'project'}
    manifests = _read_manifests(project, snapshot=snap)
    for cid, m in sorted(manifests.items()):
        for rel, rec in (m.get('files') or {}).items():
            expected[rel] = {'sha256': rec.get('sha256'), 'guid': rec.get('guid'), 'kind': rec.get('kind'),
                             'owner': cid, 'variant': rec.get('variant')}
    current = set(snap.drift_paths())
    allowed = []
    forbidden = []
    # current files
    for rel in sorted(current):
        guid = snap.guid(rel) if rel.endswith(('.meta', '.asset')) else None
        is_folder_meta = _is_folder_meta(project, rel)
        if rel in expected:
            exp = expected[rel]
            cur_sha = snap.sha256(rel)
            if cur_sha == exp['sha256']:
                continue
            # Modified tracked file.
            if rel.endswith('.meta') and exp.get('guid') and guid != exp.get('guid'):
                forbidden.append({'path': rel, 'category': 'guid',
                                  'detail': f"GUID changed {exp.get('guid')} -> {guid}"})
                continue
            if rel.startswith('ProjectSettings/') or rel == 'Packages/packages-lock.json':
                allowed.append({'path': rel, 'category': 'projectsettings' if rel.startswith('ProjectSettings/') else 'packages_lock',
                                'detail': 'expected Unity rewrite allowed'})
                continue
            if _is_unity_character_artifact(rel):
                allowed.append({'path': rel, 'category': 'prefab_asset' if rel.endswith('.prefab') else 'fbx_import_settings',
                                'detail': 'Unity/VRChat avatar asset change allowed'})
                continue
            if _is_unity_character_material(rel):
                allowed.append({'path': rel, 'category': 'unity_material',
                                'detail': 'Unity/VRChat material asset change allowed'})
                continue
            if _is_vrchat_package_path(rel):
                allowed.append({'path': rel, 'category': 'vrchat_package',
                                'detail': 'VRChat/VPM package file change allowed'})
                continue
            if is_avatar_setup_config_path(rel):
                allowed.append({'path': rel, 'category': 'avatar_setup_config',
                                'detail': 'user-editable Avatar Setup config change allowed'})
                continue
            if is_folder_meta:
                allowed.append({'path': rel, 'category': 'folder_meta', 'detail': 'folder .meta rewrite allowed'})
                continue
            if exp.get('kind') == 'debug_scene':
                if exp.get('guid') and rel.endswith('.meta'):
                    forbidden.append({'path': rel, 'category': 'guid', 'detail': 'scene .meta changed'})
                else:
                    allowed.append({'path': rel, 'category': 'debug_scene',
                                    'detail': 're-saved debug scene allowed'})
                continue
            forbidden.append({'path': rel, 'category': _classify_forbidden(rel),
                              'detail': f'modified tracked file ({exp["sha256"][:12]} -> {cur_sha[:12]})'})
        else:
            # Untracked/current new file.
            if rel.startswith('ProjectSettings/') or rel == 'Packages/packages-lock.json':
                allowed.append({'path': rel, 'category': 'projectsettings' if rel.startswith('ProjectSettings/') else 'packages_lock',
                                'detail': 'expected Unity file allowed'})
                continue
            if _is_vrchat_package_path(rel):
                allowed.append({'path': rel, 'category': 'vrchat_package',
                                'detail': 'VRChat/VPM package file addition allowed'})
                continue
            if rel.startswith('Packages/'):
                allowed.append({'path': rel, 'category': 'unity_package',
                                'detail': 'untracked Unity package-manager file addition allowed'})
                continue
            if is_avatar_setup_config_path(rel):
                allowed.append({'path': rel, 'category': 'avatar_setup_config',
                                'detail': 'user Avatar Setup config file allowed'})
                continue
            if is_folder_meta:
                allowed.append({'path': rel, 'category': 'folder_meta_added',
                                'detail': 'folder .meta added/allowed'})
                continue
            if rel.startswith('Assets/Characters/') and '/Debug/Scenes/' in rel and rel.endswith('.unity'):
                # Added debug scene is unexpected (not a re-save of an owned scene).
                forbidden.append({'path': rel, 'category': 'unexpected_file', 'detail': 'unexpected new debug scene'})
            else:
                forbidden.append({'path': rel, 'category': 'unexpected_file', 'detail': 'unexpected new file'})
    # expected tracked files missing
    for rel in sorted(set(expected) - current):
        p = project / rel
        # Folder meta removal is allowed as an expected folder meta change.
        if rel.endswith('.meta'):
            # Was it a folder meta in expected? check if sibling directory exists/expected kind
            if expected[rel].get('kind') == FOLDER_META_KIND or (project / rel[:-5]).is_dir():
                allowed.append({'path': rel, 'category': 'folder_meta_removed', 'detail': 'folder .meta removal allowed'})
                continue
        if rel.startswith('ProjectSettings/'):
            allowed.append({'path': rel, 'category': 'projectsettings', 'detail': 'ProjectSettings removed/changed by Unity allowed'})
            continue
        if rel == 'Packages/packages-lock.json':
            allowed.append({'path': rel, 'category': 'packages_lock', 'detail': 'packages-lock changed by Unity allowed'})
            continue
        if _is_vrchat_package_path(rel):
            allowed.append({'path': rel, 'category': 'vrchat_package',
                            'detail': 'VRChat/VPM package file removal allowed'})
            continue
        if is_avatar_setup_config_path(rel):
            allowed.append({'path': rel, 'category': 'avatar_setup_config',
                            'detail': 'user-removed Avatar Setup config allowed'})
            continue
        forbidden.append({'path': rel, 'category': _classify_forbidden(rel), 'detail': 'tracked file missing'})
    return {
        'allowed_unity_changes': allowed,
        'forbidden_changes': forbidden,
        'status': 'FAILED' if forbidden else 'PASSED',
    }


def _drift_error_message(drift: dict) -> str:
    lines = ['shared project has unexpected changes; refusing to continue:']
    for f in drift.get('forbidden_changes', []):
        lines.append(f"  [{f['category']}] {f['path']}: {f['detail']}")
    return '\n'.join(lines)


def _assert_clean_drift(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    drift = check_project_drift(project, snapshot=snapshot)
    if drift['forbidden_changes']:
        raise SharedProjectError(_drift_error_message(drift), differences=drift['forbidden_changes'], details=drift)
    return drift

def _all_meta_guids(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    out = {}
    snap = snapshot or ProjectSnapshot(project)
    for rel in snap.paths():
        if not rel.startswith('Assets/') or not rel.endswith('.meta'):
            continue
        g = snap.guid(rel)
        if g:
            out[rel] = g
    return out


def _resources_keys(project: Path, *, snapshot: ProjectSnapshot | None = None) -> dict:
    out = {}
    snap = snapshot or ProjectSnapshot(project)
    for rel in snap.paths():
        if not rel.startswith('Assets/') or rel.endswith('.meta'):
            continue
        if '/Resources/' not in '/' + rel:
            continue
        after = rel.split('/Resources/', 1)[1]
        # resource key excludes extension
        key = after.rsplit('.', 1)[0]
        out.setdefault(key, []).append(rel)
    return out

def _existing_registry(project: Path, exclude_costume: str | None = None, *, snapshot: ProjectSnapshot | None = None) -> dict:
    paths = {}
    guids = {}
    names = {}
    resources = {}
    snap = snapshot or ProjectSnapshot(project)
    # Actual files under Assets (excluding target costume folder when replacing).
    for rel in snap.paths():
        if not rel.startswith('Assets/'):
            continue
        if exclude_costume and (rel.startswith(f'Assets/Characters/{exclude_costume}/')
                                or rel == f'Assets/Characters/{exclude_costume}.meta'):
            continue
        paths[rel.casefold()] = rel
        if rel.endswith('.meta'):
            g = snap.guid(rel)
            if g:
                guids[g] = rel
        if '/Resources/' in '/' + rel and not rel.endswith('.meta'):
            key = rel.split('/Resources/', 1)[1].rsplit('.', 1)[0]
            resources[key] = rel
    shared_manifest = _require_initialized(project)
    for rel, rec in (shared_manifest.get('shared_payload') or {}).items():
        if rel.endswith('.meta') and rec.get('guid'):
            guids.setdefault(rec['guid'], rel)
        # include shared payload main files/guids even if scanning covers
    for cid, m in _read_manifests(project, snapshot=snap).items():
        if cid == exclude_costume:
            continue
        for rel, rec in (m.get('files') or {}).items():
            paths.setdefault(rel.casefold(), rel)
            if rel.endswith('.meta') and rec.get('guid'):
                guids.setdefault(rec['guid'], rel)
        for nm in m.get('names', []):
            names.setdefault(nm, cid)
        for key in m.get('resources', []):
            resources.setdefault(key, cid)
    retired = {}
    for mid, mig in _read_migrations(project, snapshot=snap).items():
        for g in mig.get('retired_legacy_guids', []):
            retired.setdefault(g, mid)
    return {'paths': paths, 'guids': guids, 'names': names, 'resources': resources, 'retired': retired}


def _preflight_collisions(project: Path, candidate: dict, *, snapshot: ProjectSnapshot | None = None) -> list[dict]:
    cid = candidate['shared_id']
    reg = _existing_registry(project, exclude_costume=cid, snapshot=snapshot)
    problems = []
    for rel, rec in sorted(candidate['files'].items()):
        if rel.casefold() in reg['paths'] and reg['paths'][rel.casefold()] != rel:
            problems.append({'type': 'path', 'path': rel, 'detail': f"path collides with {reg['paths'][rel.casefold()]}"})
        elif rel.casefold() in reg['paths']:
            problems.append({'type': 'path', 'path': rel, 'detail': f"path already owned by {reg['paths'][rel.casefold()]}"})
        if rel.endswith('.meta'):
            g = rec.get('guid')
            if g:
                if g in reg['guids']:
                    problems.append({'type': 'guid', 'path': rel, 'guid': g,
                                     'detail': f"GUID collides with {reg['guids'][g]}"})
                if g in reg['retired']:
                    problems.append({'type': 'guid', 'path': rel, 'guid': g,
                                     'detail': f"retired legacy GUID reused (owner {reg['retired'][g]})"})
    seen_guids = {}
    for rel, rec in sorted(candidate['files'].items()):
        if rel.endswith('.meta') and rec.get('guid'):
            g = rec['guid']
            if g in seen_guids:
                problems.append({'type': 'guid', 'path': rel, 'guid': g,
                                 'detail': f"duplicate GUID within candidate (also {seen_guids[g]})"})
            seen_guids[g] = rel
    for nm in candidate.get('names', []):
        if nm in reg['names']:
            problems.append({'type': 'name', 'name': nm,
                             'detail': f"name collides with costume {reg['names'][nm]}"})
    for key in candidate.get('resources', []):
        if not key.startswith(cid + '/'):
            problems.append({'type': 'resources', 'key': key, 'detail': 'Resources key must start with <shared_id>/'})
        if key in reg['resources']:
            problems.append({'type': 'resources', 'key': key,
                             'detail': f"Resources key collides with {reg['resources'][key]}"})
    return problems


def _collision_error(problems: list[dict]) -> str:
    lines = ['shared project collision check failed:']
    for p in problems[:80]:
        target = p.get('path') or p.get('key') or p.get('name') or p.get('guid')
        lines.append(f"  [{p['type']}] {target}: {p.get('detail')}")
    return '\n'.join(lines)