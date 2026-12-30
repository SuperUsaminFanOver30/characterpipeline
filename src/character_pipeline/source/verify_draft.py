"""Independent raw-source verification for generated config drafts."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from character_pipeline.source import asset_classifier as AC
from character_pipeline.configuration.cg_common import InitConfigError
from character_pipeline.configuration.config import configured_variants
from character_pipeline.core.util import read_json
from character_pipeline.source.derive_geometry import _mesh_index_stats
from character_pipeline.source.source_profiles import _ignored_bundle_role, _role_variant
from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.source import clip_naming
from character_pipeline.source import texture_binding_policy as TBP

def verify_draft_independent(draft: dict, *, source_abs: Path, extracted_root: Path, dumps_root: Path,
                             shared_shader_dir: Path, clip_reference: dict | None = None) -> dict:
    """Independently re-read raw source dumps/raw buffers and check draft facts.

    This deliberately scans the raw JSON files again instead of trusting the
    generator's derived summary; failures raise InitConfigError.
    """
    checks = []

    def add(name, ok, detail):
        checks.append({'name': name, 'status': 'PASSED' if ok else 'FAILED', 'detail': detail})
        if not ok:
            raise InitConfigError(f'independent source verification failed: {name}: {detail}')

    source_files = sorted(source_abs.glob('*.unity3d'), key=lambda p: p.name)
    expected_bundles = sorted(draft['source']['expected_bundles'])
    ignored_bundles = draft['source'].get('ignored_bundles') or {}
    actual_names = sorted(p.name for p in source_files)
    costume_id = draft['costume']['costume_id']
    ignored_roles_valid = all(_ignored_bundle_role(name, costume_id) == role
                              for name, role in ignored_bundles.items())
    no_overlap = not (set(expected_bundles) & set(ignored_bundles))
    add('source_bundles_match_draft',
        actual_names == sorted(set(expected_bundles) | set(ignored_bundles))
        and ignored_roles_valid and no_overlap,
        {'actual': actual_names, 'expected_plus_ignored': sorted(set(expected_bundles) | set(ignored_bundles)),
         'actual_count': len(actual_names), 'draft_imported_count': len(expected_bundles),
         'draft_ignored_count': len(ignored_bundles), 'ignored_bundles': ignored_bundles,
         'ignored_roles_valid': ignored_roles_valid, 'no_overlap': no_overlap})
    shared_count = len(list(shared_shader_dir.rglob('*.unity3d')))
    add('shared_shader_count_matches_draft', shared_count == draft['source']['expected_shared_shader_bundles'],
        {'actual': shared_count, 'draft': draft['source']['expected_shared_shader_bundles']})
    add('total_bundle_count_matches_draft', len(expected_bundles) + shared_count == draft['source']['expected_total_bundles'],
        {'actual': len(expected_bundles) + shared_count, 'draft': draft['source']['expected_total_bundles'],
         'ignored_excluded': len(ignored_bundles)})

    # Streaming raw JSON scan grouped bundle-by-bundle (imported expected dumps only;
    # ignored bundles are never imported). Only one bundle's raw dicts are retained at a time.
    allowed_stems = {Path(bf).stem for bf in expected_bundles}
    files_by_stem = defaultdict(list)
    for p in sorted(dumps_root.rglob('*.json')):
        m = re.search(r'@(-?\d+)\.json$', p.name)
        if not m:
            continue
        stem = p.relative_to(dumps_root).parts[0]
        if stem not in allowed_stems:
            continue
        files_by_stem[stem].append((int(m.group(1)), p))

    verify_context = G.SourceContext(dumps_root, extracted_root)
    verify_index = G.BundleIndex(verify_context)
    draft_roles = draft['source'].get('bundle_roles') or {}
    draft_active_variants = set(configured_variants(draft))
    def _verify_data_bundle_active(stem):
        role = draft_roles.get(stem + '.unity3d')
        if role is None:
            return True
        if role == 'head_animation_clips_only':
            return False
        rv = _role_variant(role, stem + '.unity3d')
        return rv is None or rv in draft_active_variants
    geom_stems_cfg = draft['geometry']['bundle_stems']
    geom_body_stems = {stem for key, stem in geom_stems_cfg.items() if key.startswith('body_')}
    geom_head_stems = {stem for key, stem in geom_stems_cfg.items() if key.startswith('head_')}
    mats = {}
    shaders = set()
    raw_shader_names = {}
    raw_mesh_data = {}
    textures = []
    raw_renderers = []
    raw_renderer_details = []
    raw_import_dependencies = {}
    raw_controller_assets = []
    raw_container_assets = []
    imported_texture_pids = set()
    clips_by_stem = defaultdict(list)
    body_bone_names = set()
    head_bone_names = set()
    raw_vertices = raw_raw_tris = raw_unique_tris = raw_shape_keys = 0
    raw_max_infl = 0
    mesh_count = 0

    def _raw_bones_from_bundle(bundle_recs):
        names_set = set()
        animators = [d for d in bundle_recs.values() if 'm_Avatar' in d and 'm_Controller' in d]
        roots = {((a.get('m_GameObject') or {}).get('m_PathID')) for a in animators}
        for d in bundle_recs.values():
            if 'm_Bones' not in d or 'm_Mesh' not in d: continue
            for boost in d.get('m_Bones', []) or []:
                cur = (boost or {}).get('m_PathID')
                while cur and cur in bundle_recs and 'm_LocalRotation' in bundle_recs[cur]:
                    tr = bundle_recs[cur]
                    go = (tr.get('m_GameObject') or {}).get('m_PathID')
                    go_d = bundle_recs.get(go)
                    if go_d and go_d.get('m_Name'):
                        names_set.add(go_d['m_Name'])
                    parent = (tr.get('m_Father') or {}).get('m_PathID')
                    if not parent or parent not in bundle_recs or 'm_LocalRotation' not in bundle_recs[parent]:
                        break
                    parent_go = (bundle_recs[parent].get('m_GameObject') or {}).get('m_PathID')
                    if parent_go in roots:
                        break
                    cur = parent
        return names_set

    for stem in sorted(allowed_stems):
        bundle_raw = {}
        for pid, p in files_by_stem.get(stem, []):
            try:
                d = read_json(p)
            except Exception as exc:
                raise InitConfigError(
                    f'failed to parse source JSON for bundle {stem}.unity3d at {p}: {exc}') from exc
            if not isinstance(d, dict):
                raise InitConfigError(
                    f'invalid source JSON for bundle {stem}.unity3d at {p}: expected object')
            bundle_raw[pid] = d
        for d in bundle_raw.values():
            if 'm_Dependencies' in d and 'm_Container' in d:
                raw_import_dependencies.setdefault(stem, []).extend(
                    str(x) for x in (d.get('m_Dependencies') or []))
            if 'm_AnimationClips' in d and 'm_Controller' in d:
                raw_controller_assets.append(d)
            if 'm_Container' in d:
                raw_container_assets.append(d)
        active = _verify_data_bundle_active(stem)
        compact_records = {}
        smr_pids = []
        for pid in sorted(bundle_raw):
            d = bundle_raw[pid]
            t = G.asset_type(d)
            if t in ('Avatar', 'Animator', 'Transform', 'GameObject', 'SkinnedMeshRenderer'):
                compact_records[pid] = {'path_id': pid, 'type': t, 'data': d}
            if A.is_clip(d):
                clips_by_stem[stem].append((pid, d))
            if t == 'Texture2D':
                imported_texture_pids.add(pid)
            if not active:
                continue
            if AC.is_material(d):
                mats[(stem, pid)] = d
            elif AC.is_shader(d):
                shader_name = (d.get('m_ParsedForm') or {}).get('m_Name') or d.get('m_Name')
                shaders.add(shader_name)
                raw_shader_names[(stem, pid)] = shader_name
            elif AC.is_texture_basic(d):
                textures.append((stem, pid, d.get('m_Name')))
            elif AC.is_mesh_strict(d):
                raw_mesh_data[(stem, pid)] = d
                vd = d.get('m_VertexData') or {}
                raw_vertices += int(vd.get('m_VertexCount', 0))
                idx = _mesh_index_stats(d, bundle_file=stem, mesh_name=d.get('m_Name'))
                raw_raw_tris += idx['raw_triangles']; raw_unique_tris += idx['unique_triangles']
                raw_shape_keys += len(((d.get('m_Shapes') or {}).get('channels', []) or []))
                weights = G.decode_blend_weights(stem, d, verify_context) or []
                raw_max_infl = max(raw_max_infl, max((sum(1 for w in row if abs(float(w)) > 1e-8) for row in weights), default=0))
                mesh_count += 1
            elif AC.is_skinned_mesh_renderer(d):
                smr_pids.append(pid)
        if active and smr_pids:
            def _go_name(go_ref):
                dd = bundle_raw.get((go_ref or {}).get('m_PathID'))
                return dd.get('m_Name') if dd else None
            for pid in sorted(smr_pids):
                d = bundle_raw[pid]
                rn = _go_name(d.get('m_GameObject'))
                mn = [(bundle_raw.get((r or {}).get('m_PathID')) or {}).get('m_Name') for r in (d.get('m_Materials') or [])]
                variant = 'hq' if stem.endswith('_hq') else 'base'
                raw_renderers.append((variant, rn, mn))
                raw_renderer_details.append({
                    'stem': stem, 'variant': variant, 'renderer_name': rn,
                    'material_names': mn, 'mesh_path_id': G.ref_id(d.get('m_Mesh')),
                })
        if stem in geom_body_stems or stem in geom_head_stems:
            names = _raw_bones_from_bundle(bundle_raw)
            if stem in geom_body_stems: body_bone_names |= names
            if stem in geom_head_stems: head_bone_names |= names
        verify_index.register_bundle(stem, compact_records, dump_dir=dumps_root / stem)
        bundle_raw.clear()
    ignored_texture_names = sorted(name for name, role in ignored_bundles.items()
                                   if role == 'ignored_texture_bundle')
    if ignored_texture_names:
        material_refs = defaultdict(set)
        for (mstem, _mpid), md in mats.items():
            for entry in ((md.get('m_SavedProperties') or {}).get('m_TexEnvs') or []):
                if not isinstance(entry, dict):
                    continue
                value = entry.get('Value')
                tex = value.get('m_Texture') if isinstance(value, dict) else None
                pid = tex.get('m_PathID') if isinstance(tex, dict) else None
                if isinstance(pid, int) and pid != 0:
                    prop = entry.get('Key') or entry.get('property') or '?'
                    material_refs[pid].add(f'{mstem}:{md.get("m_Name")}.{prop}')
        texture_issues = []
        for name in ignored_texture_names:
            stem = Path(name).stem
            for src_stem, deps in sorted(raw_import_dependencies.items()):
                for dep in deps:
                    if Path(dep).name == name or Path(dep).stem == stem or dep == name:
                        texture_issues.append(f'{src_stem} depends on ignored texture bundle {dep}')
            cdir = dumps_root / stem
            c_files = sorted(cdir.rglob('*.json')) if cdir.is_dir() else []
            if not c_files:
                texture_issues.append(f'missing dumps for ignored texture bundle {name}')
                continue
            payload_types = []
            for cf in c_files:
                try:
                    d = read_json(cf)
                except Exception as exc:
                    raise InitConfigError(
                        f'failed to parse source JSON for ignored texture bundle {stem}.unity3d at {cf}: {exc}') from exc
                if not isinstance(d, dict):
                    raise InitConfigError(
                        f'invalid source JSON for ignored texture bundle {stem}.unity3d at {cf}: expected object')
                t = AC.classify_asset(d)
                if t == 'AssetBundle':
                    continue
                payload_types.append(t)
                if t == 'Texture2D':
                    m = re.search(r'@(-?\d+)\.json$', cf.name)
                    pid = int(m.group(1)) if m else None
                    if pid in material_refs and pid not in imported_texture_pids:
                        texture_issues.append(
                            f'{name}: texture {d.get("m_Name")} (PathID {pid}) referenced by '
                            f'{sorted(material_refs[pid])[:3]}')
            if not payload_types or set(payload_types) != {'Texture2D'}:
                texture_issues.append(
                    f'{name}: expected only Texture2D payload assets, found '
                    f'{sorted(set(payload_types)) or ["<none>"]}')
        add('ignored_texture_bundles_content_and_reference_rules',
            not texture_issues,
            {'ignored_texture_bundles': ignored_texture_names, 'issues': texture_issues[:20]})
    ignored_body_names = sorted(name for name, role in ignored_bundles.items()
                                if role == 'ignored_body_variant_bundle')
    if ignored_body_names:
        body_issues = []
        for name in ignored_body_names:
            stem = Path(name).stem
            for src_stem, deps in sorted(raw_import_dependencies.items()):
                for dep in deps:
                    if Path(dep).name == name or Path(dep).stem == stem or dep == name:
                        body_issues.append(f'{src_stem} depends on ignored body variant bundle {dep}')
            cdir = dumps_root / stem
            c_files = sorted(cdir.rglob('*.json')) if cdir.is_dir() else []
            if not c_files:
                body_issues.append(f'missing dumps for ignored body variant bundle {name}')
                continue
            counts = Counter()
            for cf in c_files:
                try:
                    d = read_json(cf)
                except Exception as exc:
                    raise InitConfigError(
                        f'failed to parse source JSON for ignored body variant bundle {stem}.unity3d at {cf}: {exc}') from exc
                if not isinstance(d, dict):
                    raise InitConfigError(
                        f'invalid source JSON for ignored body variant bundle {stem}.unity3d at {cf}: expected object')
                counts[AC.classify_asset(d)] += 1
            if counts.get('SkinnedMeshRenderer', 0):
                body_issues.append(f'{name}: contains SkinnedMeshRenderer asset(s); only non-skinned variants may be ignored')
            if not counts.get('Mesh', 0) or not counts.get('MeshRenderer', 0):
                body_issues.append(
                    f'{name}: expected Mesh and MeshRenderer, found Mesh={counts.get("Mesh", 0)}, '
                    f'MeshRenderer={counts.get("MeshRenderer", 0)}')
        add('ignored_body_variant_bundles_non_skinned_and_unreferenced',
            not body_issues,
            {'ignored_body_variant_bundles': ignored_body_names, 'issues': body_issues[:20]})
    # HQ_ONLY raw texture accounting mirrors the declared profile: exclude the
    # clips-only base head bundle and include only textures referenced by HQ
    # materials plus declared INFERRED override targets.
    draft_hq_only = draft['source'].get('variant_profile') == 'hq-only'
    draft_tex_for_counts = list(textures)
    if draft_hq_only:
        clips_only_stems = {Path(bf).stem for bf, role in draft['source']['bundle_roles'].items()
                            if role == 'head_animation_clips_only'}
        raw_tex_by_pid = defaultdict(set)
        for stem, pid, tname in textures:
            raw_tex_by_pid[pid].add(tname)
        referenced = set()
        for (mstem, mpid), md in mats.items():
            for e in (md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []):
                pid = ((e.get('Value') or {}).get('m_Texture') or {}).get('m_PathID')
                if pid not in (0, None):
                    names_for_pid = raw_tex_by_pid.get(int(pid), set())
                    if len(names_for_pid) == 1:
                        referenced.update(names_for_pid)
        for ov in draft['materials'].get('texture_overrides', []):
            referenced.add(ov['texture_name'])
        draft_tex_for_counts = [x for x in textures if x[0] not in clips_only_stems and x[2] in referenced]
    add('material_occurrences_match_draft', len(mats) == draft['materials']['expected_material_occurrences'],
        {'raw': len(mats), 'draft': draft['materials']['expected_material_occurrences']})
    names = sorted({d.get('m_Name') for d in mats.values()})
    add('unique_material_names_match_draft', len(names) == draft['materials']['expected_unique_material_names'],
        {'raw_unique': len(names), 'draft': draft['materials']['expected_unique_material_names']})
    add('shader_names_names_match_draft', sorted(shaders) == sorted(set(draft['materials']['shader_names_used']) | set(draft['materials']['shader_names_embedded_extra'])),
        {'raw': sorted(shaders), 'draft': sorted(set(draft['materials']['shader_names_used']) | set(draft['materials']['shader_names_embedded_extra']))})
    add('texture_occurrences_match_draft', len(draft_tex_for_counts) == draft['materials']['expected_texture_occurrences'],
        {'raw': len(draft_tex_for_counts), 'draft': draft['materials']['expected_texture_occurrences']})
    uniq_textures = sorted({tname for _, _, tname in draft_tex_for_counts})
    add('unique_texture_names_match_draft', len(uniq_textures) == draft['materials']['expected_unique_texture_names'],
        {'raw_unique': len(uniq_textures), 'draft': draft['materials']['expected_unique_texture_names']})

    # Raw material plan check (source path id, shader name, texture property count and source-set names)
    tex_by_pid = defaultdict(set)
    for stem, pid, tname in textures:
        tex_by_pid[pid].add(tname)
    plan_ok = True
    plan_detail = []
    for item in draft['materials']['material_plan']:
        key = (item['bundle'], item['source_path_id'])
        rd = mats.get(key)
        if rd is None:
            plan_ok = False; plan_detail.append(f'missing raw material {key}'); continue
        if rd.get('m_Name') != item['name']:
            plan_ok = False; plan_detail.append(f'name mismatch {key}')
        spid = (rd.get('m_Shader') or {}).get('m_PathID')
        if spid != item['shader_path_id']:
            plan_ok = False; plan_detail.append(f'shader path id mismatch {item["name"]}')
        texenvs = rd.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []
        if [x.get('Key') for x in texenvs] != [b['property'] for b in item['texture_bindings']]:
            plan_ok = False; plan_detail.append(f'property order mismatch {item["name"]}')
        for b, raw_b in zip(item['texture_bindings'], texenvs):
            tr = ((raw_b.get('Value') or {}).get('m_Texture') or {})
            pid = tr.get('m_PathID')
            if pid in (0, None):
                if b.get('binding_state') == 'INFERRED':
                    ov = next((o for o in draft['materials'].get('texture_overrides', [])
                               if o['variant'] == item['variant'] and o['material'] == item['name'] and o['property'] == b['property']), None)
                    if (not ov or b.get('source_binding_state') != 'SOURCE_UNSET' or not b.get('required')
                            or b.get('texture_name') != ov.get('texture_name')
                            or b['texture_name'] not in uniq_textures):
                        plan_ok = False; plan_detail.append(f'inferred binding mismatch {item["name"]}.{b["property"]}')
                elif b['required'] or b['binding_state'] != 'unset_or_default_texture' or b['texture_name'] is not None:
                    plan_ok = False; plan_detail.append(f'unset binding mismatch {item["name"]}.{b["property"]}')
            else:
                names_for_pid = tex_by_pid.get(pid, set())
                if len(names_for_pid) != 1 or b['texture_name'] != next(iter(names_for_pid)) or not b['required']:
                    plan_ok = False; plan_detail.append(f'resolved binding mismatch {item["name"]}.{b["property"]}')
    add('material_plan_bindings_match_raw_dumps', plan_ok, {'issues': plan_detail[:10]})

    # Independently re-check variant-aware ColorBlend source-unset _MainTex policy
    # from raw material/shader/texture/mesh data; only emitted when applicable.
    policy_checked = []
    policy_issues = []
    for (mstem, mpid), md in sorted(mats.items()):
        shader_name = raw_shader_names.get((mstem, G.ref_id(md.get('m_Shader') or {})))
        if shader_name != TBP.COLORBLEND_SHADER:
            continue
        texenvs = md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []
        props = {str(x.get('Key')): ((x.get('Value') or {}).get('m_Texture') or {})
                 for x in texenvs if isinstance(x, dict) and 'Key' in x}
        if props.get('_MainTex', {}).get('m_PathID') not in (0, None):
            continue
        mat_name = md.get('m_Name') or '<unnamed>'
        policy_checked.append(f'{mstem}:{mat_name}')
        variant = TBP.material_variant_for_bundle_stem(mstem)
        try:
            plan = next((item for item in draft['materials']['material_plan']
                         if item.get('bundle') == mstem and item.get('source_path_id') == mpid), None)
            if plan is None:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: draft material_plan missing raw material {mstem}:{mat_name} @{mpid}')
            TBP.validate_material_plan_policy([plan], draft['materials'].get('texture_overrides', []))
            for prop in TBP.POLICY_UNSET_PROPERTIES:
                if props.get(prop, {}).get('m_PathID') not in (0, None):
                    raise TBP.TextureBindingReviewRequired(
                        f'{TBP.REQUIRES_REVIEW}: raw material {mat_name}.{prop} is set but approved policy requires it unset')
            expected = TBP.expected_policy_texture_name(
                mat_name, variant, costume_id=draft['costume']['costume_id'])
            if expected is None:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: raw ColorBlend material {mat_name} source-unset _MainTex is not covered by approved policy')
            raw_matches = [(s, p, n) for s, p, n in textures if n == expected]
            if len(raw_matches) != 1:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: raw matching {variant} texture {expected} for {mat_name} '
                    f'found {len(raw_matches)} times; expected exactly one active occurrence')
            slots = []
            for rd in raw_renderer_details:
                if rd['stem'] != mstem or rd['variant'] != variant:
                    continue
                for idx, mn in enumerate(rd['material_names']):
                    if mn == mat_name:
                        slots.append((rd, idx))
            if len(slots) != 1:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: raw material {mat_name} maps to {len(slots)} renderer slots; expected exactly one')
            rd, slot_index = slots[0]
            mesh_data = raw_mesh_data.get((rd['stem'], rd['mesh_path_id']))
            if mesh_data is None:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: raw mesh for {mat_name} renderer slot is missing')
            TBP.uv_bounds_for_material_slot(rd, slot_index, mesh_data, rd['stem'], verify_context)
        except TBP.TextureBindingReviewRequired as exc:
            policy_issues.append(str(exc))
    if policy_checked:
        add('variant_aware_texture_binding_policy', not policy_issues,
            {'materials_checked': policy_checked, 'issues': policy_issues[:20]})

    # raw renderer slot order
    raw_renderers.sort(key=lambda x: (0 if x[0] == 'base' else 1, {'M_Body': 0, 'M_Cheek': 1, 'M_Head': 2}.get(x[1], 99), x[1]))
    draft_renderers = [(r['variant'], r['source_renderer'], [s['material_name'] for s in r['slots']]) for r in draft['materials']['renderer_plan']]
    add('renderer_slot_order_matches_raw_smr', raw_renderers == draft_renderers,
        {'raw': raw_renderers, 'draft': draft_renderers})

    # raw geometry counts recomputed during the streaming scan
    add('geometry_totals_match_raw_meshes',
        (raw_vertices, raw_raw_tris, raw_unique_tris, raw_max_infl, raw_shape_keys, mesh_count) ==
        (draft['geometry']['expected_total_vertices'], draft['geometry']['expected_raw_triangles'],
         draft['geometry']['expected_unique_triangles'], draft['geometry']['max_influences'],
         draft['geometry']['expected_shape_keys'], draft['geometry']['expected_source_mesh_occurrences']),
        {'raw': [raw_vertices, raw_raw_tris, raw_unique_tris, raw_max_infl, raw_shape_keys, mesh_count],
         'draft': [draft['geometry']['expected_total_vertices'], draft['geometry']['expected_raw_triangles'],
                   draft['geometry']['expected_unique_triangles'], draft['geometry']['max_influences'],
                   draft['geometry']['expected_shape_keys'], draft['geometry']['expected_source_mesh_occurrences']]})

    # raw bone counts computed during the streaming scan
    add('bone_counts_match_raw_dumps',
        (len(body_bone_names), len(head_bone_names), len(body_bone_names | head_bone_names),
         sorted(body_bone_names & head_bone_names)) ==
        (draft['armature']['expected_body_bones'], draft['armature']['expected_head_bones'],
         draft['armature']['expected_union_bones'], draft['armature']['expected_shared_bones']),
        {'raw': [len(body_bone_names), len(head_bone_names), len(body_bone_names | head_bone_names),
                 sorted(body_bone_names & head_bone_names)],
         'draft': [draft['armature']['expected_body_bones'], draft['armature']['expected_head_bones'],
                   draft['armature']['expected_union_bones'], draft['armature']['expected_shared_bones']]})

    # raw animation inventory grouped once by clip-bearing stem
    head_bundles = sorted(stem for stem, items in clips_by_stem.items() if items)
    merged_tos, per_tos = A.collect_avatar_tos(head_bundles, index=verify_index)
    rig_head_stem = geom_stems_cfg.get('head_base') or geom_stems_cfg.get('head_hq')
    resolution_list = draft['animation'].get('clip_name_resolution')
    resolution_by_pid = {}
    if resolution_list is not None:
        resolution_by_pid = {int(e['path_id']): e for e in resolution_list}
    raw_source_name_by_pid = {}
    for stem in head_bundles:
        for pid, d in sorted(clips_by_stem[stem], key=lambda item: item[0]):
            raw_source_name_by_pid.setdefault(pid, d.get('m_Name'))
    # verify clip count/unique/target paths via logical clip names using source_anim decoder
    raw_clip_names = Counter()
    target_paths = set()
    rest_eq = set()
    clip_signatures = {}
    for stem in head_bundles:
        tos = per_tos[stem]
        rest = A.source_rest_for_bundle_or_fallback(stem, rig_head_stem, index=verify_index)
        for pid, d in sorted(clips_by_stem[stem], key=lambda item: item[0]):
            rec = {'path_id': pid, 'data': d}
            meta = A.decode_clip(rec, tos)
            if meta['unresolved_target_hash_count']:
                raise InitConfigError(f'independent verification found unresolved animation target in {stem}:{d.get("m_Name")}')
            va = A.clip_value_analysis(meta, rest)
            clip_signatures.setdefault(pid, clip_naming.clip_value_signature(meta))
            if resolution_by_pid:
                entry = resolution_by_pid.get(pid)
                if entry is None:
                    raise InitConfigError(f'clip PathID {pid} is missing from animation.clip_name_resolution; refusing to merge/drop clips')
                logical = entry['logical_name']
            else:
                logical = d['m_Name']
            raw_clip_names[logical] += 1
            target_paths.update(meta['target_paths'])
            if va['rest_equivalent']:
                rest_eq.add(logical)
    if resolution_by_pid:
        controller_names = (clip_naming.controller_clip_names([{
            'records': {i: {'type': AC.classify_asset(d), 'data': d, 'path_id': i}
                        for i, d in enumerate(raw_controller_assets)}}])
            if raw_controller_assets else {})
        container_names = (clip_naming.container_clip_names([{
            'records': {i: {'type': AC.classify_asset(d), 'data': d, 'path_id': i}
                        for i, d in enumerate(raw_container_assets)}}])
            if raw_container_assets else {})
        naming_issues = []
        if set(resolution_by_pid) != set(raw_source_name_by_pid):
            naming_issues.append(
                f'resolution PathIDs {sorted(resolution_by_pid)} != raw clip PathIDs {sorted(raw_source_name_by_pid)}')
        logical_names = [e['logical_name'] for e in resolution_by_pid.values()]
        if len(set(logical_names)) != len(logical_names):
            naming_issues.append('duplicate logical clip names in clip_name_resolution')
        ref_by_sig = defaultdict(list)
        if clip_reference:
            for c in clip_reference.get('clips') or []:
                if c.get('name') and c.get('signature'):
                    ref_by_sig[c['signature']].append(c['name'])
        target_char_id = draft['character']['character_id']
        target_costume_id = draft['costume']['costume_id']
        def _scoped(names, name_source):
            return sorted({clip_naming.target_scoped_clip_name(n, name_source, target_char_id,
                                                               target_costume_id)
                           for n in names})
        for pid, entry in sorted(resolution_by_pid.items()):
            src = raw_source_name_by_pid.get(pid)
            if entry.get('source_name') != src:
                naming_issues.append(f'PathID {pid}: source_name mismatch {entry.get("source_name")!r} != {src!r}')
            ns = entry.get('name_source')
            if ns not in clip_naming.CLIP_NAME_SOURCES:
                naming_issues.append(f'PathID {pid}: unknown name_source {ns!r}')
                continue
            if entry.get('inferred') != (ns == 'working_costume_value_match'):
                naming_issues.append(f'PathID {pid}: inferred flag mismatch for {ns}')
            if ns == 'animator_controller':
                expected = _scoped(controller_names.get(pid, []), 'animator_controller')
                if expected != [entry['logical_name']]:
                    naming_issues.append(f'PathID {pid}: controller names {expected} != {entry["logical_name"]!r}')
            elif ns == 'bundle_container':
                expected = _scoped(container_names.get(pid, []), 'bundle_container')
                if expected != [entry['logical_name']]:
                    naming_issues.append(f'PathID {pid}: container names {expected} != {entry["logical_name"]!r}')
            elif ns == 'source_name':
                if entry['logical_name'] != src:
                    naming_issues.append(f'PathID {pid}: source_name logical mismatch')
            elif ns == 'working_costume_value_match':
                if not entry.get('inferred'):
                    naming_issues.append(f'PathID {pid}: value match not marked INFERRED')
                if clip_reference:
                    raw_matches = sorted(set(ref_by_sig.get(clip_signatures.get(pid), [])))
                    matches = _scoped(raw_matches, 'working_costume_value_match')
                    if matches != [entry['logical_name']]:
                        naming_issues.append(
                            f'PathID {pid}: reference value match {matches} != {entry["logical_name"]!r}')
            elif ns == 'path_id_fallback':
                if not entry['logical_name'].startswith(f'clip_{pid}'):
                    naming_issues.append(f'PathID {pid}: PathID fallback name {entry["logical_name"]!r} unexpected')
        add('clip_name_resolution_matches_raw_source', not naming_issues, {
            'issues': naming_issues[:20],
            'counts': dict(sorted(Counter(e.get('name_source') for e in resolution_by_pid.values()).items())),
            'inferred_count': sum(1 for e in resolution_by_pid.values() if e.get('inferred')),
            'unique_logical_names': len(set(logical_names)),
        })
    else:
        source_name_counts = Counter(v for v in raw_source_name_by_pid.values() if v)
        duplicates = sorted(n for n, c in source_name_counts.items() if c > 1)
        if len(raw_source_name_by_pid) > 1 and duplicates:
            raise InitConfigError(
                f'duplicate source clip name(s) without animation.clip_name_resolution: {duplicates[:10]}; '
                'refusing to merge/drop clips')
    verify_index.clear()
    clips_by_stem.clear()
    add('animation_inventory_matches_raw_dumps',
        (sum(raw_clip_names.values()), len(raw_clip_names), len(target_paths), sorted(rest_eq), sorted(head_bundles)) ==
        (draft['animation']['expected_occurrences'], draft['animation']['expected_unique_clips'],
         draft['animation']['expected_target_paths'], draft['animation']['rest_equivalent_clips_expected'],
         draft['animation']['head_bundles']),
        {'raw_counts': [sum(raw_clip_names.values()), len(raw_clip_names), len(target_paths)],
         'draft_counts': [draft['animation']['expected_occurrences'], draft['animation']['expected_unique_clips'],
                          draft['animation']['expected_target_paths']]})
    return {'status': 'PASSED', 'checks': checks, 'independent_method': 'fresh raw JSON dump scan + raw mesh buffer/index decode; does not trust draft-provenance summary'}