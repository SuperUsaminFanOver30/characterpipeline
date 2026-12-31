"""Shared project semantic validation and validation cache helpers."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from character_pipeline.configuration.config import load_config
from character_pipeline.core.util import ROOT, compile_forbidden_token_matcher, json_hash, read_json, sha256_file, workspace_root, write_json, templates_root
from character_pipeline.shared.shared_common import FOLDER_META_KIND, PREFAB_LAYOUT_VERSION, SHARED_CODE_ROOT, STATUS_VALUES, UNITY_AVATAR_SETUP_VERSION, VALIDATION_REPORT, _is_folder_meta, _project_path, _require_initialized
from character_pipeline.shared.shared_avatar_setup import AVATAR_SETUP_CONFIG_KIND, is_avatar_setup_config_path
from character_pipeline.shared.shared_manifests import _shared_payload_digest
from character_pipeline.shared.shared_snapshot import ProjectSnapshot, _all_meta_guids, _drift_error_message, _is_unity_character_artifact, _is_unity_character_material, _read_manifests, _read_migrations, _resources_keys, check_project_drift

def _check_status(name: str, ok: bool, details=None):
    return {'name': name, 'status': 'PASSED' if ok else 'FAILED', 'details': details or {}}


VALIDATION_CACHE_SCHEMA_VERSION = 1
_VALIDATOR_SEMANTIC_VERSION_CACHE = None


def _validator_semantic_cache_version() -> str:
    global _VALIDATOR_SEMANTIC_VERSION_CACHE
    if _VALIDATOR_SEMANTIC_VERSION_CACHE is None:
        parts = []
        package_root = Path(__file__).resolve().parents[1]
        for rel in ('shared/shared_validation.py', 'stages/validation.py'):
            parts.append(sha256_file(package_root / rel))
        _VALIDATOR_SEMANTIC_VERSION_CACHE = hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()
    return _VALIDATOR_SEMANTIC_VERSION_CACHE


def _semantic_validation_cache_key(manifest: dict, shared_payload_digest: str, *,
                                   config_hash: str | None = None,
                                   validator_version_fn=None) -> str:
    version_fn = validator_version_fn or _validator_semantic_cache_version
    return json_hash({
        'schema_version': VALIDATION_CACHE_SCHEMA_VERSION,
        'costume_manifest_sha': json_hash(manifest),
        'shared_payload_digest': shared_payload_digest,
        'config_hash': manifest.get('config_hash') if config_hash is None else config_hash,
        'validator_code_version': version_fn(),
    })


def _default_validation_cache_path(project: Path) -> Path:
    digest = hashlib.sha256(str(Path(project).resolve()).encode('utf-8')).hexdigest()
    return workspace_root() / 'cache' / 'shared_validation' / f'{digest}.json'


def _load_validation_cache(path: Path) -> dict:
    if not Path(path).is_file():
        return {}
    try:
        data = read_json(path)
    except Exception:
        return {}
    if (not isinstance(data, dict)
            or data.get('schema_version') != VALIDATION_CACHE_SCHEMA_VERSION
            or not isinstance(data.get('entries'), dict)):
        return {}
    return data['entries']


def _save_validation_cache(path: Path, entries: dict) -> None:
    write_json(Path(path), {'schema_version': VALIDATION_CACHE_SCHEMA_VERSION, 'entries': entries})

def validate_shared_project(project, *, costume_id: str | None = None, write_report: bool = False,
                            snapshot: ProjectSnapshot | None = None,
                            use_validation_cache: bool = False,
                            validation_cache_path: Path | None = None,
                            load_config_fn=None, cache_key_fn=None) -> dict:
    load_cfg = load_config_fn or load_config
    semantic_cache_key = cache_key_fn or _semantic_validation_cache_key
    project = _project_path(project)
    snap = snapshot or ProjectSnapshot(project)
    shared_manifest = _require_initialized(project)
    drift = check_project_drift(project, snapshot=snap)
    checks = []
    skipped = []
    issues = []
    forbidden = drift.get('forbidden_changes', [])
    checks.append(_check_status('project_drift_and_unity_changes', not forbidden, {
        'forbidden_changes': forbidden,
        'allowed_unity_changes': drift.get('allowed_unity_changes', []),
        'message': _drift_error_message(drift) if forbidden else 'no forbidden changes',
    }))
    if forbidden:
        issues.extend(forbidden)
    # Shared payload / code layout
    payload = shared_manifest.get('shared_payload', {})
    payload_problems = []
    for rel, rec in sorted(payload.items()):
        if not snap.exists(rel):
            payload_problems.append(f'missing shared payload file {rel}')
            continue
        if snap.sha256(rel) != rec.get('sha256'):
            payload_problems.append(f'shared payload differs {rel}')
    payload_digest = _shared_payload_digest(payload)
    if shared_manifest.get('shared_payload_digest') != payload_digest:
        payload_problems.append('shared payload digest/manifest mismatch')
    checks.append(_check_status('shared_payload_integrity', not payload_problems, {'issues': payload_problems}))
    issues.extend(payload_problems)
    # Namespace / editor placement / shader source gates
    runtime_dir = project / SHARED_CODE_ROOT / 'Runtime'
    editor_dir = project / SHARED_CODE_ROOT / 'Editor'
    shader_dir = project / SHARED_CODE_ROOT / 'Shaders'
    layout_problems = []
    if not runtime_dir.is_dir() or not editor_dir.is_dir() or not shader_dir.is_dir():
        layout_problems.append('missing shared runtime/editor/shader directory')
    ctrl_rel = f'{SHARED_CODE_ROOT}/Runtime/CharacterPrototypeController.cs'
    val_rel = f'{SHARED_CODE_ROOT}/Editor/CharacterEditorValidator.cs'
    if not snap.exists(ctrl_rel):
        layout_problems.append('missing shared CharacterPrototypeController.cs')
    else:
        ct = snap.text(ctrl_rel)
        if 'namespace CharacterPipeline' not in ct or 'class CharacterPrototypeController' not in ct:
            layout_problems.append('shared controller namespace/class mismatch')
        if 'materialMappingResourcePath' not in ct or 'LoadFromResources(materialMappingResourcePath)' not in ct:
            layout_problems.append('shared controller does not use configurable mapping resource path')
    if not snap.exists(val_rel):
        layout_problems.append('missing shared Editor validator')
    else:
        vt = snap.text(val_rel)
        for token in ('RunBatch', 'RunFromMenu', 'DISABLED', 'NOT_APPLICABLE', 'NOT_TESTED', 'EditorBuildSettings.scenes'):
            if token not in vt:
                layout_problems.append(f'shared validator missing {token}')
    if 'unity_avatar_setup' in (shared_manifest.get('shared_features') or []):
        setup_dir = f'{SHARED_CODE_ROOT}/Editor/UnityAvatarSetup'
        for name in ('AvatarSetupConfig.cs', 'AvatarSetupReport.cs', 'HumanoidBoneMapper.cs',
                     'HumanoidAvatarConfigurator.cs', 'VRChatSdkAdapter.cs',
                     'VRChatAvatarDescriptorConfigurator.cs', 'AvatarSetupAutomation.cs',
                     'AvatarSetupContextMenus.cs', 'AvatarSetupSelfTests.cs'):
            rel = f'{setup_dir}/{name}'
            if not snap.exists(rel):
                layout_problems.append(f'missing shared Unity Avatar Setup file {name}')
                continue
            txt = snap.text(rel)
            if 'namespace UnityAvatarSetup.Editor' not in txt:
                layout_problems.append(f'Unity Avatar Setup namespace mismatch: {name}')
        for shared_name in ('CharacterAvatarSetupBridge.cs', 'CharacterModelImportSettings.cs',
                            'CharacterVRChatPipelineManager.cs'):
            rel_bridge = f'{SHARED_CODE_ROOT}/Editor/{shared_name}'
            if not snap.exists(rel_bridge):
                layout_problems.append(f'missing shared {shared_name}')
            elif shared_name != 'CharacterAvatarSetupBridge.cs':
                txt_bridge = snap.text(rel_bridge)
                if 'namespace CharacterPipeline.EditorTools' not in txt_bridge:
                    layout_problems.append(f'shared namespace mismatch: {shared_name}')
        expected_setup_version = UNITY_AVATAR_SETUP_VERSION
        if shared_manifest.get('unity_avatar_setup_version') != expected_setup_version:
            layout_problems.append(f"unexpected unity_avatar_setup_version {shared_manifest.get('unity_avatar_setup_version')!r}")
    for rel in snap.paths():
        if not rel.endswith('.cs'):
            continue
        if rel.startswith(f'{SHARED_CODE_ROOT}/Editor/'):
            continue
        if rel.startswith('Assets/Characters/'):
            layout_problems.append(f'per-costume C# code not allowed (shared code only): {rel}')
        if rel.startswith(f'{SHARED_CODE_ROOT}/Runtime/') and 'using UnityEditor' in snap.text(rel):
            layout_problems.append(f'Editor code under Runtime: {rel}')
    checks.append(_check_status('shared_code_layout_and_editor_only_tools', not layout_problems, {'issues': layout_problems}))
    issues.extend(layout_problems)
    # Shared shader source gates
    from character_pipeline.stages import validation as V
    sh = V.check_shader_sources(shader_dir) if shader_dir.is_dir() else {'shader_count': 0, 'spec_color_redeclaration_free': False,
        'fragment_return_semantics_ok': False, 'shared_neutral_include_ok': False, 'outline_position_clip_space': False,
        'outline_old_object_space_extrusion_present': False}
    shader_ok = (bool(sh.get('spec_color_redeclaration_free')) and bool(sh.get('fragment_return_semantics_ok'))
                 and bool(sh.get('shared_neutral_include_ok')) and bool(sh.get('outline_position_clip_space'))
                 and not bool(sh.get('outline_old_object_space_extrusion_present')))
    checks.append(_check_status('shared_shader_source_gates', shader_ok, sh))
    if not shader_ok:
        issues.append('shared shader source gates failed')
    # Per-costume shared copies of shaders/code check
    copy_problems = []
    for rel in snap.paths():
        if not rel.startswith('Assets/Characters/'):
            continue
        p = snap.path(rel)
        if p.suffix in ('.cs', '.shader', '.cginc') or p.name == 'CharacterCommon.cginc':
            copy_problems.append('per-costume duplicated code/shader: ' + rel)
    checks.append(_check_status('no_per_costume_runtime_editor_shader_copies', not copy_problems, {'issues': copy_problems}))
    issues.extend(copy_problems)
    # GUID uniqueness & resources/path/name registry
    meta_guids = _all_meta_guids(project, snapshot=snap)
    guid_by_value = {}
    guid_collisions = []
    for rel, g in sorted(meta_guids.items()):
        asset_path = rel[:-5] if rel.endswith('.meta') else rel
        if g in guid_by_value:
            guid_collisions.append({'guid': g, 'paths': [guid_by_value[g], asset_path]})
        else:
            guid_by_value[g] = asset_path
    checks.append(_check_status('unique_asset_guids', not guid_collisions, {'collisions': guid_collisions}))
    issues.extend(guid_collisions)
    res_keys = _resources_keys(project, snapshot=snap)
    res_collisions = {k: v for k, v in res_keys.items() if len(v) > 1}
    checks.append(_check_status('unique_resources_keys', not res_collisions, {'collisions': res_collisions}))
    issues.extend(res_collisions)
    manifests = _read_manifests(project, snapshot=snap)
    migrations = _read_migrations(project, snapshot=snap)
    installed = sorted(manifests)
    target_ids = [costume_id] if costume_id else installed
    if costume_id and costume_id not in manifests:
        issues.append(f'costume not installed: {costume_id}')
    validation_cache = {}
    validation_cache_path_obj = None
    cache_dirty = False
    if use_validation_cache:
        validation_cache_path_obj = (Path(validation_cache_path) if validation_cache_path is not None
                                     else _default_validation_cache_path(project))
        validation_cache = _load_validation_cache(validation_cache_path_obj)
    # path / name registry collisions on manifests
    name_owner = {}
    path_owner = {}
    name_collisions = []
    path_collisions = []
    for mid, m in sorted(manifests.items()):
        for rel in sorted((m.get('files') or {})):
            cf = rel.casefold()
            if cf in path_owner and path_owner[cf] != mid:
                path_collisions.append({'path': rel, 'owners': [path_owner[cf], mid]})
            path_owner[cf] = mid
        for nm in m.get('names', []):
            if nm in name_owner and name_owner[nm] != mid:
                name_collisions.append({'name': nm, 'owners': [name_owner[nm], mid]})
            name_owner[nm] = mid
        if m.get('shared_id') != mid:
            issues.append(f'manifest id mismatch {mid}')
    retired_guids = set()
    for mid, mig in migrations.items():
        retired_guids.update(mig.get('retired_legacy_guids', []))
    retired_reuse = sorted(set(meta_guids.values()) & retired_guids)
    checks.append(_check_status('unique_paths_names_and_no_retired_guid_reuse',
                                not name_collisions and not path_collisions and not retired_reuse,
                                {'name_collisions': name_collisions, 'path_collisions': path_collisions,
                                 'retired_guid_reuse': retired_reuse}))
    issues.extend(name_collisions or [])
    issues.extend(path_collisions or [])
    issues.extend(retired_reuse)
    # Debug scenes out of build settings
    ebs_rel = 'ProjectSettings/EditorBuildSettings.asset'
    build_text = snap.text(ebs_rel) if snap.exists(ebs_rel) else ''
    build_problems = []
    debug_scene_rels = []
    for mid, m in sorted(manifests.items()):
        for rel, rec in (m.get('files') or {}).items():
            if rec.get('kind') == 'debug_scene':
                debug_scene_rels.append(rel)
                if rel in build_text:
                    build_problems.append({'path': rel, 'reason': 'debug scene appears in EditorBuildSettings'})
                pg = meta_guids.get(rel + '.meta')
                if pg and pg in build_text:
                    build_problems.append({'path': rel, 'reason': 'debug scene GUID appears in EditorBuildSettings'})
    if 'Debug/Scenes/' in build_text:
        build_problems.append({'reason': 'EditorBuildSettings references Debug/Scenes'})
    checks.append(_check_status('debug_scenes_excluded_from_builds', not build_problems, {'issues': build_problems, 'debug_scene_count': len(debug_scene_rels)}))
    issues.extend(build_problems)
    # Per-costume checks
    from character_pipeline.source import shader_registry as _sr
    builtin_material_shader_lines = _sr.builtin_material_shader_lines(
        templates_root() / 'shaders')
    shared_payload_shader_guids = {
        rec.get('guid') for rel, rec in payload.items()
        if rel.endswith('.meta') and rec.get('asset_kind') == 'shader' and rec.get('guid')
    }
    for mid in target_ids:
        m = manifests.get(mid)
        if not m:
            continue
        c_issues = []
        folder = f'Assets/Characters/{mid}'
        active = set(m.get('active_variants', []))
        states = m.get('variant_states', {})
        # variant scope files
        base_state = states.get('base', {}).get('state', 'HQ_ONLY')
        variant_checks = {
            'hq': {'status': 'ENABLED'},
            'base': {'status': base_state, 'source_available': states.get('base', {}).get('source_available')},
        }
        if base_state == 'BASE_DISABLED':
            skipped.append({'costume_id': mid, 'name': 'base_variant_checks', 'status': 'DISABLED',
                            'reason': 'BASE_DISABLED: Base source present but not enabled by config'})
        elif base_state == 'HQ_ONLY':
            skipped.append({'costume_id': mid, 'name': 'base_variant_checks', 'status': 'NOT_APPLICABLE',
                            'reason': 'HQ_ONLY: Base source absent from package'})
        cache_key = None
        cfg_path = m.get('config_path')
        cfg_full = ((ROOT / cfg_path) if cfg_path and not Path(cfg_path).is_absolute()
                    else Path(cfg_path or ''))
        if use_validation_cache:
            effective_config_hash = (sha256_file(cfg_full) if cfg_path and cfg_full.is_file()
                                     else m.get('config_hash'))
            cache_key = semantic_cache_key(
                m, payload_digest, config_hash=effective_config_hash)
            cached_issues = validation_cache.get(cache_key)
            if isinstance(cached_issues, list) and all(isinstance(x, str) for x in cached_issues):
                c_issues = list(cached_issues)
                checks.append(_check_status(f'costume_{mid}', not c_issues,
                                            {'issues': c_issues, 'variant_checks': variant_checks}))
                if c_issues:
                    issues.extend([f'{mid}: {x}' for x in c_issues])
                continue
        # check manifest files exist/hash except allowed folder_meta/debug_scene resaves
        for rel, rec in sorted((m.get('files') or {}).items()):
            kind = rec.get('kind')
            if not snap.exists(rel):
                if kind == FOLDER_META_KIND:
                    continue
                if kind == AVATAR_SETUP_CONFIG_KIND or is_avatar_setup_config_path(rel):
                    continue
                c_issues.append(f'missing file {rel}')
                continue
            if kind in (FOLDER_META_KIND, 'debug_scene'):
                continue
            if kind == AVATAR_SETUP_CONFIG_KIND or is_avatar_setup_config_path(rel):
                continue
            if _is_unity_character_artifact(rel) or _is_unity_character_material(rel):
                continue
            if snap.sha256(rel) != rec.get('sha256'):
                c_issues.append(f'unexpected modified file {rel}')
        # unexpected untracked files in costume folder
        known = set((m.get('files') or {}).keys())
        folder_prefix = folder + '/'
        for rel in snap.paths():
            if not rel.startswith(folder_prefix):
                continue
            if rel in known:
                continue
            if _is_folder_meta(project, rel):
                continue
            if is_avatar_setup_config_path(rel):
                continue
            c_issues.append(f'unexpected unowned file {rel}')
        # Base-disabled must have no Base manifest files
        base_manifest_files = [rel for rel, rec in (m.get('files') or {}).items() if rec.get('variant') == 'base']
        if base_state != 'ENABLED' and base_manifest_files:
            c_issues.append(f'Base files present while Base state is {base_state}: {base_manifest_files[:5]}')
        if base_state == 'ENABLED':
            if not base_manifest_files:
                c_issues.append('Base enabled but no Base files present')
        if 'hq' not in active:
            c_issues.append('hq must remain active')
        # Mapping check
        map_rel = f'{folder}/Resources/{mid}/MaterialSlotMapping.json'
        if not snap.exists(map_rel):
            c_issues.append('missing MaterialSlotMapping.json')
            mapping = None
        else:
            try:
                mapping = json.loads(snap.text(map_rel))
            except Exception as exc:
                c_issues.append(f'invalid mapping JSON: {exc}')
                mapping = None
        if mapping:
            if mapping.get('costume_id') != mid:
                c_issues.append('mapping costume_id mismatch')
            labels_map = {v.get('variant'): v for v in mapping.get('variants', [])}
            expected_labels = {'HQ'} | ({'Base'} if base_state == 'ENABLED' else set())
            if set(labels_map) != expected_labels:
                c_issues.append(f'mapping variants {sorted(labels_map)} != expected {sorted(expected_labels)}')
            for label, vm in labels_map.items():
                model_rel = vm.get('fbxAssetPath')
                if not model_rel or not snap.exists(model_rel):
                    c_issues.append(f'missing FBX {label}: {model_rel}')
                prefab_rel = vm.get('prefabAssetPath')
                if not prefab_rel or not snap.exists(prefab_rel):
                    c_issues.append(f'missing prefab {label}: {prefab_rel}')
                if m.get('avatar_setup_configs') is not None or m.get('unity_avatar_setup_version'):
                    setup_key = 'hq' if label == 'HQ' else 'base'
                    setup_rel = (m.get('avatar_setup_configs') or {}).get(setup_key)
                    if not setup_rel:
                        c_issues.append(f'missing avatar_setup_configs entry for {label}')
                    elif not snap.exists(setup_rel):
                        c_issues.append(f'missing Avatar Setup config {label}: {setup_rel}')
                    else:
                        try:
                            setup_obj = json.loads(snap.text(setup_rel))
                            if setup_obj.get('source_fbx_path') != model_rel:
                                c_issues.append(f'Avatar Setup config source_fbx_path mismatch {label}')
                            target = setup_obj.get('target') or {}
                            if target.get('prefab_path') != prefab_rel:
                                c_issues.append(f'Avatar Setup config prefab_path mismatch {label}')
                        except Exception as exc:
                            c_issues.append(f'invalid Avatar Setup config {label}: {exc}')
                scene_rel = f'{folder}/Debug/Scenes/{mid}_{label}_Debug.unity'
                if not snap.exists(scene_rel):
                    c_issues.append(f'missing debug scene {label}: {scene_rel}')
                # FBX meta remaps
                if model_rel and snap.exists(model_rel):
                    meta_rel = model_rel + '.meta'
                    meta_text = snap.text(meta_rel) if snap.exists(meta_rel) else ''
                    if '    materialImportMode: 2\n' not in meta_text:
                        c_issues.append(f'{label}: materialImportMode != 2')
                    ext = V.parse_fbx_external_objects(meta_text)
                    exp = {s['material']: s['materialGuid'] for s in vm.get('slots', [])}
                    if ext != exp:
                        c_issues.append(f'{label}: FBX externalObjects mismatch')
                for slot in vm.get('slots', []):
                    mat_rel = slot['materialAssetPath']
                    if not snap.exists(mat_rel):
                        c_issues.append(f'missing material {slot["material"]}')
                        continue
                    mm_rel = mat_rel + '.meta'
                    gm = snap.guid(mm_rel) if snap.exists(mm_rel) else None
                    if gm != slot.get('materialGuid'):
                        c_issues.append(f'material guid mismatch {slot["material"]}')
                    mat_text = snap.text(mat_rel)
                    parsed = V.parse_material_texenvs(mat_text)
                    if not parsed.get('has_header'):
                        c_issues.append(f'material missing m_TexEnvs header {slot["material"]}')
                    # binding required textures checks using mapping data
                    tb_by_prop = {b.get('property'): b for b in (slot.get('textureBindings') or []) if isinstance(b, dict)}
                    for prop, ps in (parsed.get('slots') or {}).items():
                        tb = tb_by_prop.get(prop)
                        if not tb:
                            continue
                        if tb.get('bindingState') == 'INFERRED':
                            if not ps or ps.get('file_id') != 2800000 or not ps.get('guid'):
                                c_issues.append(f'inferred required texture unbound {slot["material"]}.{prop}')
                            else:
                                tg = guid_by_value.get(ps.get('guid'))
                                if not tg or not tg.endswith('.png') or (tb.get('textureName') and Path(tg).stem != tb.get('textureName')):
                                    c_issues.append(f'inferred texture GUID unresolved {slot["material"]}.{prop}')
                        elif tb.get('sourceBindingState') == 'SOURCE_UNSET':
                            if ps.get('file_id') not in (0, None) or ps.get('guid'):
                                c_issues.append(f'source-unset texture unexpectedly bound {slot["material"]}.{prop}')
                        else:
                            if not ps or ps.get('file_id') != 2800000 or not ps.get('guid'):
                                c_issues.append(f'required texture unbound {slot["material"]}.{prop}')
                            else:
                                tg = guid_by_value.get(ps.get('guid'))
                                if not tg or not tg.endswith('.png'):
                                    c_issues.append(f'texture GUID unresolved {slot["material"]}.{prop}')
                                elif tb.get('textureName') and Path(tg).stem != tb.get('textureName'):
                                    c_issues.append(f'texture GUID wrong texture {slot["material"]}.{prop}: {tg}')
                    st = mat_text
                    mline = next((l.strip() for l in st.splitlines() if l.strip().startswith('m_Shader:')), '')
                    if any(mline == bl.strip() for bl in builtin_material_shader_lines):
                        pass
                    else:
                        sm = re.search(r'm_Shader: \{fileID: 4800000, guid: ([0-9a-f]{32}), type: 3\}', st)
                        if not sm:
                            c_issues.append(f'material missing shared shader ref {slot["material"]}')
                        elif sm.group(1) not in shared_payload_shader_guids:
                            c_issues.append(f'material does not reference shared shader GUID {slot["material"]}')
                # prefab references fbx guid
                if prefab_rel and snap.exists(prefab_rel):
                    pmeta_rel = prefab_rel + '.meta'
                    pg = snap.guid(pmeta_rel) if snap.exists(pmeta_rel) else None
                    if pg != vm.get('prefabGuid'):
                        c_issues.append(f'prefab GUID mismatch {label}')
                    if vm.get('fbxGuid') and vm['fbxGuid'] not in snap.text(prefab_rel):
                        c_issues.append(f'prefab does not reference FBX guid {label}')
        # animations / pose
        anim_prefix = f'{folder}/Resources/{mid}/Animations/'
        anims = [rel for rel in snap.paths()
                 if rel.startswith(anim_prefix) and '/' not in rel[len(anim_prefix):] and rel.endswith('.anim')]
        if m.get('animation_clip_count') is not None and len(anims) != m.get('animation_clip_count'):
            c_issues.append(f'anim count {len(anims)} != expected {m.get("animation_clip_count")}')
        pose_rel = anim_prefix + 'facial_pose_data.json'
        if not snap.exists(pose_rel):
            c_issues.append('missing facial_pose_data.json')
        else:
            try:
                pobj = json.loads(snap.text(pose_rel))
                if pobj.get('schema_version') != 2:
                    c_issues.append('pose data schema != 2')
            except Exception as exc:
                c_issues.append(f'invalid pose data: {exc}')
        prov_rel = f'{folder}/PROVENANCE.json'
        if not snap.exists(prov_rel):
            c_issues.append('missing PROVENANCE.json')
        else:
            try:
                pv = json.loads(snap.text(prov_rel))
                if pv.get('costume_id') != mid:
                    c_issues.append('PROVENANCE costume_id mismatch')
                prov_plv = pv.get('prefab_layout_version', 1)
                if isinstance(prov_plv, bool) or not isinstance(prov_plv, int) or prov_plv < 1:
                    c_issues.append('PROVENANCE prefab_layout_version invalid')
                elif prov_plv > PREFAB_LAYOUT_VERSION:
                    c_issues.append(f'PROVENANCE prefab_layout_version {prov_plv} unsupported (max {PREFAB_LAYOUT_VERSION})')
            except Exception as exc:
                c_issues.append(f'invalid PROVENANCE: {exc}')
        manifest_plv = m.get('prefab_layout_version')
        if manifest_plv is not None:
            if isinstance(manifest_plv, bool) or not isinstance(manifest_plv, int) or manifest_plv < 1:
                c_issues.append('manifest prefab_layout_version invalid')
            elif manifest_plv > PREFAB_LAYOUT_VERSION:
                c_issues.append(f'manifest prefab_layout_version {manifest_plv} unsupported (max {PREFAB_LAYOUT_VERSION})')
        # forbidden token scan using config when available
        try:
            if cfg_path and cfg_full.is_file():
                ccfg = load_cfg(cfg_full)
                toks = (ccfg.get('validation') or {}).get('forbidden_tokens') or []
                if toks:
                    matcher = compile_forbidden_token_matcher(toks)
                    for relp in snap.paths():
                        if not relp.startswith(folder_prefix):
                            continue
                        if matcher.matches_any(relp):
                            c_issues.append(f'forbidden token in path {relp}')
                            break
                        if Path(relp).suffix in ('.cs', '.mat', '.unity', '.anim', '.json', '.md', '.meta'):
                            txt = snap.text(relp)
                            if matcher.matches_any(txt):
                                c_issues.append(f'forbidden token in content {relp}')
                                break
        except Exception as exc:
            c_issues.append(f'forbidden token scan failed: {exc}')
        if use_validation_cache and cache_key is not None:
            validation_cache[cache_key] = list(c_issues)
            cache_dirty = True
        checks.append(_check_status(f'costume_{mid}', not c_issues, {'issues': c_issues, 'variant_checks': variant_checks}))
        if c_issues:
            issues.extend([f'{mid}: {x}' for x in c_issues])
    if use_validation_cache and cache_dirty and validation_cache_path_obj is not None:
        _save_validation_cache(validation_cache_path_obj, validation_cache)
    # Ensure allowed Unity changes do not hide forbidden in details; result fields
    failed_checks = [c for c in checks if c['status'] == 'FAILED']
    passed = sum(1 for c in checks if c['status'] == 'PASSED')
    overall = 'PASSED' if not failed_checks else 'FAILED'
    report = {
        'schema_version': 1,
        'stage': 'shared_validation',
        'status': overall,
        'project': project.relative_to(ROOT).as_posix() if project.is_relative_to(ROOT) else str(project),
        'installed_costumes': installed,
        'validated_costumes': target_ids,
        'status_definitions': list(STATUS_VALUES),
        'checks': checks,
        'skipped_checks': skipped,
        'not_applicable_checks': [x for x in skipped if x.get('status') == 'NOT_APPLICABLE'],
        'disabled_checks': [x for x in skipped if x.get('status') == 'DISABLED'],
        'passed': passed,
        'failed': len(failed_checks),
        'total': len(checks),
        'issues': issues,
        'forbidden_changes': forbidden,
        'allowed_unity_changes': drift.get('allowed_unity_changes', []),
        'artifact_hashes': {},
        'unity_editor_validation': 'NOT_TESTED',
        'unity_visual_quality': 'NOT_TESTED',
    }
    # Include variant states summary per costume
    report['variant_states'] = {mid: {'variant_profile_label': m.get('variant_profile_label'),
                                      'variant_states': m.get('variant_states'),
                                      'active_variants': m.get('active_variants')}
                                for mid, m in sorted(manifests.items())}
    if write_report:
        rp = project / VALIDATION_REPORT
        write_json(rp, report)
        report['report_path'] = VALIDATION_REPORT
    return report