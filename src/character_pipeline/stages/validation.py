from __future__ import annotations
import json, re, struct, hashlib
from pathlib import Path
from character_pipeline.core.util import ROOT, read_json, write_json, sha256_file, compile_forbidden_token_matcher
from character_pipeline.core.errors import ConfigValidationError, ValidationFailedError
from character_pipeline.configuration.config import configured_variants, is_hq_only

STAGE_ID = "08_validation"
STATUS_VALUES = ('PASSED', 'FAILED', 'REQUIRES_MANUAL_REVIEW', 'NOT_TESTED', 'BLOCKED')

def strip_comments(text):
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'//[^\n]*', '', text)
    return text

def check_shader_sources(shaders_dir: Path) -> dict:
    shaders_dir = Path(shaders_dir)
    files = sorted(list(shaders_dir.glob('*.shader')) + list(shaders_dir.glob('*.cginc')))
    texts = {p.name: p.read_text(encoding='utf-8', errors='replace') for p in files}
    spec = re.compile(r'\b(?:uniform\s+)?(?:fixed|half|float|real)(?:[234])?(?:x[234])?\s+_SpecColor\b')
    redecl = []; frag_entries = []; missing = []
    for name, txt in texts.items():
        clean = strip_comments(txt)
        for m in spec.finditer(clean):
            redecl.append({'file': name, 'line': clean[:m.start()].count('\n') + 1, 'match': m.group(0)})
        if name.endswith('.shader'):
            frag_entries += re.findall(r'#pragma\s+fragment\s+(\w+)', txt)
    combined = '\n'.join(texts.values())
    for fn in sorted(set(frag_entries)):
        pat = re.compile(r'(?:inline\s+)?(?:fixed|half|float|void|real)(?:[234])?\s+' + re.escape(fn) + r'\s*\([^)]*\)\s*(?::\s*([A-Za-z0-9_]+))?', re.S)
        mm = pat.search(combined)
        if not mm or (mm.group(1) or '') not in ('SV_Target', 'SV_Target0'):
            missing.append({'function': fn, 'semantic': mm.group(1) if mm else None})
    cg_names = sorted(p.name for p in files if p.suffix == '.cginc')
    cg_name = 'CharacterCommon.cginc'
    cg_txt = texts.get(cg_name, '')
    includes = [n for n, t in texts.items() if '#include' in t and ('Common.cginc' in t)]
    old_includes = [n for n, t in texts.items() if 'GustCharaCommon.cginc' in t or 'AbeNanaCharaCommon.cginc' in t]
    outline_fn = re.search(r'inline\s+float4\s+\w*OutlinePosition\s*\([^)]*\)\s*\{(.*?)\n\}', cg_txt, re.S)
    outline_body = outline_fn.group(1) if outline_fn else ''
    clip_ok = all(x in outline_body for x in ['UnityObjectToClipPos(v.vertex)', 'UNITY_MATRIX_V', 'UNITY_MATRIX_P', 'clipPos.xy += offsetDir * widthNdc * clipPos.w'])
    obj_extrusion = bool(re.search(r'v\.vertex\.xyz\s*(?:\+=|\+)', outline_body)) or 'extruded' in outline_body
    shared_ok = (cg_names == [cg_name] and all(cg_name in t for n, t in texts.items() if n.endswith('.shader') and 'Chara' in n) and not old_includes and bool(re.search(r'\b\w*OutlineFrag\s*\([^)]*\)\s*:\s*SV_Target\b', cg_txt)))
    # Outline distance/FOV falloff and global trim/disable controls (optional report
    # fields kept separate from the legacy gate so older generated projects still validate).
    outline_templates = sorted(n for n, t in texts.items() if n.endswith('.shader') and re.search(r'#pragma\s+vertex\s+CharaOutlineVert\b', t))
    outline_controls_present = bool(outline_templates) and all(
        re.search(r'\b_OutlineWidthMultiplier\s*\(', texts[n]) and re.search(r'\b_OutlineEnabled\s*\(', texts[n])
        for n in outline_templates)
    outline_distance_ok = all(x in outline_body for x in [
        'CHARACTER_OUTLINE_REFERENCE_DISTANCE', 'CHARACTER_OUTLINE_REFERENCE_FOV_DEG',
        '_OutlineWidthMultiplier', '_OutlineEnabled', 'referenceProjectionY',
        'UNITY_MATRIX_P._m11', 'saturate(referenceDepth / max(clipPos.w, 1e-4))',
        'baseWidthNdc * widthMultiplier * distanceScale',
    ])
    return {
        'shader_count': len([p for p in files if p.suffix == '.shader']),
        'include_files': cg_names,
        'spec_color_redeclarations': redecl, 'spec_color_redeclaration_free': not redecl,
        'fragment_entries': sorted(set(frag_entries)), 'missing_fragment_return_semantics': missing,
        'fragment_return_semantics_ok': not missing,
        'common_include_present': cg_name in texts, 'common_include_names_used': includes,
        'old_character_specific_include_references': old_includes,
        'outline_position_clip_space': clip_ok, 'outline_old_object_space_extrusion_present': obj_extrusion,
        'outline_templates': outline_templates,
        'outline_distance_scaling_ok': outline_distance_ok,
        'outline_width_controls_ok': outline_controls_present,
        'shared_neutral_include_ok': shared_ok,
    }

def parse_material_texenvs(text):
    lines = text.splitlines(); start = None
    for i, l in enumerate(lines):
        if l == '    m_TexEnvs:': start = i; break
    if start is None: return {'has_header': False, 'slots': {}}
    slots = {}; cur = None
    for l in lines[start + 1:]:
        if re.match(r'^    [A-Za-z_][A-Za-z0-9_]*:', l): break
        m = re.match(r'^    - (_[A-Za-z0-9_]+):\s*$', l)
        if m:
            cur = m.group(1); slots[cur] = {'file_id': None, 'guid': None, 'texture_line': None}; continue
        if cur and l.strip().startswith('m_Texture:'):
            slots[cur]['texture_line'] = l.strip()
            fm = re.search(r'fileID:\s*(-?\d+)', l); gm = re.search(r'guid:\s*([0-9a-f]{32})', l)
            slots[cur]['file_id'] = int(fm.group(1)) if fm else None
            slots[cur]['guid'] = gm.group(1) if gm else None
    return {'has_header': True, 'slots': slots}

def parse_fbx_external_objects(meta_text):
    out = {}; in_ext = False; name = None
    for l in meta_text.splitlines():
        if l == '  externalObjects:': in_ext = True; continue
        if in_ext and l.startswith('  materials:'): break
        if in_ext:
            m = re.match(r'^      name: (.+)$', l)
            if m: name = m.group(1); continue
            m = re.match(r'^    second: \{fileID: 2100000, guid: ([0-9a-f]{32}), type: 2\}$', l)
            if m and name: out[name] = m.group(1); name = None
    return out

def _project_guids(proj: Path):
    guids = {}
    for p in proj.rglob('*.meta'):
        m = re.search(r'^guid: ([0-9a-f]{32})$', p.read_text(errors='replace'), re.M)
        if m: guids[m.group(1)] = p.with_suffix('')
    return guids

def validate_project(cfg, run_dir: Path, stage4_dir: Path | None = None, stage3_dir: Path | None = None, stage5_dir: Path | None = None) -> dict:
    run_dir = Path(run_dir); proj = run_dir / 'unity_project'
    hq_only = is_hq_only(cfg)
    active_variants = configured_variants(cfg)
    variant_labels_cfg = cfg['source']['variants']
    assets_root = proj / cfg['unity']['assets_root']; res = assets_root / 'Resources'
    checks = []
    def add(name, ok, details):
        checks.append({'name': name, 'status': 'PASSED' if ok else 'FAILED', 'details': details})
    mapping_path = res / 'MaterialSlotMapping.json'
    stage4_dir = stage4_dir or run_dir / 'stages/04_materials'
    stage3_dir = stage3_dir or run_dir / 'stages/03_geometry'
    stage5_dir = stage5_dir or run_dir / 'stages/05_animation'
    mapping = read_json(mapping_path) if mapping_path.exists() else None
    # 1 shader source gates
    sh = check_shader_sources(res / 'Shaders') if (res / 'Shaders').is_dir() else {
        'shader_count': 0, 'include_files': [], 'spec_color_redeclarations': [], 'spec_color_redeclaration_free': False,
        'fragment_entries': [], 'missing_fragment_return_semantics': [], 'fragment_return_semantics_ok': False,
        'common_include_present': False, 'common_include_names_used': [], 'old_character_specific_include_references': [],
        'outline_position_clip_space': False, 'outline_old_object_space_extrusion_present': False, 'shared_neutral_include_ok': False}
    add('shader_no_spec_color_redeclaration', sh['spec_color_redeclaration_free'], {'redeclarations': sh['spec_color_redeclarations']})
    add('shader_fragment_return_semantics', sh['fragment_return_semantics_ok'], {'fragment_entries': sh['fragment_entries'], 'missing': sh['missing_fragment_return_semantics']})
    add('shader_neutral_common_include_and_outline_visual_fix', sh['shared_neutral_include_ok'] and sh['outline_position_clip_space'] and not sh['outline_old_object_space_extrusion_present'],
        {'include_files': sh['include_files'], 'common_include_present': sh['common_include_present'], 'old_include_refs': sh['old_character_specific_include_references'],
         'outline_clip_space': sh['outline_position_clip_space'], 'outline_object_space_extrusion_present': sh['outline_old_object_space_extrusion_present']})
    # 2 material texenvs + required texture bindings
    guids = _project_guids(proj) if proj.exists() else {}
    mats = sorted((res / 'Materials').rglob('*.mat')) if (res / 'Materials').is_dir() else []
    mats_texture_issues = []
    for m in mats:
        if m.name == 'PrototypeGround.mat': continue
        parsed = parse_material_texenvs(m.read_text())
        if not parsed['has_header']: mats_texture_issues.append({'material': m.name, 'issue': 'missing m_TexEnvs header'})
    char_mats = [m for m in mats if m.name != 'PrototypeGround.mat']
    expected_char_mats = len(cfg['materials']['material_plan'])
    mats_layout_ok = (not mats_texture_issues and len(char_mats) == expected_char_mats
                      and any(m.name == 'PrototypeGround.mat' for m in mats))
    add('materials_m_texenvs_layout', mats_layout_ok, {'character_materials': len(char_mats), 'issues': mats_texture_issues})
    # canonical mapping checks vs config, derived source bindings and material files
    stage4_materials = read_json(stage4_dir / 'materials.json') if (stage4_dir / 'materials.json').exists() else None
    stage4_index = {}
    derived_from_source_report = False
    if stage4_materials:
        for ma in stage4_materials.get('material_assets', []):
            stage4_index[(str(ma.get('variant', '')).lower(), ma.get('name'))] = ma
            for tb in ma.get('texture_bindings', []):
                if tb.get('source_binding_state') in ('SOURCE_SET', 'SOURCE_UNSET'):
                    derived_from_source_report = True
    map_issues = []
    source_unset_slots = []
    inferred_slots = []
    if not mapping: map_issues.append('missing canonical mapping')
    else:
        if mapping.get('variants') is None: map_issues.append('mapping variants missing')
        # compare with stage4 canonical
        s4map = stage4_dir / 'material_slot_mapping.json'
        if not s4map.exists() or sha256_file(s4map) != sha256_file(mapping_path): map_issues.append('project mapping differs from stage04 canonical mapping')
        seen = set()
        for vm in mapping.get('variants', []):
            label = vm['variant']
            exp_mats = sorted({(m['variant'], m['name']) for m in cfg['materials']['material_plan']})
            for slot in vm.get('slots', []):
                key = (label, slot['renderer'], slot['slotIndex'])
                if key in seen: map_issues.append(f'duplicate mapping {key}')
                seen.add(key)
                mp = PROJ_PATH(slot['materialAssetPath'], proj)
                if not mp.exists(): map_issues.append(f"missing material {slot['materialAssetPath']}"); continue
                gm = re.search(r'^guid: ([0-9a-f]{32})$', Path(str(mp) + '.meta').read_text(), re.M).group(1)
                if gm != slot['materialGuid']: map_issues.append(f"material guid mismatch {slot['material']}")
                if guids.get(slot['materialGuid']) != mp: map_issues.append(f"guid does not resolve to material {slot['material']}")
                parsed = parse_material_texenvs(mp.read_text())
                plan = next((x for x in cfg['materials']['material_plan'] if x['variant'] == (label.lower()) and x['name'] == slot['material']), None)
                if plan is None: map_issues.append(f"slot material not in config plan {slot['material']}"); continue
                # required slots are derived from source bindings recorded by stage 04 from fresh dumps.
                # Older runs have a stage04 report without source_binding_state: fall back to its required flags.
                s4mat = stage4_index.get((label.lower(), slot['material']))
                binding_specs = []
                if s4mat and s4mat.get('texture_bindings'):
                    for tb in s4mat['texture_bindings']:
                        bstate = tb.get('binding_state')
                        state = tb.get('source_binding_state')
                        if bstate == 'INFERRED':
                            if state != 'SOURCE_UNSET':
                                map_issues.append(f"stage04 INFERRED binding {slot['material']}.{tb['property']} lacks SOURCE_UNSET source state")
                            binding_specs.append({'property': tb['property'], 'source_binding_state': 'SOURCE_UNSET',
                                                  'binding_state': 'INFERRED', 'required': True,
                                                  'texture_name': tb.get('texture_name')})
                        else:
                            if state not in ('SOURCE_SET', 'SOURCE_UNSET'):
                                state = 'SOURCE_SET' if tb.get('required') or bstate == 'resolved' else 'SOURCE_UNSET'
                            binding_specs.append({'property': tb['property'], 'source_binding_state': state,
                                                  'required': state == 'SOURCE_SET', 'texture_name': tb.get('texture_name')})
                else:
                    binding_specs = []
                    for b in plan['texture_bindings']:
                        if b.get('binding_state') == 'INFERRED':
                            binding_specs.append({'property': b['property'], 'source_binding_state': 'SOURCE_UNSET',
                                                  'binding_state': 'INFERRED', 'required': True,
                                                  'texture_name': b.get('texture_name')})
                        else:
                            binding_specs.append({'property': b['property'],
                                                  'source_binding_state': 'SOURCE_SET' if b.get('required') else 'SOURCE_UNSET',
                                                  'required': bool(b.get('required')), 'texture_name': b.get('texture_name')})
                plan_by_prop = {b['property']: b for b in plan['texture_bindings']}
                if {b['property'] for b in binding_specs} != set(plan_by_prop):
                    map_issues.append(f"derived source binding properties mismatch {slot['material']}")
                for spec in binding_specs:
                    cfg_b = plan_by_prop.get(spec['property'])
                    if spec.get('binding_state') == 'INFERRED':
                        if (cfg_b is None or cfg_b.get('binding_state') != 'INFERRED'
                                or cfg_b.get('source_binding_state') != 'SOURCE_UNSET'
                                or not cfg_b.get('required') or cfg_b.get('texture_name') != spec.get('texture_name')):
                            map_issues.append(f"config/source INFERRED binding mismatch {slot['material']}.{spec['property']}")
                    elif cfg_b is not None and bool(cfg_b.get('required')) != spec['required']:
                        map_issues.append(f"config/source binding mismatch {slot['material']}.{spec['property']}: config required={bool(cfg_b.get('required'))} derived {spec['source_binding_state']}")
                if derived_from_source_report:
                    mtbs = slot.get('textureBindings')
                    if not isinstance(mtbs, list):
                        map_issues.append(f"mapping missing textureBindings {slot['material']}")
                    else:
                        m_by_prop = {tb.get('property'): tb for tb in mtbs if isinstance(tb, dict)}
                        if set(m_by_prop) != {b['property'] for b in binding_specs}:
                            map_issues.append(f"mapping textureBindings properties mismatch {slot['material']}")
                        for spec in binding_specs:
                            mtb = m_by_prop.get(spec['property'])
                            if not mtb: continue
                            if spec.get('binding_state') == 'INFERRED':
                                if (mtb.get('bindingState') != 'INFERRED' or mtb.get('sourceBindingState') != 'SOURCE_UNSET'
                                        or not mtb.get('required') or mtb.get('textureName') != spec.get('texture_name')):
                                    map_issues.append(f"mapping INFERRED binding mismatch {slot['material']}.{spec['property']} got {mtb}")
                                inferred_slots.append({'variant': label, 'material': slot['material'], 'property': spec['property'],
                                                       'binding_state': 'INFERRED', 'source_binding_state': 'SOURCE_UNSET',
                                                       'texture_name': spec.get('texture_name')})
                            elif bool(mtb.get('required')) != spec['required'] or mtb.get('sourceBindingState') != spec['source_binding_state']:
                                map_issues.append(f"mapping texture binding state mismatch {slot['material']}.{spec['property']} expected {spec['source_binding_state']} got {mtb.get('sourceBindingState')}/{mtb.get('required')}")
                if set(parsed['slots']) != {b['property'] for b in binding_specs}: map_issues.append(f"texture properties mismatch {slot['material']}")
                for b in binding_specs:
                    prop = b['property']; ps = parsed['slots'].get(prop)
                    if b['required']:
                        if not ps or ps.get('file_id') != 2800000 or not ps.get('guid'):
                            map_issues.append(f"required texture unbound {slot['material']}.{prop} ({b['source_binding_state']})"); continue
                        tp = guids.get(ps['guid'])
                        expected = b.get('texture_name')
                        if not tp or tp.suffix != '.png' or (expected and tp.stem != expected) or not tp.exists():
                            map_issues.append(f"required texture GUID wrong/missing {slot['material']}.{prop} -> {expected} ({b['source_binding_state']})")
                    else:
                        if ps and (ps.get('file_id') not in (0, None) or ps.get('guid')):
                            map_issues.append(f"source-unset texture unexpectedly bound {slot['material']}.{prop} ({b['source_binding_state']})")
                        else:
                            entry = {'variant': label, 'material': slot['material'], 'property': prop, 'state': 'SOURCE_UNSET'}
                            if entry not in source_unset_slots: source_unset_slots.append(entry)
        exp_slot_count = sum(len(r['slots']) for r in cfg['materials']['renderer_plan'])
        if len(seen) != exp_slot_count: map_issues.append(f'mapping slot count {len(seen)} != expected {exp_slot_count}')
    source_unset_slots.sort(key=lambda x: (x['variant'], x['material'], x['property']))
    trans_details = {'issues': map_issues[:40], 'mapped_slots': len(mapping.get('variants', [{}])[0].get('slots', [])) if mapping else 0,
                     'source_binding_derivation': (
                         'stage 04 fresh source material dumps m_TexEnvs m_Texture.m_PathID: SOURCE_SET must be bound; SOURCE_UNSET passes; declared OVERRIDES record SOURCE_UNSET source state with INFERRED binding and are checked as required'
                         if hq_only else
                         'stage 04 fresh source material dumps m_TexEnvs m_Texture.m_PathID; SOURCE_SET slots must be bound, SOURCE_UNSET slots pass and are listed'),
                     'derived_from_source_bindings': derived_from_source_report,
                     'source_unset_slots': source_unset_slots}
    if hq_only or inferred_slots:
        trans_details['inferred_binding_slots'] = inferred_slots
    if hq_only:
        trans_details['variant_scope'] = {'HQ': 'PASSED', 'Base': 'NOT_APPLICABLE'}
    add('renderer_material_assignments_and_required_textures', not map_issues, trans_details)
    # 3 FBX importer + prefabs + scripts mapping
    persist_issues = []
    persist_labels_checked = {}
    if not mapping: persist_issues.append('missing mapping')
    else:
        by_label = {v['variant']: v for v in mapping['variants']}
        label_order = [lbl for lbl in ('HQ', 'Base') if lbl in variant_labels_cfg.values()]
        for label in label_order:
            vm = by_label.get(label)
            if not vm: persist_issues.append(f'missing mapping variant {label}'); continue
            fbx = proj / vm['fbxAssetPath']; meta = Path(str(fbx) + '.meta')
            if not fbx.exists() or not meta.exists(): persist_issues.append(f'missing FBX/meta {label}'); continue
            mt = meta.read_text()
            if '    materialImportMode: 2\n' not in mt: persist_issues.append(f'{label}: materialImportMode not 2')
            ext = parse_fbx_external_objects(mt)
            exp = {s['material']: s['materialGuid'] for s in vm['slots']}
            if ext != exp: persist_issues.append(f'{label}: externalObjects mismatch actual={ext} expected={exp}')
            prefab = proj / vm['prefabAssetPath']; pmeta = Path(str(prefab) + '.meta')
            if not prefab.exists() or not pmeta.exists(): persist_issues.append(f'{label}: missing prefab/meta'); continue
            pg = re.search(r'^guid: ([0-9a-f]{32})$', pmeta.read_text(), re.M).group(1)
            if pg != vm.get('prefabGuid'): persist_issues.append(f'{label}: prefab guid mismatch')
            pt = prefab.read_text()
            if 'PrefabInstance:' not in pt or f"m_SourcePrefab: {{fileID: 100100000, guid: {vm['fbxGuid']}, type: 3}}" not in pt:
                persist_issues.append(f'{label}: prefab does not reference mapped FBX')
            persist_labels_checked[label] = 'PASSED'
        # one mapping used by scripts
        script_need = {
            'Scripts/' + cfg['names']['controller_class'] + '.cs': ['LoadFromResources()', 'slot.materialResourcePath', 'FindVariant'],
            'Editor/CharacterMaterialMapping.cs': ['MappingAssetPath', 'ApplyToInstance('],
            'Editor/CharacterModelMaterialPostprocessor.cs': ['AddRemap', 'ImportViaMaterialDescription', 'CharacterMaterialMapping.Load()'],
            'Editor/CharacterPrefabBuilder.cs': ['CharacterMaterialMapping.Load()', 'PrefabUtility.SaveAsPrefabAsset'],
            'Editor/' + cfg['names']['builder_class'] + '.cs': ['CharacterMaterialMapping.Load()', 'ApplyToInstance'],
        }
        for rel, snips in script_need.items():
            p = proj / cfg['unity']['assets_root'] / rel
            if not p.exists(): persist_issues.append(f'missing script {rel}'); continue
            txt = p.read_text()
            for s in snips:
                if s not in txt: persist_issues.append(f'{rel} missing mapping usage {s}')
        ctrl_p = proj / cfg['unity']['assets_root'] / 'Scripts' / (cfg['names']['controller_class'] + '.cs')
        ctrl_txt = ctrl_p.read_text() if ctrl_p.exists() else ''
        if 'byName' in ctrl_txt or 'LoadAll<Material>' in ctrl_txt: persist_issues.append('legacy name-based remap remains in controller')
        if (proj / cfg['unity']['assets_root'] / ('Editor/' + cfg['names']['builder_class'] + '.cs')).exists() and 'RemapMaterials' in (proj / cfg['unity']['assets_root'] / ('Editor/' + cfg['names']['builder_class'] + '.cs')).read_text():
            persist_issues.append('legacy RemapMaterials remains in builder')
    canon_details = {'issues': persist_issues[:40]}
    if hq_only:
        canon_details['variant_scope'] = {'HQ': 'PASSED' if not persist_issues else 'FAILED', 'Base': 'NOT_APPLICABLE'}
    add('canonical_slot_mapping_fbx_remaps_and_prefabs', not persist_issues, canon_details)
    # 4 project settings / input system / playables / camera / direct pose
    pv = (proj / 'ProjectSettings/ProjectVersion.txt').read_text() if (proj / 'ProjectSettings/ProjectVersion.txt').exists() else ''
    ps = (proj / 'ProjectSettings/ProjectSettings.asset').read_text() if (proj / 'ProjectSettings/ProjectSettings.asset').exists() else ''
    gs = (proj / 'ProjectSettings/GraphicsSettings.asset').read_text() if (proj / 'ProjectSettings/GraphicsSettings.asset').exists() else ''
    manifest = read_json(proj / 'Packages/manifest.json') if (proj / 'Packages/manifest.json').exists() else {'dependencies': {}}
    ctrl_path = proj / cfg['unity']['assets_root'] / 'Scripts' / (cfg['names']['controller_class'] + '.cs')
    ctrl = ctrl_path.read_text() if ctrl_path.exists() else ''
    project_checks = {
        'unity_version_2022_3_22f1': 'm_EditorVersion: 2022.3.22f1' in pv,
        'built_in_render_pipeline': re.search(r'm_CustomRenderPipeline:\s*\{fileID: 0\}', gs) is not None,
        'input_system_active': 'activeInputHandler: 1' in ps and manifest.get('dependencies', {}).get('com.unity.inputsystem') is not None,
        'audio_module_present': manifest.get('dependencies', {}).get('com.unity.modules.audio') == '1.0.0',
        'controller_uses_input_system': 'UnityEngine.InputSystem' in ctrl and 'Keyboard.current' in ctrl and 'Input.GetKey' not in ctrl and 'KeyCode' not in ctrl,
        'playables_api_valid': 'PlayableGraph.Connect' not in ctrl and 'SetSourcePlayable' in ctrl,
        'auto_front_camera_bounds_based': 'autoFrameCharacter' in ctrl and 'ResolveCharacterForward' in ctrl and 'TryGetCharacterBounds' in ctrl,
        'direct_facial_pose_playback': 'JsonUtility.FromJson<FacialPoseDatabase>' in ctrl and 'facialPoseDataResourcePath' in ctrl and 'LoadFromResources()' in ctrl,
    }
    add('project_runtime_and_animation_controller_fixes', all(project_checks.values()), project_checks)
    # 5 animation files + pose data
    anim_issues = []
    anims = sorted((res / 'Animations').glob('*.anim')) if (res / 'Animations').is_dir() else []
    expected_clips = cfg['animation']['expected_unique_clips']
    if len(anims) != expected_clips: anim_issues.append(f'anim count {len(anims)} != {expected_clips}')
    pose_p = res / 'Animations/facial_pose_data.json'
    pose = read_json(pose_p) if pose_p.exists() else None
    if not pose or pose.get('schema_version') != 2: anim_issues.append('missing/invalid facial_pose_data.json schema 2')
    else:
        if len(pose.get('clips', [])) != expected_clips: anim_issues.append('pose clip count mismatch')
        if len(pose.get('rest_transforms', [])) != cfg['animation']['expected_target_paths']: anim_issues.append('pose rest transform count mismatch')
        prefix = cfg['animation']['canonical_combined_path_prefix']
        for c in pose.get('clips', []):
            for t in c.get('targets', []):
                if not str(t.get('path', '')).startswith(prefix): anim_issues.append('noncanonical pose path ' + str(t.get('path'))); break
    # anim file content canonical paths and timing
    canon_prefix = cfg['animation']['canonical_combined_path_prefix']
    for a in anims:
        txt = a.read_text(errors='replace')
        if 'AnimationClip:' not in txt: anim_issues.append(f'{a.name}: not AnimationClip YAML'); continue
        paths = re.findall(r'^    path: (.+)$', txt, re.M)
        if not paths or any(not p.startswith(canon_prefix) for p in paths): anim_issues.append(f'{a.name}: noncanonical curve path')
    add('animation_assets_and_direct_pose_data', not anim_issues, {'anim_files': len(anims), 'pose_clips': len(pose.get('clips', [])) if pose else 0, 'issues': anim_issues[:20]})
    # 6 recursive validation from stage 5 (must be passed) and controller plays direct pose data
    st5 = read_json(stage5_dir / 'animation_validation.json') if (stage5_dir / 'animation_validation.json').exists() else {}
    rec_ok = st5.get('recursive_pose_validation', {}).get('status') == 'PASSED' and st5.get('controller_playback_data', {}).get('plays', '').startswith('direct facial pose JSON')
    add('recursive_pose_validation_and_controller_playback_data', rec_ok, {'stage05_recursive': st5.get('recursive_pose_validation', {}).get('status'), 'controller_plays': st5.get('controller_playback_data', {}).get('plays')})
    # 7 leftover names from another character and forbidden tokens
    # One sorted file snapshot + one cached text pass shared by forbidden-token,
    # absolute-path, provenance-count and validator checks.
    forbidden = cfg['validation']['forbidden_tokens']
    matcher = compile_forbidden_token_matcher(forbidden)
    asset_files = sorted(p for p in assets_root.rglob('*') if p.is_file()) if assets_root.is_dir() else []
    text_cache = {}

    def asset_text(path: Path) -> str:
        if path not in text_cache:
            text_cache[path] = path.read_text(encoding='utf-8', errors='replace')
        return text_cache[path]

    leftovers = []
    for p in asset_files:
        rel = p.relative_to(proj).as_posix()
        for tok in matcher.matching_tokens(rel):
            leftovers.append({'path': rel, 'token': tok, 'where': 'path'})
        if p.suffix in ('.cs', '.shader', '.cginc', '.unity', '.mat', '.json', '.md', '.meta') and p.name != 'PROVENANCE.json':
            matched_tokens = matcher.matching_tokens(asset_text(p))
            if matched_tokens:
                leftovers.append({'path': rel, 'token': matched_tokens[0], 'where': 'content'})
    add('no_leftover_other_character_names', not leftovers, {'forbidden_tokens': forbidden, 'leftovers': leftovers[:20]})
    # 8 no absolute workspace paths and provenance
    abs_hits = []
    for p in asset_files:
        if p.suffix not in ('.cs', '.json', '.unity') or p.name == 'PROVENANCE.json':
            continue
        if '/workspace/' in asset_text(p):
            abs_hits.append(p.relative_to(proj).as_posix())
    add('no_absolute_workspace_paths', not abs_hits, {'hits': abs_hits})
    prov_p = assets_root / 'PROVENANCE.json'; prov = read_json(prov_p) if prov_p.exists() else {}
    expected_generated = len([p for p in asset_files if p.name not in ('PROVENANCE.json', 'PROVENANCE.json.meta')])
    add('provenance_manifest', prov.get('character', {}).get('name') == cfg['character']['name'] and prov.get('generated_assets') == expected_generated and prov.get('deterministic') is True,
        {'exists': prov_p.exists(), 'generated_assets': prov.get('generated_assets'), 'actual_generated_assets': expected_generated})
    # 9 validator presence and status
    validator = assets_root / 'Editor/CharacterEditorValidator.cs'
    validator_text = asset_text(validator) if validator.is_file() else ''
    if hq_only:
        validator_ok = (validator.exists() and 'RunBatch' in validator_text and 'RunFromMenu' in validator_text
                        and 'scene_builder_hq_only' in validator_text and 'base_variant_checks' in validator_text
                        and 'NOT_APPLICABLE' in validator_text and 'INFERRED' in validator_text)
        validator_details = {'script': validator.relative_to(proj).as_posix() if validator.exists() else None,
                             'menu': 'M8 Pipeline/Run Unity Editor Validator', 'status': 'NOT_TESTED',
                             'variant_scope': {'HQ': 'PASSED', 'Base': 'NOT_APPLICABLE'}}
    else:
        validator_ok = (validator.exists() and 'RunBatch' in validator_text and 'RunFromMenu' in validator_text
                        and 'scene_builder_both_variants' in validator_text)
        validator_details = {'script': validator.relative_to(proj).as_posix() if validator.exists() else None,
                             'menu': 'M8 Pipeline/Run Unity Editor Validator', 'status': 'NOT_TESTED'}
    add('unity_editor_validator_generated', validator_ok, validator_details)
    overall = 'PASSED' if all(c['status'] == 'PASSED' for c in checks) else 'FAILED'
    not_applicable = []
    if hq_only:
        not_applicable = [
            {'name': 'base_variant_material_slot_mapping', 'status': 'NOT_APPLICABLE',
             'reason': 'declared HQ_ONLY profile: Base material/texture variant absent; HQ mapping checked'},
            {'name': 'base_variant_fbx_import', 'status': 'NOT_APPLICABLE',
             'reason': 'declared HQ_ONLY profile: Base geometry/model FBX absent; HQ FBX checked'},
            {'name': 'base_variant_prefab', 'status': 'NOT_APPLICABLE',
             'reason': 'declared HQ_ONLY profile: Base prefab absent; HQ prefab checked'},
            {'name': 'base_variant_scene_builder', 'status': 'NOT_APPLICABLE',
             'reason': 'declared HQ_ONLY profile: Base scene builder omitted; HQ scene builder checked'},
            {'name': 'base_variant_animation_targets', 'status': 'NOT_APPLICABLE',
             'reason': 'declared HQ_ONLY profile: Base geometry model absent; HQ_ONLY animation target resolution checked'},
        ]
    result = {'schema_version': 1, 'stage': STAGE_ID, 'status': overall, 'run_name': cfg['run_name'],
              'character': cfg['character'], 'costume': cfg['costume'],
              'status_definitions': list(STATUS_VALUES) + (['NOT_APPLICABLE'] if hq_only else []),
              'checks': checks, 'passed': sum(1 for c in checks if c['status'] == 'PASSED'),
              'failed': sum(1 for c in checks if c['status'] != 'PASSED'), 'total': len(checks),
              'shader_source_gates': sh,
              'source_unset_texture_slots': source_unset_slots,
              'texture_binding_validation': {
                  'required_slots_source': (
                      'stage 04 derived source bindings (fresh AssetStudio m_TexEnvs m_PathID); SOURCE_SET required, SOURCE_UNSET passing; declared INFERRED overrides retain SOURCE_UNSET source state and are validated bound'
                      if hq_only else
                      'stage 04 derived source bindings (fresh AssetStudio m_TexEnvs m_PathID); SOURCE_SET required, SOURCE_UNSET passing'),
                  'derived_from_source_bindings': derived_from_source_report,
                  'source_unset_slot_count': len(source_unset_slots)},
              'unity_editor_validator': {'script': (cfg['unity']['assets_root'] + '/Editor/CharacterEditorValidator.cs'),
                                         'menu': 'M8 Pipeline/Run Unity Editor Validator',
                                         'batch_command': f'unity -batchmode -quit -projectPath <run>/unity_project -executeMethod {cfg["names"]["namespace"]}.EditorTools.CharacterEditorValidator.RunBatch -logFile <log>',
                                         'status': 'NOT_TESTED', 'visual_quality': 'REQUIRES_MANUAL_REVIEW'},
              'unity_runtime_validation': 'NOT_TESTED'}
    if hq_only:
        result['variant_profile_label'] = 'HQ_ONLY'
        result['coverage'] = 'HQ_ONLY: HQ variant checks run; Base geometry/material/texture/model/prefab/scene checks skipped and listed NOT_APPLICABLE'
        result['not_applicable_checks'] = not_applicable
        if inferred_slots:
            result['texture_binding_validation']['inferred_binding_slots'] = inferred_slots
    return result

def PROJ_PATH(asset_path: str, proj: Path) -> Path:
    return proj / asset_path

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    res = validate_project(cfg, ctx.run_dir,
                           stage4_dir=ctx.stage_dir('04_materials'),
                           stage3_dir=ctx.stage_dir('03_geometry'),
                           stage5_dir=ctx.stage_dir('05_animation'))
    report_path = sd / 'static_validation.json'
    write_json(report_path, res)
    # provenance summary stage (stage work lives under ctx.cache_dir in workspace mode)
    stages_root = sd.parent
    stage_dirs = {p.name: {'status': read_json(p / 'status.json')['status'] if (p / 'status.json').exists() else 'NOT_RUN'} for p in sorted(stages_root.iterdir()) if p.is_dir()} if stages_root.is_dir() else {}
    mapping_file = ctx.stage_dir('04_materials') / 'material_slot_mapping.json'
    provenance = {'schema_version': 1, 'run_name': cfg['run_name'], 'config_path': cfg['_path'],
                   'source_bundles': cfg['source']['expected_bundles'], 'stage_statuses': stage_dirs,
                   'artifact_hashes': {'unity_provenance': sha256_file(ctx.run_dir / 'unity_project/Assets' / cfg['unity']['assets_root'].split('/', 1)[1] / 'PROVENANCE.json') if (ctx.run_dir / 'unity_project/Assets' / cfg['unity']['assets_root'].split('/', 1)[1] / 'PROVENANCE.json').exists() else None,
                                       'canonical_mapping': sha256_file(mapping_file) if mapping_file.exists() else None},
                   'status': res['status'], 'unity_editor_validation': 'NOT_TESTED', 'visual_quality': 'REQUIRES_MANUAL_REVIEW'}
    summary = {'schema_version': 1, 'stage': STAGE_ID, 'run_name': cfg['run_name'], 'status': res['status'],
               'passed': res['passed'], 'failed': res['failed'], 'total': res['total'],
               'static_validation': report_path.relative_to(ROOT).as_posix() if report_path.is_relative_to(ROOT) else str(report_path),
               'unity_editor_validator': res['unity_editor_validator'],
               'statuses': {'container_static': res['status'], 'blender_5_3': stage_dirs.get('06_blender', {}).get('status', 'NOT_RUN'),
                            'unity_editor': 'NOT_TESTED', 'unity_runtime': 'NOT_TESTED', 'visual_quality': 'REQUIRES_MANUAL_REVIEW'}}
    if res.get('variant_profile_label'):
        provenance['variant_profile_label'] = res['variant_profile_label']
        provenance['coverage'] = res.get('coverage')
        provenance['not_applicable_checks'] = res.get('not_applicable_checks', [])
        summary['variant_profile_label'] = res['variant_profile_label']
        summary['coverage'] = res.get('coverage')
        summary['not_applicable_checks'] = res.get('not_applicable_checks', [])
    write_json(sd / 'provenance_summary.json', provenance)
    write_json(sd / 'validation_report.json', summary)
    if res['status'] != 'PASSED': raise ValidationFailedError(f'static validation FAILED ({res["failed"]}/{res["total"]}): ' + '; '.join(c['name'] for c in res['checks'] if c['status'] != 'PASSED'))
    return res

def validate_only(ctx) -> dict:
    cfg = ctx.cfg; run_dir = ctx.run_dir
    if not run_dir.is_dir(): raise ConfigValidationError(f'output directory missing: {run_dir}')
    res = validate_project(cfg, run_dir,
                           stage4_dir=ctx.stage_dir('04_materials'),
                           stage3_dir=ctx.stage_dir('03_geometry'),
                           stage5_dir=ctx.stage_dir('05_animation'))
    out = run_dir / 'validation' / 'static_validation.json'
    write_json(out, res)
    return {**res, 'report_path': out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else str(out)}
