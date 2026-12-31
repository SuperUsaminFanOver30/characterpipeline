"""Per-costume shared asset candidate builder and migration records."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from character_pipeline.configuration.config import find_unresolved_human_review
from character_pipeline.add.unity_emit import CS_META, DEFAULT_META, FOLDER_META, NATIVE_META, PREFAB_META, TEXT_META, remap_material_guid_refs, render_fbx_meta, render_prefab_yaml
from character_pipeline.core.util import ROOT, ensure_workspace, read_json, sha256_file, workspace_root, write_bytes_atomic, write_text, resource_text, path_for_io, extended_path, remove_tree
from character_pipeline.shared.shared_common import COSTUME_MANIFEST_DIR, FOLDER_META_KIND, MIGRATION_DIR, PREFAB_LAYOUT_VERSION, SHARED_CODE_ROOT, SHARED_NAMESPACE, UNITY_AVATAR_SETUP_VERSION, SharedProjectError, _extract_guid, _fail, _sha_bytes
from character_pipeline.shared.shared_manifests import costume_guid
from character_pipeline.shared.shared_avatar_setup import AVATAR_SETUP_CONFIG_KIND, avatar_setup_config_rel, build_avatar_setup_config

def _write_with_meta(files: dict, rel: str, content, *, kind: str, meta_tmpl: str, variant=None):
    data = content.encode('utf-8') if isinstance(content, str) else bytes(content)
    files[rel] = {'content': data, 'kind': kind, 'variant': variant}
    meta_rel = rel + '.meta'
    # GUID resolved later by rel using shared costume_guid when manifest built.
    files[meta_rel] = {'content': None, 'kind': 'meta', 'variant': variant, 'asset_kind': kind,
                       'meta_tmpl': meta_tmpl}

def _legacy_archive_roots() -> list[Path]:
    roots = []
    for candidate in (ROOT, ROOT / 'history', workspace_root() / 'history'):
        candidate = Path(candidate)
        if candidate.is_dir() and candidate not in roots:
            roots.append(candidate)
    return roots


def _find_legacy_project(run_name: str, *, legacy_roots_fn=None) -> Path | None:
    candidates = []
    if not run_name:
        return None
    roots_fn = legacy_roots_fn or _legacy_archive_roots
    for archive_root in roots_fn():
        for base in sorted(archive_root.glob('M*_AUTOMATION')):
            for sub in (base / 'regression' / 'runs' / run_name / 'unity_project',
                        base / 'runs' / run_name / 'unity_project'):
                if sub.is_dir():
                    candidates.append(sub)
    return candidates[0] if candidates else None


def _build_migration_record(cfg: dict, cid: str, candidate: dict, shared_manifest: dict, *,
                            legacy_roots_fn=None) -> dict:
    names = cfg.get('names') or {}
    legacy_ns = names.get('namespace')
    roots_fn = legacy_roots_fn or _legacy_archive_roots
    legacy_old = _find_legacy_project(cfg.get('run_name', ''), legacy_roots_fn=roots_fn)
    legacy_search_roots = [
        p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p)
        for p in roots_fn()
    ]
    old_guid_by_name = {}
    old_guids = []
    legacy_project_rel = None
    if legacy_old is not None:
        try:
            legacy_project_rel = legacy_old.resolve().relative_to(ROOT.resolve()).as_posix()
        except Exception:
            legacy_project_rel = str(legacy_old)
        for p in sorted(legacy_old.rglob('*.meta')):
            try:
                g = _extract_guid(p.read_text(encoding='utf-8', errors='replace'))
            except Exception:
                g = None
            if not g:
                continue
            old_guids.append(g)
            asset_path = p.relative_to(legacy_old).as_posix()[:-5]
            old_guid_by_name.setdefault(Path(asset_path).name, []).append(g)
    new_guid_by_name = {}
    for rel, rec in candidate['files'].items():
        if rel.endswith('.meta') and rec.get('guid'):
            new_guid_by_name.setdefault(Path(rel[:-5]).name, []).append(rec['guid'])
    legacy_to_shared = {}
    if old_guids:
        # map by unique basename, with special mappings for renamed prefab/scene/controller files.
        for name, old_list in sorted(old_guid_by_name.items()):
            if len(old_list) != 1:
                continue
            new_list = new_guid_by_name.get(name, [])
            if len(new_list) == 1 and new_list[0] != old_list[0]:
                legacy_to_shared[old_list[0]] = new_list[0]
        # controller/builder scripts -> shared payload guids
        payload = shared_manifest.get('shared_payload', {})
        def shared_guid_by_rel(rel):
            rec = payload.get(rel + '.meta') or {}
            return rec.get('guid')
        special = {
            f'{names.get("controller_class", "")}.cs': f'{SHARED_CODE_ROOT}/Runtime/CharacterPrototypeController.cs',
            'CharacterMaterialSlotMap.cs': f'{SHARED_CODE_ROOT}/Runtime/CharacterMaterialSlotMap.cs',
            'CharacterMaterialMapping.cs': f'{SHARED_CODE_ROOT}/Editor/CharacterMaterialMapping.cs',
            'CharacterModelMaterialPostprocessor.cs': f'{SHARED_CODE_ROOT}/Editor/CharacterModelMaterialPostprocessor.cs',
            'CharacterPrefabBuilder.cs': f'{SHARED_CODE_ROOT}/Editor/CharacterPrefabBuilder.cs',
            'CharacterEditorValidator.cs': f'{SHARED_CODE_ROOT}/Editor/CharacterEditorValidator.cs',
            f'{names.get("builder_class", "")}.cs': f'{SHARED_CODE_ROOT}/Editor/CharacterSceneBuilder.cs',
        }
        for old_name, new_rel in special.items():
            old_list = old_guid_by_name.get(old_name, [])
            new_guid = shared_guid_by_rel(new_rel)
            if len(old_list) == 1 and new_guid:
                legacy_to_shared[old_list[0]] = new_guid
        for old_name, old_list in old_guid_by_name.items():
            if len(old_list) != 1:
                continue
            og = old_list[0]
            # prefab basename old <prefix>_HQ.prefab vs new <id>_HQ.prefab
            m = re.match(r'^(.+?)_(HQ|Base)\.prefab$', old_name)
            if m and og not in legacy_to_shared:
                lbl = m.group(2)
                for new_name, new_list in new_guid_by_name.items():
                    if new_name.endswith(f'_{lbl}.prefab') and len(new_list) == 1:
                        legacy_to_shared[og] = new_list[0]
                        break
            if old_name.endswith('.unity') and og not in legacy_to_shared:
                lbl = 'Base' if old_name.endswith('_Base.unity') else 'HQ'
                for new_name, new_list in new_guid_by_name.items():
                    if new_name.endswith(f'_{lbl}_Debug.unity') and len(new_list) == 1:
                        legacy_to_shared[og] = new_list[0]
                        break
    if old_guids:
        legacy_guid_status = 'AVAILABLE'
        legacy_guid_unavailable_reason = None
    elif legacy_old is None:
        legacy_guid_status = 'UNAVAILABLE'
        legacy_guid_unavailable_reason = (
            f'legacy project not found for run_name {cfg.get("run_name", "")!r} under archive roots '
            f'{legacy_search_roots}; deterministic shared GUID seed recorded')
    else:
        legacy_guid_status = 'UNAVAILABLE'
        legacy_guid_unavailable_reason = (
            f'legacy project {legacy_project_rel} contained no readable .meta GUIDs; deterministic shared GUID seed recorded')
    return {
        'schema_version': 1,
        'migration_version': 'm8prototype_to_shared_v1',
        'costume_id': cid,
        'legacy_namespace': legacy_ns,
        'legacy_project_status': 'FOUND' if legacy_old is not None else 'UNAVAILABLE',
        'legacy_project_search_roots': legacy_search_roots,
        'legacy_guid_mapping_status': legacy_guid_status,
        'legacy_guid_mapping_unavailable_reason': legacy_guid_unavailable_reason,
        'legacy_seeds': {
            'controller_guid_prefix': names.get('controller_guid_prefix'),
            'animation_guid_prefix': names.get('animation_guid_prefix'),
            'pose_guid_prefix': names.get('pose_guid_prefix'),
        },
        'legacy_asset_root': (cfg.get('unity') or {}).get('assets_root'),
        'legacy_config_path': cfg.get('_path'),
        'legacy_project': legacy_project_rel,
        'shared_namespace': SHARED_NAMESPACE,
        'shared_guid_seed': f'm14-shared:{cid}:v1',
        'namespace_mapping': {
            'legacy_namespace': legacy_ns,
            'legacy_controller_class': names.get('controller_class'),
            'legacy_builder_class': names.get('builder_class'),
            'shared_namespace': SHARED_NAMESPACE,
            'shared_controller_class': 'CharacterPipeline.CharacterPrototypeController',
            'shared_editor_namespace': 'CharacterPipeline.EditorTools',
            'shared_controller_asset': f'{SHARED_CODE_ROOT}/Runtime/CharacterPrototypeController.cs',
            'old_scripts_copied': False,
        },
        'legacy_guid_count': len(old_guids),
        'retired_legacy_guids': sorted(set(old_guids)),
        'legacy_to_shared_guid_mapping': dict(sorted(legacy_to_shared.items())),
        'legacy_guid_mapping_source': legacy_project_rel or 'legacy project unavailable; deterministic shared GUID seed recorded',
    }

def _build_costume_candidate(cfg: dict, work_dir: Path, cid: str, variants: dict, shared_manifest: dict, templates_root: Path | None = None, *, use_m15_runtime_clips: bool = False, staging_dir: Path | None = None) -> dict:
    prefix = cfg['names']['asset_prefix']
    active = set(variants['active_variants'])
    labels = cfg['source']['variants']
    profile_label = variants['variant_profile_label']
    state = variants['variant_states']
    files = {}
    # Stage reports
    s4 = work_dir / 'stages/04_materials'
    s3 = work_dir / 'stages/03_geometry'
    s5 = work_dir / 'stages/05_animation'
    materials_report = read_json(s4 / 'materials.json')
    mapping_report = read_json(s4 / 'material_slot_mapping.json')
    animation_manifest = read_json(s5 / 'unity_animations/manifest.json')
    proposed_root = s4 / 'proposed_unity'
    proposed_assets = proposed_root / cfg['unity']['assets_root']
    # Active material plans / referenced texture names
    active_plans = [m for m in cfg['materials']['material_plan'] if m['variant'] in active]
    referenced = set()
    for m in active_plans:
        for b in m['texture_bindings']:
            if b.get('texture_name'):
                referenced.add(b['texture_name'])
    for ov in cfg['materials'].get('texture_overrides', []) or []:
        if ov.get('variant') in active and ov.get('texture_name'):
            referenced.add(ov['texture_name'])
    # Also include HQ referenced even if base enabled to know base-exclusive
    hq_ref = set()
    for m in cfg['materials']['material_plan']:
        if m['variant'] == 'hq':
            for b in m['texture_bindings']:
                if b.get('texture_name'):
                    hq_ref.add(b['texture_name'])
    for ov in cfg['materials'].get('texture_overrides', []) or []:
        if ov.get('variant') == 'hq' and ov.get('texture_name'):
            hq_ref.add(ov['texture_name'])
    # Shared payload shader map old guid -> shared guid
    payload = shared_manifest.get('shared_payload', {})
    payload_guid_by_basename = {}
    for rel, rec in payload.items():
        if rel.endswith('.meta') and rec.get('guid'):
            payload_guid_by_basename[Path(rel[:-5]).name] = rec['guid']
    old_shader_to_new = {}
    for name, rec in (materials_report.get('shader_assets') or {}).items():
        old_g = rec.get('guid'); old_file = Path(rec.get('file', '')).name
        new_g = payload_guid_by_basename.get(old_file)
        if not new_g:
            _fail(f'missing shared shader GUID for {old_file} ({name})')
        old_shader_to_new[old_g] = new_g
    def payload_rel_guid(rel):
        return payload.get(rel + '.meta', {}).get('guid')
    controller_guid = payload_rel_guid(f'{SHARED_CODE_ROOT}/Runtime/CharacterPrototypeController.cs')
    if not controller_guid:
        _fail('shared payload missing CharacterPrototypeController GUID')
    # Texture new guids map
    texture_assets = materials_report.get('texture_assets') or {}
    old_tex_to_new = {}
    selected_textures = []
    for name in sorted(referenced):
        if name not in texture_assets:
            _fail(f'active material references texture missing from stage 04: {name}')
        rel = f'Assets/Characters/{cid}/Resources/{cid}/Textures/{name}.png'
        new_g = costume_guid(cid, rel)
        old_tex_to_new[texture_assets[name]['guid']] = new_g
        selected_textures.append((name, rel, new_g, texture_assets[name], 'base' if name not in hq_ref else None))
    # materials assets active
    material_new_by_key = {}
    for ma in materials_report.get('material_assets') or []:
        variant = ma['variant']
        if variant not in active:
            continue
        label = labels[variant]
        name = ma['name']
        src = proposed_root / ma['material_file']
        txt = src.read_text(encoding='utf-8')
        txt2 = remap_material_guid_refs(
            txt, {**old_shader_to_new, **old_tex_to_new}, on_unknown='keep', context=f'material {name}')
        rel = f'Assets/Characters/{cid}/Resources/{cid}/Materials/{label}/{name}.mat'
        new_g = costume_guid(cid, rel)
        material_new_by_key[(variant, name)] = {'rel': rel, 'guid': new_g}
        _write_with_meta(files, rel, txt2, kind='material', meta_tmpl=NATIVE_META, variant=variant)
        files[rel + '.meta']['guid_override'] = new_g
    # textures files
    for name, rel, new_g, ta, variant in selected_textures:
        src = proposed_assets / ta['file']
        if not path_for_io(src).is_file():
            # report path is relative to proposed root
            src = proposed_root / ta['file']
        if not path_for_io(src).is_file():
            _fail(f'stage04 texture file missing for {name}: {ta.get("file")}')
        src_meta = Path(str(src) + '.meta')
        mtxt = src_meta.read_text(encoding='utf-8') if src_meta.exists() else NATIVE_META.format(guid=new_g)
        mtxt = re.sub(r'^guid: [0-9a-f]{32}$', f'guid: {new_g}', mtxt, flags=re.M)
        _store_candidate_file(files, rel, src, staging_dir, kind='texture', variant=variant)
        files[rel + '.meta'] = {'content': mtxt.encode('utf-8'), 'kind': 'meta', 'variant': variant,
                                'asset_kind': 'texture', 'guid': new_g, 'guid_override': new_g}
    # animations (shared across variants)
    anim_src_dir = s5 / 'unity_animations'
    runtime_anims = {}
    if use_m15_runtime_clips:
        from character_pipeline.add.assets import build_runtime_anim_for_shared
        runtime_anims = build_runtime_anim_for_shared(cfg, work_dir)
    anim_file_list = sorted(anim_src_dir.glob('*.anim')) + [anim_src_dir / 'facial_pose_data.json']
    for ap in anim_file_list:
        if not path_for_io(ap).is_file():
            continue
        rel = f'Assets/Characters/{cid}/Resources/{cid}/Animations/{ap.name}'
        new_g = costume_guid(cid, rel)
        meta_src = Path(str(ap) + '.meta')
        if meta_src.exists():
            mtxt = meta_src.read_text(encoding='utf-8')
            mtxt = re.sub(r'^guid: [0-9a-f]{32}$', f'guid: {new_g}', mtxt, flags=re.M)
        else:
            mtxt = DEFAULT_META.format(guid=new_g)
        kind = 'animation' if ap.suffix == '.anim' else 'pose_data'
        if use_m15_runtime_clips and ap.suffix == '.anim':
            if ap.stem not in runtime_anims:
                _fail(f'missing runtime animation clip for shared add: {ap.stem}')
            _store_candidate_bytes(files, rel, runtime_anims[ap.stem].encode('utf-8'),
                                   staging_dir, kind=kind, variant=None)
        else:
            _store_candidate_file(files, rel, ap, staging_dir, kind=kind, variant=None)
        files[rel + '.meta'] = {'content': mtxt.encode('utf-8'), 'kind': 'meta', 'variant': None,
                                'asset_kind': kind, 'guid': new_g, 'guid_override': new_g}
    # mapping JSON cast (transform stage04 canonical mapping)
    mapping_variants = []
    for vm in mapping_report.get('variants', []):
        label = vm.get('variant')
        if label not in {labels[v] for v in active}:
            continue
        variant_key = 'hq' if label == 'HQ' else 'base'
        # Resolve paths from candidate maps
        fbx_rel = f'Assets/Characters/{cid}/Resources/{cid}/Models/{prefix}_Integrated_{label}.fbx'
        prefab_rel = f'Assets/Characters/{cid}/Prefabs/{cid}_{label}.prefab'
        new_slots = []
        for slot in vm.get('slots', []):
            mat_key = (variant_key, slot['material'])
            if mat_key not in material_new_by_key:
                _fail(f'mapping references generated material missing from active set: {mat_key}')
            mrec = material_new_by_key[mat_key]
            s2 = dict(slot)
            s2['materialAssetPath'] = mrec['rel']
            s2['materialGuid'] = mrec['guid']
            s2['materialResourcePath'] = f'{cid}/Materials/{label}/{slot["material"]}'
            # Refresh textureBindings GUIDs/names unchanged; validator resolves by filename.
            new_slots.append(s2)
        nv = dict(vm)
        nv['modelResourcePath'] = f'{cid}/Models/{prefix}_Integrated_{label}'
        nv['fbxAssetPath'] = fbx_rel
        nv['fbxGuid'] = costume_guid(cid, fbx_rel)
        nv['prefabAssetPath'] = prefab_rel
        nv['prefabGuid'] = costume_guid(cid, prefab_rel)
        nv['materialFolder'] = f'Assets/Characters/{cid}/Resources/{cid}/Materials/{label}'
        nv['slots'] = new_slots
        mapping_variants.append(nv)
    if not mapping_variants:
        _fail('no active variant mappings generated')
    mapping_obj = {
        'schema_version': 1,
        'costume_id': cid,
        'character': cfg['character']['name'],
        'costume': cfg['costume']['name'],
        'single_source_of_truth': 'generated per-costume canonical mapping under Assets/Characters/<id>/Resources/<id>/MaterialSlotMapping.json',
        'source_evidence': 'shared project from M13 pipeline stage04 fresh dumps and source-verified plan',
        'variant_profile_label': profile_label,
        'active_variants': variants['active_variants'],
        'variant_states': variants['variant_states'],
        'variants': mapping_variants,
    }
    map_rel = f'Assets/Characters/{cid}/Resources/{cid}/MaterialSlotMapping.json'
    _write_with_meta(files, map_rel, json.dumps(mapping_obj, indent=2, sort_keys=True) + '\n',
                     kind='mapping', meta_tmpl=TEXT_META)
    files[map_rel + '.meta']['guid_override'] = costume_guid(cid, map_rel)
    # Models, prefabs, debug scenes per active variant
    scene_template = resource_text('templates/unity/PrototypeScene.unity.tmpl')
    geo_report = read_json(s3 / 'geometry.json')
    materials_by_variant = {}
    avatar_setup_configs = {}
    for vm in mapping_variants:
        label = vm['variant']
        variant_key = 'hq' if label == 'HQ' else 'base'
        materials_by_variant[variant_key] = vm
        # FBX
        fbx_rel = vm['fbxAssetPath']
        fg = vm['fbxGuid']
        geo_entry = geo_report.get('variants', {}).get(variant_key, {})
        fbx_src = ROOT / geo_entry.get('fbx_path', '')
        if not path_for_io(fbx_src).is_file():
            _fail(f'stage03 fbx missing for {cid}/{label}: {geo_entry.get("fbx_path")}')
        mt = render_fbx_meta(fg, vm['slots'])
        _store_candidate_file(files, fbx_rel, fbx_src, staging_dir, kind='model', variant=variant_key)
        files[fbx_rel + '.meta'] = {'content': mt.encode('utf-8'), 'kind': 'meta', 'variant': variant_key,
                                    'asset_kind': 'model', 'guid': fg, 'guid_override': fg}
        # Prefab
        prefab_rel = vm['prefabAssetPath']
        pg = vm['prefabGuid']
        prefab_txt = render_prefab_yaml(prefab_rel, fg, root_seed='m14-prefab-root::')
        files[prefab_rel] = {'content': prefab_txt.encode('utf-8'), 'kind': 'prefab', 'variant': variant_key}
        files[prefab_rel + '.meta'] = {'content': PREFAB_META.format(guid=pg).encode('utf-8'), 'kind': 'meta',
                                       'variant': variant_key, 'asset_kind': 'prefab', 'guid': pg, 'guid_override': pg}
        # Avatar Setup sidecar config (matched by source_fbx_path / prefab_path in context menus and batch CLI)
        setup_rel = avatar_setup_config_rel(cid, label)
        setup_cfg = build_avatar_setup_config(cid, label, fbx_rel, prefab_rel)
        _write_with_meta(files, setup_rel, json.dumps(setup_cfg, indent=2, sort_keys=True) + '\n',
                         kind=AVATAR_SETUP_CONFIG_KIND, meta_tmpl=TEXT_META, variant=variant_key)
        files[setup_rel + '.meta']['guid_override'] = costume_guid(cid, setup_rel)
        avatar_setup_configs[variant_key] = setup_rel
        # Debug scene (never added to EditorBuildSettings)
        scene_rel = f'Assets/Characters/{cid}/Debug/Scenes/{cid}_{label}_Debug.unity'
        scene_guid = costume_guid(cid, scene_rel)
        clip_lines = '\n'.join('  - ' + c for c in cfg['animation']['representative_clips'])
        st = scene_template
        st = st.replace('__CONTROLLER_GUID__', controller_guid)
        st = st.replace('__SCENE_ROOT__', f'{cid}_{label}_DebugRoot')
        st = st.replace('__MODEL_RESOURCE_HQ__', vm['modelResourcePath'])
        st = st.replace('__REPRESENTATIVE_CLIP_LINES__', clip_lines)
        st = st.replace('  materialVariantFolder: HQ\n', f'  materialVariantFolder: {label}\n')
        st = st.replace('  groundResourcePath: Materials/PrototypeGround\n',
                        '  groundResourcePath: CharacterPipeline/PrototypeGround\n')
        st = st.replace('  animationResourceFolder: Animations\n', f'  animationResourceFolder: {cid}/Animations\n')
        st = st.replace('  facialPoseDataResourcePath: Animations/facial_pose_data\n',
                        f'  facialPoseDataResourcePath: {cid}/Animations/facial_pose_data\n')
        st = st.replace('  m_EditorClassIdentifier: \n',
                        f'  m_EditorClassIdentifier: \n  materialMappingResourcePath: {cid}/MaterialSlotMapping\n', 1)
        files[scene_rel] = {'content': st.encode('utf-8'), 'kind': 'debug_scene', 'variant': variant_key}
        files[scene_rel + '.meta'] = {'content': DEFAULT_META.format(guid=scene_guid).encode('utf-8'), 'kind': 'meta',
                                      'variant': variant_key, 'asset_kind': 'debug_scene', 'guid': scene_guid, 'guid_override': scene_guid}
    # Resolve .meta GUIDs and content where pending
    for rel, rec in list(files.items()):
        if rel.endswith('.meta') and rec.get('content') is None:
            g = rec.get('guid_override') or costume_guid(cid, rel)
            tmpl = rec.get('meta_tmpl') or {'.cs': CS_META, '.mat': NATIVE_META, '.json': TEXT_META,
                                             '.anim': DEFAULT_META, '.prefab': PREFAB_META, '.unity': DEFAULT_META}.get(Path(rel[:-5]).suffix, DEFAULT_META)
            rec['content'] = tmpl.format(guid=g).encode('utf-8')
            rec['guid'] = g
        elif rel.endswith('.meta'):
            # ensure stored guid matches meta content
            rec['guid'] = _extract_guid(rec['content'].decode('utf-8', errors='replace'))
    # PROVENANCE.json (include manifest-like summary) + meta
    prov_rel = f'Assets/Characters/{cid}/PROVENANCE.json'
    prov_obj = {
        'schema_version': 1,
        'costume_id': cid,
        'character': cfg['character'],
        'costume': cfg['costume'],
        'config_path': cfg.get('_path'),
        'variant_profile': variants['variant_profile'],
        'variant_profile_label': profile_label,
        'active_variants': variants['active_variants'],
        'variant_states': variants['variant_states'],
        'shared_namespace': SHARED_NAMESPACE,
        'shared_payload_digest': shared_manifest.get('shared_payload_digest'),
        'prefab_layout_version': PREFAB_LAYOUT_VERSION,
        'prefab_build_authority': 'unity_editor',
        'unity_avatar_setup_version': UNITY_AVATAR_SETUP_VERSION,
        'avatar_setup_configs': avatar_setup_configs,
    }
    _write_with_meta(files, prov_rel, json.dumps(prov_obj, indent=2, sort_keys=True) + '\n',
                     kind='provenance', meta_tmpl=TEXT_META)
    files[prov_rel + '.meta']['guid_override'] = costume_guid(cid, prov_rel)
    # materialize pending meta for provenance (was None)
    for rel, rec in list(files.items()):
        if rel.endswith('.meta') and rec.get('content') is None:
            g = rec.get('guid_override') or costume_guid(cid, rel)
            rec['content'] = (rec.get('meta_tmpl') or DEFAULT_META).format(guid=g).encode('utf-8')
            rec['guid'] = g
    # Folder metas for all costume dirs
    dirs = set()
    for rel in files:
        parts = rel.split('/')
        for i in range(1, len(parts)):
            d = '/'.join(parts[:i])
            if d.startswith(f'Assets/Characters/{cid}'):
                dirs.add(d)
    for d in sorted(dirs):
        mrel = d + '.meta'
        if mrel not in files:
            g = costume_guid(cid, mrel)
            files[mrel] = {'content': FOLDER_META.format(guid=g).encode('utf-8'), 'kind': FOLDER_META_KIND,
                           'variant': None, 'guid': g}
            files[mrel]['guid'] = g
    # Manifest
    manifest_files = {}
    names_set = {cid}
    resources = []
    for rel, rec in sorted(files.items()):
        data = rec.get('content')
        if data is None:
            digest = rec.get('sha256')
            if digest is None:
                raise RuntimeError(f'candidate file has neither staged content nor sha256: {rel}')
            if staging_dir is not None and not path_for_io(Path(staging_dir) / rel).is_file():
                raise RuntimeError(f'staged candidate file missing: {rel}')
        else:
            digest = rec.get('sha256') or _sha_bytes(data)
            if staging_dir is not None:
                dst = Path(staging_dir) / rel
                io_dst = path_for_io(dst)
                io_dst.parent.mkdir(parents=True, exist_ok=True)
                io_dst.write_bytes(data)
                rec['sha256'] = digest
                rec.pop('content', None)
        entry = {'sha256': digest, 'kind': rec.get('kind')}
        if rec.get('variant') is not None:
            entry['variant'] = rec.get('variant')
        if rel.endswith('.meta'):
            g = rec.get('guid')
            if not g:
                meta_bytes = data if data is not None else path_for_io(Path(staging_dir) / rel).read_bytes()
                g = _extract_guid(meta_bytes.decode('utf-8', errors='replace'))
            entry['guid'] = g
        manifest_files[rel] = entry
        if rec.get('kind') == FOLDER_META_KIND:
            continue
        if rel.endswith('.meta'):
            continue
        if '/Resources/' in '/' + rel:
            resources.append(rel.split('/Resources/', 1)[1].rsplit('.', 1)[0])
        stem = Path(rel).stem
        if rec.get('kind') in ('model', 'material', 'texture', 'prefab', 'debug_scene', 'animation'):
            names_set.add(stem)
    # For meta of generic files don't register names; done via main files above.
    resources = sorted(set(resources))
    candidate = {
        'schema_version': 1,
        'shared_id': cid,
        'character': cfg['character'],
        'costume': cfg['costume'],
        'config_path': cfg.get('_path'),
        'config_hash': config_hash_for_manifest(cfg),
        'variant_profile': variants['variant_profile'],
        'variant_profile_label': profile_label,
        'base_variant_status': variants['base_variant_status'],
        'available_variants': variants['available_variants'],
        'active_variants': variants['active_variants'],
        'variant_states': variants['variant_states'],
        'files': manifest_files,
        'resources': resources,
        'names': sorted(names_set),
        'animation_clip_count': animation_manifest.get('clip_count'),
        'prefab_layout_version': PREFAB_LAYOUT_VERSION,
        'prefab_build_authority': 'unity_editor',
        'unity_avatar_setup_version': UNITY_AVATAR_SETUP_VERSION,
        'avatar_setup_configs': avatar_setup_configs,
    }
    return {'candidate': candidate, 'files': files, 'staging_dir': staging_dir}

def config_hash_for_manifest(cfg: dict) -> str:
    from character_pipeline.configuration.config import config_hash
    return config_hash(cfg)

def _atomic_write_bytes(path: Path, data: bytes):
    write_bytes_atomic(path, data)


def _copy_stream(src: Path, dst: Path, *, with_hash: bool = False) -> str | None:
    digest = hashlib.sha256() if with_hash else None
    with path_for_io(src).open('rb') as fsrc, path_for_io(dst).open('wb') as fdst:
        while True:
            chunk = fsrc.read(1 << 20)
            if not chunk:
                break
            if digest is not None:
                digest.update(chunk)
            fdst.write(chunk)
    return digest.hexdigest() if digest is not None else None


def _atomic_copy_file(path: Path, src: Path):
    path = Path(path); path_for_io(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        _copy_stream(Path(src), tmp, with_hash=False)
        os.replace(extended_path(tmp), extended_path(path))
    finally:
        try:
            os.unlink(extended_path(tmp))
        except OSError:
            pass


def _store_candidate_bytes(files: dict, rel: str, data: bytes, staging_dir: Path | None, *,
                           kind: str, variant=None) -> None:
    if staging_dir is None:
        files[rel] = {'content': data, 'kind': kind, 'variant': variant}
        return
    digest = _sha_bytes(data)
    dst = Path(staging_dir) / rel
    io_dst = path_for_io(dst)
    io_dst.parent.mkdir(parents=True, exist_ok=True)
    io_dst.write_bytes(data)
    files[rel] = {'sha256': digest, 'kind': kind, 'variant': variant}


def _store_candidate_file(files: dict, rel: str, src: Path, staging_dir: Path | None, *,
                          kind: str, variant=None) -> None:
    if staging_dir is None:
        files[rel] = {'content': path_for_io(Path(src)).read_bytes(), 'kind': kind, 'variant': variant}
        return
    dst = Path(staging_dir) / rel
    path_for_io(dst).parent.mkdir(parents=True, exist_ok=True)
    digest = _copy_stream(Path(src), dst, with_hash=True)
    files[rel] = {'sha256': digest, 'kind': kind, 'variant': variant}


def _backup_costume_state(project: Path, cid: str, backup_dir: Path):
    path_for_io(backup_dir).mkdir(parents=True, exist_ok=True)
    target = project / 'Assets/Characters' / cid
    if path_for_io(target).exists():
        shutil.copytree(extended_path(target), extended_path(backup_dir / 'costume'))
    root_meta = project / 'Assets/Characters' / (cid + '.meta')
    if path_for_io(root_meta).is_file():
        shutil.copy2(extended_path(root_meta), extended_path(backup_dir / 'root.meta'))
    mpath = project / COSTUME_MANIFEST_DIR / f'{cid}.json'
    if path_for_io(mpath).exists():
        shutil.copy2(extended_path(mpath), extended_path(backup_dir / 'manifest.json'))
    mig = project / MIGRATION_DIR / f'{cid}.json'
    if path_for_io(mig).exists():
        shutil.copy2(extended_path(mig), extended_path(backup_dir / 'migration.json'))


def _restore_costume_state(project: Path, cid: str, backup_dir: Path):
    target = project / 'Assets/Characters' / cid
    if target.exists():
        remove_tree(target)
    if (backup_dir / 'costume').exists():
        shutil.copytree(backup_dir / 'costume', target)
    root_meta = project / 'Assets/Characters' / (cid + '.meta')
    if (backup_dir / 'root.meta').is_file():
        shutil.copy2(backup_dir / 'root.meta', root_meta)
    elif root_meta.is_file():
        root_meta.unlink()
    mpath = project / COSTUME_MANIFEST_DIR / f'{cid}.json'
    if (backup_dir / 'manifest.json').exists():
        mpath.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup_dir / 'manifest.json', mpath)
    elif mpath.exists():
        mpath.unlink()
    mig = project / MIGRATION_DIR / f'{cid}.json'
    if (backup_dir / 'migration.json').exists():
        mig.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup_dir / 'migration.json', mig)
    elif mig.exists():
        mig.unlink()


def _validate_candidate_config(cfg: dict):
    unresolved = find_unresolved_human_review(cfg)
    if unresolved:
        fields = ', '.join(sorted({u['path'] for u in unresolved}))
        _fail(f'refusing shared project operation with unresolved human-review placeholder values: {fields}')


def _diff_file_sets(old_files: dict, new_files: dict) -> dict:
    old_paths = set(old_files)
    new_paths = set(new_files)
    added = sorted(new_paths - old_paths)
    removed = sorted(old_paths - new_paths)
    updated = sorted(p for p in old_paths & new_paths if old_files[p].get('sha256') != new_files[p].get('sha256'))
    unchanged = sorted(p for p in old_paths & new_paths if old_files[p].get('sha256') == new_files[p].get('sha256'))
    return {'added': added, 'removed': removed, 'updated': updated, 'unchanged': unchanged}


@contextmanager
def _candidate_staging_dir(ws: Path, cid: str):
    parent = ensure_workspace(ws) / 'cache' / cid
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.shared_candidate_', dir=parent))
    try:
        yield staging
    finally:
        remove_tree(staging, ignore_errors=True)