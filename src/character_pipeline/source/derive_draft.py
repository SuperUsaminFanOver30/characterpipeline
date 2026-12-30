"""Draft config derivation from fresh AssetStudio source dumps."""
from __future__ import annotations

import copy
from collections import defaultdict
from pathlib import Path

from character_pipeline.configuration.cg_common import _asset_prefix, _fail, _rel, _sha, _slug
from character_pipeline.configuration.config import DEFAULTS_PATH, defaults_override_path, find_unresolved_human_review, load_defaults, normalize_config
from character_pipeline.source.derive_animation import _animator_name, _common_path_prefix
from character_pipeline.source.derive_geometry import _mesh_stats
from character_pipeline.source.derive_materials import _material_texture_bindings, _select_template_set
from character_pipeline.configuration.policy_defaults import derive_forbidden_tokens_for_target
from character_pipeline.configuration.provenance import _OMIT, _Provenance, _flatten_paths, _get_pointer, _pointer_present, _strip_equal_to_defaults
from character_pipeline.source.source_profiles import _assert_no_ignored_dependency, _bundle_role, _parse_head_identity, _record_ignored_bundles, _role_variant, _validate_ignored_body_variant_bundles, _validate_ignored_texture_bundles, _validate_roles_against_content, plan_source_bundle_set
from character_pipeline.core.util import ROOT, resolve_config_path, resource_path, source_ignored_files
from character_pipeline.source import shader_registry
from character_pipeline.source import source_anim as A
from character_pipeline.source import source_geom as G
from character_pipeline.source import clip_naming
from character_pipeline.source import texture_binding_policy as TBP

def _shared_shader_root_value(shared_shader_dir: Path) -> str:
    """Use a stable package-relative marker for packaged templates; otherwise repo-relative/absolute."""
    try:
        if Path(shared_shader_dir).resolve() == resource_path('templates', 'shaders').resolve():
            return 'templates/shaders'
    except OSError:
        pass
    return _rel(shared_shader_dir)


def derive_draft_from_dumps(*, source_abs: Path, extracted_root: Path, dumps_root: Path,
                            shared_shader_dir: Path, shared_shader_count: int,
                            bundle_hashes: dict, work_dir_note: str | None = None,
                            variant_profile: str = 'standard',
                            enabled_variants: list[str] | None = None,
                            clip_reference: dict | None = None,
                            forbidden_tokens: list[str] | None = None) -> tuple[dict, dict]:
    """Derive a draft config and report from an existing fresh extraction/jsonDump tree."""
    if variant_profile not in ('standard', 'hq-only'):
        _fail(f'unknown variant_profile {variant_profile!r}')
    requested_enabled = None
    if variant_profile == 'hq-only':
        if enabled_variants is not None:
            if not isinstance(enabled_variants, (list, tuple)) or not enabled_variants:
                _fail('enabled_variants must be a non-empty list when provided')
            if set(enabled_variants) - {'hq'}:
                _fail("Base source is absent (HQ_ONLY profile); enabled_variants cannot include Base")
        active_variants_cfg = ['hq']
    elif enabled_variants is None:
        active_variants_cfg = ['base', 'hq']
    else:
        if not isinstance(enabled_variants, (list, tuple)) or not enabled_variants:
            _fail('enabled_variants must be a non-empty list when provided')
        if len(set(enabled_variants)) != len(enabled_variants):
            _fail('enabled_variants must not contain duplicates')
        if 'hq' not in enabled_variants:
            _fail('enabled_variants must keep hq enabled')
        unknown = sorted(set(enabled_variants) - {'base', 'hq'})
        if unknown:
            _fail(f'enabled_variants references unknown variants: {unknown}')
        requested_enabled = [v for v in ('hq', 'base') if v in enabled_variants]
        active_variants_cfg = [v for v in ('base', 'hq') if v in enabled_variants]
    defaults = load_defaults()
    source_abs = Path(source_abs).resolve()
    extracted_root = Path(extracted_root).resolve()
    dumps_root = Path(dumps_root).resolve()
    shared_shader_dir = Path(shared_shader_dir).resolve()
    source_files = sorted(source_abs.glob('*.unity3d'), key=lambda p: p.name)
    if not source_files:
        _fail(f'no .unity3d source bundles found directly in {source_abs}')
    nested = [p for p in source_abs.rglob('*.unity3d') if p.parent != source_abs]
    if nested:
        _fail('nested source bundle directories are ambiguous for one costume', nested=[_rel(p) for p in nested])
    bundle_names = [p.name for p in source_files]

    char_id, costume_id = _parse_head_identity(bundle_names)
    hq_only = variant_profile == 'hq-only'
    expected_names, ignored_bundles = plan_source_bundle_set(bundle_names, char_id, costume_id, variant_profile)
    imported_bundle_names = set(expected_names)

    character_name = source_abs.parent.name
    costume_name = source_abs.name
    character_slug = _slug(character_name)
    costume_slug = _slug(costume_name)
    run_name = f"{character_slug.replace('-', '_')}_{costume_slug.replace('-', '_')}"
    if hq_only:
        run_name += '_hq_only'

    prov = _Provenance()
    # Source bundle identity provenance
    head_evidence = prov.add_source(
        'head_bundle_pattern', extra={'rule': '3d_chara_head_<character_id>_<costume_id>[_hq].unity3d',
                                      'matched_bundles': [b for b in bundle_names if b.startswith('3d_chara_head_')]})
    prov.record('/character/name', character_name, 'source', method='parent directory of costume source root',
                sources=[_rel(source_abs.parent)])
    prov.record('/character/slug', character_slug, 'derived', method='slugify source parent directory name',
                rule='lowercase; non [a-z0-9] runs -> single hyphen; trim hyphens')
    prov.record('/character/character_id', char_id, 'source', method='parsed from head bundle filename pattern',
                sources=[head_evidence], rule='3d_chara_head_<character_id>_<costume_id>')
    prov.record('/costume/name', costume_name, 'source', method='costume source root directory name', sources=[_rel(source_abs)])
    prov.record('/costume/slug', costume_slug, 'derived', method='slugify costume source directory name',
                rule='lowercase; non [a-z0-9] runs -> single hyphen; trim hyphens')
    prov.record('/costume/costume_id', costume_id, 'source', method='parsed from head bundle filename pattern',
                sources=[head_evidence], rule='3d_chara_head_<character_id>_<costume_id>')
    prov.record('/run_name', run_name, 'derived', method='character and costume slugs joined with underscore' + (' plus _hq_only profile suffix' if hq_only else ''),
                rule='<character_slug>_<costume_slug> with hyphens replaced by underscores' + (' + _hq_only' if hq_only else ''))
    prov.record('/schema_version', 1, 'pipeline_default', method='config schema version', rule='current pipeline schema_version=1')
    prov.record('/pipeline_version', '1.0.0', 'pipeline_default', method='pipeline version constant', rule='pipeline_version=1.0.0')

    # Load dumps via task-scoped source context/index.
    source_context = G.SourceContext(dumps_root, extracted_root)
    bundle_index = G.BundleIndex(source_context)
    bundles = {}
    for name in expected_names:
        stem = Path(name).stem
        if not (dumps_root / stem).is_dir():
            _fail(f'missing AssetStudio dump directory for {name}: {stem}')
        bundles[stem] = bundle_index.load_bundle(stem)

    # Source + roles (expected imported bundles only; optional extras are ignored)
    bundle_roles = {name: _bundle_role(name, char_id, costume_id, variant_profile) for name in expected_names}
    _validate_roles_against_content(bundle_roles, bundles, prov, bundle_hashes,
                                    active_variants=active_variants_cfg)
    candidate_validation_bundles = {}
    for name in sorted(n for n, role in ignored_bundles.items()
                       if role in ('ignored_texture_bundle', 'ignored_body_variant_bundle')):
        stem = Path(name).stem
        if not (dumps_root / stem).is_dir():
            _fail(f'missing AssetStudio dump directory for candidate ignored bundle {name}: {stem}')
        candidate_validation_bundles[stem] = bundle_index.load_bundle(stem)
    ignored_evidence = {}
    ignored_evidence.update(_validate_ignored_texture_bundles(
        bundles, candidate_validation_bundles, ignored_bundles))
    ignored_evidence.update(_validate_ignored_body_variant_bundles(
        bundles, candidate_validation_bundles, ignored_bundles))
    _assert_no_ignored_dependency(bundles, ignored_bundles)
    _record_ignored_bundles(prov, ignored_bundles, bundle_hashes,
                            ignored_evidence=ignored_evidence)
    expected_bundles = sorted(bundle_roles)
    shared_count = int(shared_shader_count)
    if shared_count < 0:
        _fail(f'invalid shared shader bundle count {shared_count} for {_rel(shared_shader_dir)}')
    prov.add_source('shared_shader_root', extra={'path': _shared_shader_root_value(shared_shader_dir), 'bundle_count': shared_count})
    prov.record('/source/shared_shader_root', _shared_shader_root_value(shared_shader_dir), 'human_choice',
                method='CLI --shared-shader-root/default convention', sources=['shared_shader_root'], requires_review=True)
    prov.record('/source/expected_shared_shader_bundles', shared_count, 'source',
                method='count of .unity3d bundles in shared shader root', sources=['shared_shader_root'])
    prov.record('/source/expected_total_bundles', len(expected_bundles) + shared_count, 'derived',
                method='sum character and shared shader bundle counts',
                sources=['shared_shader_root', *[f'bundle:{b}' for b in expected_bundles]])
    prov.record('/source/source_root', _rel(source_abs), 'source', method='resolved source costume directory', sources=[_rel(source_abs)])
    variants_cfg = ({'hq': 'HQ'} if hq_only else {'base': 'Base', 'hq': 'HQ'})
    prov.record('/source/variants', variants_cfg, 'derived',
                method=('declared HQ_ONLY profile: HQ variant only; base body geometry/texture bundles confirmed absent' if hq_only else 'source variant suffix convention base/_hq -> Base/HQ'),
                rule='hq -> HQ (HQ_ONLY; no Base coverage)' if hq_only else 'base -> Base; _hq -> HQ')
    if hq_only:
        prov.record('/source/variant_profile', 'hq-only', 'cli_option',
                    method='explicit init-config --variant-profile hq-only declaration',
                    rule='HQ_ONLY profile; Base variant checks reported NOT_APPLICABLE')
    elif requested_enabled is not None:
        prov.record('/source/enabled_variants', requested_enabled, 'cli_option',
                    method='explicit enabled variant policy for standard profile',
                    rule=('Base variant enabled; Base and HQ checks run' if 'base' in active_variants_cfg
                          else 'Base disabled (BASE_DISABLED): only enabled HQ variant validation/derivation runs; Base clips remain available for animation verification'))

    # Geometry and rigs from SkinnedMeshRenderer + Mesh assets.
    active_variants = list(active_variants_cfg)
    base_disabled = (not hq_only) and ('base' not in active_variants)
    scope_text = ('HQ-only configured variant' if hq_only else
                  ('HQ active variant (Base disabled)' if base_disabled else 'Base/HQ'))
    ignored_files = source_ignored_files(source_abs)
    body_base_stem = f'3d_md_body{costume_id}'
    body_hq_stem = f'3d_md_body{costume_id}_hq'
    head_base_stem = f'3d_chara_head_{char_id}_{costume_id}'
    head_hq_stem = f'3d_chara_head_{char_id}_{costume_id}_hq'
    all_geom_stems = {
        'base': {'body': body_base_stem, 'head': head_base_stem},
        'hq': {'body': body_hq_stem, 'head': head_hq_stem},
    }
    geom_stems = {v: all_geom_stems[v] for v in active_variants}
    renderer_items = []
    geometry_occurrences = []
    for variant in active_variants:
        for part in ('body', 'head'):
            stem = geom_stems[variant][part]
            b = bundles[stem]
            smrs = sorted(b['by_type'].get('SkinnedMeshRenderer', []),
                          key=lambda r: (G.gname(b['records'], G.ref_id(r['data'].get('m_GameObject'))) or '', r['path_id']))
            if not smrs:
                _fail(f'geometry bundle {stem}.unity3d has no SkinnedMeshRenderer')
            for smr in smrs:
                d = smr['data']
                renderer_name = G.gname(b['records'], G.ref_id(d.get('m_GameObject')))
                if not renderer_name:
                    _fail(f'SkinnedMeshRenderer @{smr["path_id"]} in {stem}.unity3d has no GameObject name')
                mesh_pid = G.ref_id(d.get('m_Mesh'))
                mesh_rec = b['records'].get(mesh_pid)
                if not mesh_rec or mesh_rec['type'] != 'Mesh':
                    _fail(f'renderer {renderer_name} in {stem}.unity3d references missing Mesh PathID {mesh_pid}')
                mesh_name = mesh_rec['data'].get('m_Name')
                if not mesh_name:
                    _fail(f'renderer {renderer_name} in {stem}.unity3d references unnamed mesh')
                submesh_count = len(mesh_rec['data'].get('m_SubMeshes', []) or [])
                mat_refs = d.get('m_Materials', []) or []
                if len(mat_refs) != submesh_count:
                    _fail(f'renderer {renderer_name} in {stem}.unity3d has {len(mat_refs)} material slots but mesh has {submesh_count} submeshes')
                mat_names = []
                mat_path_ids = []
                for ref in mat_refs:
                    pid = G.ref_id(ref)
                    mrec = b['records'].get(pid)
                    if not mrec or mrec['type'] != 'Material':
                        _fail(f'renderer {renderer_name} in {stem}.unity3d references missing material PathID {pid}')
                    nm = mrec['data'].get('m_Name')
                    if not nm:
                        _fail(f'unnamed material @{pid} referenced by {renderer_name} in {stem}.unity3d')
                    mat_names.append(nm)
                    mat_path_ids.append(pid)
                rig = G.rig_from_smr(b['records'], smr)
                if rig.get('duplicate_name_count', 0):
                    _fail(f'duplicate bone names in renderer {renderer_name} rig ({stem}.unity3d)')
                stats = _mesh_stats(stem, mesh_rec, context=source_context)
                mesh_key = prov.add_source(
                    f'mesh:{stem}:{mesh_name}@{mesh_rec["path_id"]}', bundle=stem + '.unity3d',
                    bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=mesh_name,
                    asset_path_id=mesh_rec['path_id'], dump_json_rel_path=f'{stem}/{mesh_rec["rel_path"]}',
                    extra={'vertex_count': stats['vertices'], 'raw_triangles': stats['raw_triangles'],
                           'duplicate_extra_face_count': stats['duplicate_extra_face_count'],
                           'max_influences': stats['max_influences']})
                rig_key = prov.add_source(
                    f'rig:{stem}:{renderer_name}@{smr["path_id"]}', bundle=stem + '.unity3d',
                    bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=renderer_name,
                    asset_path_id=smr['path_id'], dump_json_rel_path=f'{stem}/{smr["rel_path"]}',
                    extra={'bone_count_with_ancestors': rig['bone_count'], 'roots': rig['roots'],
                           'direct_bone_count': rig['direct_bone_count']})
                item = {
                    'variant': variant, 'part': part, 'bundle_stem': stem, 'bundle_file': stem + '.unity3d',
                    'renderer_name': renderer_name, 'mesh_name': mesh_name, 'mesh_path_id': mesh_pid,
                    'material_names': mat_names, 'material_path_ids': mat_path_ids,
                    'stats': stats, 'rig': rig, 'mesh_evidence': mesh_key, 'rig_evidence': rig_key,
                    'mesh_rel_path': mesh_rec['rel_path'], 'smr_rel_path': smr['rel_path'],
                    'smr_path_id': smr['path_id'],
                }
                renderer_items.append(item)
                geometry_occurrences.append(item)
    # Standard template has three renderer roles per variant; fail rather than silently drop extras.
    by_variant_renderers = defaultdict(list)
    for it in renderer_items:
        by_variant_renderers[(it['variant'], it['renderer_name'])].append(it)
    for key, vals in by_variant_renderers.items():
        if len(vals) != 1:
            _fail(f'ambiguous multiple renderers for {key}: {len(vals)}')
    for variant in active_variants:
        names_v = sorted(it['renderer_name'] for it in renderer_items if it['variant'] == variant)
        if names_v != ['M_Body', 'M_Cheek', 'M_Head']:
            _fail(f'unexpected renderer set for {variant}: {names_v}; expected M_Body/M_Cheek/M_Head')
    mesh_name_set = {it['mesh_name'] for it in geometry_occurrences}
    if mesh_name_set != {'M_Body', 'M_Head', 'M_Cheek'}:
        _fail(f'unexpected mesh names derived from source: {sorted(mesh_name_set)}')
    canon_mesh_order = ['M_Body', 'M_Head', 'M_Cheek']
    total_vertices = sum(it['stats']['vertices'] for it in geometry_occurrences)
    total_raw_tris = sum(it['stats']['raw_triangles'] for it in geometry_occurrences)
    total_unique_tris = sum(it['stats']['unique_triangles'] for it in geometry_occurrences)
    max_infl = max(it['stats']['max_influences'] for it in geometry_occurrences)
    total_shape_keys = sum(it['stats']['shape_keys'] for it in geometry_occurrences)
    all_mesh_sources = [it['mesh_evidence'] for it in geometry_occurrences]
    prov.record('/geometry/expected_mesh_names', canon_mesh_order, 'derived', method='unique mesh names from SkinnedMeshRenderer mesh assets',
                sources=all_mesh_sources, rule='canonical order M_Body, M_Head, M_Cheek')
    prov.record('/geometry/expected_source_mesh_occurrences', len(geometry_occurrences), 'source',
                method=f'count of SkinnedMeshRenderer mesh occurrences across {scope_text} body/head bundles', sources=all_mesh_sources)
    prov.record('/geometry/expected_total_vertices', total_vertices, 'derived', method='sum source m_VertexData.m_VertexCount over all mesh occurrences', sources=all_mesh_sources)
    prov.record('/geometry/expected_raw_triangles', total_raw_tris, 'derived', method='sum decoded index buffers / 3 over all mesh occurrences', sources=all_mesh_sources)
    prov.record('/geometry/expected_unique_triangles', total_unique_tris, 'derived', method='sum unique sorted triangle faces after duplicate cleanup', sources=all_mesh_sources)
    prov.record('/geometry/max_influences', max_infl, 'derived', method='max nonzero blend weights per vertex decoded from raw mesh buffers', sources=all_mesh_sources)
    prov.record('/geometry/expected_shape_keys', total_shape_keys, 'derived', method='sum m_Shapes.channels counts across mesh occurrences', sources=all_mesh_sources)
    if active_variants == ['base', 'hq']:
        configured_bundle_stems = {'body_base': body_base_stem, 'body_hq': body_hq_stem,
                                   'head_base': head_base_stem, 'head_hq': head_hq_stem}
    else:
        configured_bundle_stems = {}
        for v in active_variants:
            configured_bundle_stems[f'body_{v}'] = all_geom_stems[v]['body']
            configured_bundle_stems[f'head_{v}'] = all_geom_stems[v]['head']
    prov.record('/geometry/bundle_stems', configured_bundle_stems, 'source',
                method=f'bundle stems selected by role/{scope_text} pattern',
                sources=[f'bundle:{s}.unity3d' for s in configured_bundle_stems.values()])

    # Armature: body/head unions from rig parent maps; fail if base/HQ differ or ambiguity.
    body_maps = {}
    head_maps = {}
    for variant in active_variants:
        bmap = {}
        for it in renderer_items:
            if it['variant'] == variant and it['part'] == 'body':
                bmap.update(it['rig']['parent_map'])
        hmap = {}
        for it in renderer_items:
            if it['variant'] == variant and it['part'] == 'head':
                hmap.update(it['rig']['parent_map'])
        body_maps[variant] = bmap
        head_maps[variant] = hmap
    if set(body_maps) == {'base', 'hq'} and body_maps['base'] != body_maps['hq']:
        _fail('ambiguous armature: body rig names/parents differ between Base and HQ; single expected_body_bones cannot represent both')
    if set(head_maps) == {'base', 'hq'} and head_maps['base'] != head_maps['hq']:
        _fail('ambiguous armature: head rig names/parents differ between Base and HQ; single expected_head_bones cannot represent both')
    rig_variant = 'base' if 'base' in active_variants else active_variants[0]
    body_parent = body_maps[rig_variant]
    head_parent = head_maps[rig_variant]
    body_bones = set(body_parent)
    head_bones = set(head_parent)
    shared_bones = sorted(body_bones & head_bones)
    roots = sorted(n for n, p in body_parent.items() if p is None)
    if len(roots) != 1:
        _fail(f'ambiguous armature root bone: expected 1 body root, found {roots}')
    root_bone = roots[0]
    if 'Head' not in head_bones or head_parent.get('Head') not in shared_bones:
        _fail('cannot derive attachment bone: Head or its parent is not shared between body and head rigs')
    attachment_bone = head_parent['Head']
    # Canonical path of Head in the combined/body skeleton
    chain = []
    cur = 'Head'
    seen = set()
    while cur is not None:
        if cur in seen:
            _fail('cycle in armature parent map while deriving canonical Head path')
        seen.add(cur)
        chain.append(cur)
        cur = body_parent.get(cur)
        if cur is None and 'Head' not in body_parent:
            _fail('body rig does not contain shared Head bone; cannot derive canonical animation path prefix')
    chain.reverse()
    if chain[0] != root_bone:
        _fail(f'cannot derive canonical Head path: starts at {chain[0]!r}, expected root {root_bone!r}')
    canonical_prefix = '/'.join(chain) + '/'
    rig_evidence = [it['rig_evidence'] for it in renderer_items]
    prov.record('/armature/root_bone', root_bone, 'source', method='unique root of body rig parent map (HQ_ONLY)' if hq_only else 'unique root of body rig parent map', sources=rig_evidence)
    prov.record('/armature/expected_body_bones', len(body_bones), 'derived', method='union body rig bone names (HQ-only)' if hq_only else 'union body rig bone names (Base/HQ equal)', sources=rig_evidence)
    prov.record('/armature/expected_head_bones', len(head_bones), 'derived', method='union head rig bone names (HQ-only)' if hq_only else 'union head rig bone names (Base/HQ equal)', sources=rig_evidence)
    prov.record('/armature/expected_union_bones', len(body_bones | head_bones), 'derived', method='size of body ∪ head bone name sets', sources=rig_evidence)
    prov.record('/armature/expected_shared_bones', shared_bones, 'derived', method='sorted intersection of body/head bone names', sources=rig_evidence)
    prov.record('/armature/attachment_bone', attachment_bone, 'human_choice',
                method='shared parent of Head derived from head rig parent map; proposed topology-based attachment choice',
                sources=rig_evidence, requires_review=True,
                rule='attachment bone interpretation/allocation is a modeling choice; topology proposes shared parent of Head')
    prov.record('/armature/alignment_note', f'align head at shared {attachment_bone} using measured attachment world transform; preserve body bones and add head-only descendants',
                'template_rule', method='standard alignment prose generated from derived attachment bone', sources=[f'rig-derived:{attachment_bone}'])

    armature_names = {}
    for variant in active_variants:
        armature_names[variant] = {
            'body': _animator_name(bundles[geom_stems[variant]['body']], geom_stems[variant]['body'] + '.unity3d'),
            'head': _animator_name(bundles[geom_stems[variant]['head']], geom_stems[variant]['head'] + '.unity3d'),
        }
    prov.record('/geometry/armature_names', armature_names, 'source',
                method=f'Animator GameObject name (trimmed) in each active body/head source bundle ({scope_text})',
                sources=[f'bundle:{s}.unity3d' for v in active_variants for s in (geom_stems[v]['body'], geom_stems[v]['head'])])

    # Textures: gather globally, fail conflicting duplicate definitions.
    # Inactive variants and clips-only head bundles are not data sources. For the
    # declared hq-only profile include only textures referenced by HQ materials
    # (plus declared INFERRED overrides) and record excluded textures as unused.
    def _data_bundle_active(stem):
        role = bundle_roles.get(stem + '.unity3d')
        if role is None:
            return True
        if role == 'head_animation_clips_only':
            return False
        rv = _role_variant(role, stem + '.unity3d')
        return rv is None or rv in active_variants
    data_scan_stems = [stem for stem in sorted(bundles) if _data_bundle_active(stem)]
    all_texture_occurrences = []
    for stem in data_scan_stems:
        b = bundles[stem]
        for rec in sorted(b['by_type'].get('Texture2D', []), key=lambda r: ((r['data'].get('m_Name') or ''), r['path_id'])):
            d = rec['data']
            nm = d.get('m_Name')
            if not nm or 'm_Width' not in d or 'm_Height' not in d or 'm_TextureFormat' not in d:
                _fail(f'malformed Texture2D in {stem}.unity3d @{rec["path_id"]}')
            all_texture_occurrences.append({
                'stem': stem, 'bundle': stem + '.unity3d', 'path_id': rec['path_id'], 'name': nm,
                'width': int(d['m_Width']), 'height': int(d['m_Height']), 'format_raw': int(d['m_TextureFormat']),
                'rel_path': rec['rel_path'],
            })

    # Pre-gather material records for active variants; hq-only texture filtering and
    # generic pattern-based inferred overrides need the source material references first.
    raw_material_records = []
    for stem in data_scan_stems:
        b = bundles[stem]
        variant = 'hq' if stem.endswith('_hq') else 'base'
        if variant not in active_variants:
            continue
        for rec in sorted(b['by_type'].get('Material', []), key=lambda r: ((r['data'].get('m_Name') or ''), r['path_id'])):
            raw_material_records.append((stem, b, rec))
    texture_overrides_cfg = []
    override_by_key = {}
    unused_texture_occurrences = []
    base_head_textures_unused = []
    all_tex_by_name = defaultdict(list)
    all_tex_by_pid = defaultdict(list)
    for tx in all_texture_occurrences:
        all_tex_by_name[tx['name']].append(tx)
        all_tex_by_pid[tx['path_id']].append(tx)
    referenced_texture_names = set()
    policy_override_count = 0
    # Variant-aware policy for approved ColorBlend body _ble source-unset _MainTex.
    # Strict checks: material/bundle variant, exact variant-matching texture name,
    # unique active occurrence, costume identity, renderer/submesh UV0 within [0,1].
    # Missing/ambiguous candidates fail REQUIRES_REVIEW; no cross-variant fallback.
    for stem, b, rec in raw_material_records:
        md = rec['data']
        mat_name = md.get('m_Name') or ''
        shader_pid = G.ref_id(md.get('m_Shader') or {})
        shader_rec = b['records'].get(shader_pid)
        if not shader_rec or shader_rec['type'] != 'Shader':
            continue
        sd = shader_rec['data']
        shader_name = (sd.get('m_ParsedForm') or {}).get('m_Name') or sd.get('m_Name')
        if shader_name != TBP.COLORBLEND_SHADER:
            continue
        prop_tex = {}
        for e in (md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []):
            if isinstance(e, dict) and 'Key' in e:
                prop_tex[str(e['Key'])] = ((e.get('Value') or {}).get('m_Texture') or {})
        if prop_tex.get('_MainTex', {}).get('m_PathID') not in (0, None):
            continue
        variant = TBP.material_variant_for_bundle_stem(stem)
        try:
            if not TBP.is_policy_material_name(mat_name):
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: material {mat_name} has source-unset _MainTex and is not covered '
                    f'by approved variant-aware policy {TBP.POLICY_ID}')
            for prop in TBP.POLICY_UNSET_PROPERTIES:
                if prop_tex.get(prop, {}).get('m_PathID') not in (0, None):
                    raise TBP.TextureBindingReviewRequired(
                        f'{TBP.REQUIRES_REVIEW}: material {mat_name}.{prop} must remain unset under '
                        f'policy {TBP.POLICY_ID}')
            slots = TBP.find_material_slots(renderer_items, variant, mat_name)
            if len(slots) != 1:
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: material {mat_name} maps to {len(slots)} renderer slots; '
                    'expected exactly one for UV compatibility verification')
            slot_item, slot_index = slots[0]
            mesh_rec = bundles[slot_item['bundle_stem']]['records'].get(slot_item['mesh_path_id'])
            if not mesh_rec or mesh_rec['type'] != 'Mesh':
                raise TBP.TextureBindingReviewRequired(
                    f'{TBP.REQUIRES_REVIEW}: material {mat_name} renderer mesh is missing for UV verification')
            uv_bounds = TBP.uv_bounds_for_material_slot(
                slot_item, slot_index, mesh_rec['data'], slot_item['bundle_stem'], source_context)
            resolved = TBP.resolve_policy_texture(
                mat_name, shader_name, variant, all_texture_occurrences,
                costume_id=costume_id, uv_bounds=uv_bounds)
        except TBP.TextureBindingReviewRequired as exc:
            _fail(str(exc))
        target = resolved['texture_name']
        ov = {
            'variant': variant,
            'material': mat_name,
            'property': TBP.POLICY_PROPERTY,
            'texture_name': target,
            'binding_state': 'INFERRED',
            'source_binding_state': 'SOURCE_UNSET',
            'reason': TBP.suggestion_reason(
                mat_name, variant, target, costume_id=costume_id, uv_bounds=uv_bounds),
        }
        texture_overrides_cfg.append(ov)
        override_by_key[(variant, mat_name, TBP.POLICY_PROPERTY)] = ov
        referenced_texture_names.add(target)
        policy_override_count += 1
    if hq_only:
        for stem, b, rec in raw_material_records:
            md = rec['data']
            mat_name = md.get('m_Name') or ''
            for e in (md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []):
                if not isinstance(e, dict) or 'Key' not in e:
                    continue
                pid = ((e.get('Value') or {}).get('m_Texture') or {}).get('m_PathID')
                if pid not in (0, None):
                    entries = all_tex_by_pid.get(int(pid), [])
                    names_for_pid = sorted({x['name'] for x in entries})
                    if not names_for_pid:
                        _fail(f'material {mat_name} in {stem}.unity3d references unresolved texture PathID {pid} for {e["Key"]}')
                    if len(names_for_pid) > 1:
                        _fail(f'material {mat_name} in {stem}.unity3d texture PathID {pid} resolves to ambiguous names {names_for_pid}')
                    referenced_texture_names.add(names_for_pid[0])
        # Generic inferred cheek override convention (no character-specific branch):
        # for hq-only, when a HQ cheek material has both _MainTex/_MainTexAlpha unset,
        # use this costume's own HQ-head tx_chr<id>_<costume>_cheek_C/_cheek_A pair.
        hq_head_stem = f'3d_chara_head_{char_id}_{costume_id}_hq'
        for stem, b, rec in raw_material_records:
            md = rec['data']
            mat_name = md.get('m_Name') or ''
            variant = 'hq' if stem.endswith('_hq') else 'base'
            if variant != 'hq' or not mat_name.endswith('_cheek'):
                continue
            prop_tex = {}
            for e in (md.get('m_SavedProperties', {}).get('m_TexEnvs', []) or []):
                if isinstance(e, dict) and 'Key' in e:
                    prop_tex[str(e['Key'])] = ((e.get('Value') or {}).get('m_Texture') or {})
            if '_MainTex' not in prop_tex or '_MainTexAlpha' not in prop_tex:
                continue
            if prop_tex['_MainTex'].get('m_PathID') not in (0, None) or prop_tex['_MainTexAlpha'].get('m_PathID') not in (0, None):
                continue
            targets = {'_MainTex': f'tx_chr{char_id}_{costume_id}_cheek_C',
                       '_MainTexAlpha': f'tx_chr{char_id}_{costume_id}_cheek_A'}
            chosen = {}
            for prop, tname in targets.items():
                matches = [x for x in all_tex_by_name.get(tname, []) if x['stem'] == hq_head_stem]
                if len(matches) != 1 or matches[0]['name'] != tname:
                    chosen = {}
                    break
                chosen[prop] = tname
            if set(chosen) != set(targets):
                continue
            reason = ("__REQUIRES_HUMAN_REVIEW_SUGGESTED_OVERRIDE__ SUGGESTION ONLY (not approved): "
                      "HQ_ONLY declared profile: source material _MainTex/_MainTexAlpha are SOURCE_UNSET "
                      "(PathID 0); suggested inferred binding uses this costume's own HQ-head cheek texture "
                      "convention (_MainTex=tx_chr<character_id>_<costume_id>_cheek_C, "
                      "_MainTexAlpha=tx_chr<character_id>_<costume_id>_cheek_A). "
                      "Approve by replacing/removing this __REQUIRES_HUMAN_REVIEW_ marker in materials.texture_overrides; "
                      "run rejects the draft until approved. No borrowing from other costumes.")
            for prop in ('_MainTex', '_MainTexAlpha'):
                ov = {'variant': 'hq', 'material': mat_name, 'property': prop,
                      'texture_name': chosen[prop], 'binding_state': 'INFERRED',
                      'source_binding_state': 'SOURCE_UNSET', 'reason': reason}
                texture_overrides_cfg.append(ov)
                override_by_key[('hq', mat_name, prop)] = ov
                referenced_texture_names.add(chosen[prop])
        texture_occurrences = [tx for tx in all_texture_occurrences if tx['name'] in referenced_texture_names]
        unused_texture_occurrences = [tx for tx in all_texture_occurrences if tx['name'] not in referenced_texture_names]
        # The clips-only base head bundle is not a texture source; list its textures as unused.
        if head_base_stem in bundles:
            for rec in sorted(bundles[head_base_stem]['by_type'].get('Texture2D', []),
                              key=lambda r: ((r['data'].get('m_Name') or ''), r['path_id'])):
                d = rec['data']
                if d.get('m_Name'):
                    base_head_textures_unused.append({
                        'bundle': head_base_stem + '.unity3d', 'name': d.get('m_Name'),
                        'path_id': rec['path_id'], 'width': d.get('m_Width'), 'height': d.get('m_Height'),
                        'format_raw': d.get('m_TextureFormat'), 'reason': 'base head bundle is clips-only for HQ_ONLY profile; same texture selected from HQ head when referenced'})
    else:
        texture_occurrences = all_texture_occurrences

    texture_by_name = defaultdict(list)
    texture_entries_by_pid = defaultdict(list)
    for t in texture_occurrences:
        texture_by_name[t['name']].append(t)
        texture_entries_by_pid[t['path_id']].append(t)
    texture_plan = []
    for nm in sorted(texture_by_name):
        entries = texture_by_name[nm]
        sigs = {(e['path_id'], e['width'], e['height'], e['format_raw']) for e in entries}
        if len(sigs) > 1:
            _fail(f'ambiguous texture {nm}: conflicting PathID/dimensions/format across bundles: {sorted(sigs)}')
        chosen = sorted(entries, key=lambda e: e['stem'])[0]
        ev_key = prov.add_source(
            f'texture:{nm}', bundle=chosen['bundle'], bundle_sha256=bundle_hashes[chosen['bundle']]['sha256'],
            asset_name=nm, asset_path_id=chosen['path_id'],
            dump_json_rel_path=f"{chosen['stem']}/{chosen['rel_path']}",
            extra={'occurrences': [{'bundle': e['bundle'], 'path_id': e['path_id'], 'width': e['width'], 'height': e['height'],
                                    'format_raw': e['format_raw']} for e in sorted(entries, key=lambda x: x['stem'])]})
        texture_plan.append({
            'name': nm, 'source_bundle': chosen['stem'], 'source_path_id': chosen['path_id'],
            'source_format_raw': chosen['format_raw'], 'width': chosen['width'], 'height': chosen['height'],
        })
        prov.record(f'/materials/texture_plan/{len(texture_plan)-1}', texture_plan[-1], 'source',
                    method='source Texture2D metadata; duplicate names with identical metadata choose lexicographically first bundle',
                    sources=[ev_key])
    texture_bundles = sorted({t['stem'] for t in texture_occurrences})
    prov.record('/materials/texture_plan', texture_plan, 'source',
                method=('deduplicated source Texture2D assets referenced by HQ materials and declared overrides (HQ_ONLY)' if hq_only else 'deduplicated source Texture2D assets sorted by name'),
                sources=[f'texture:{t}' for t in sorted(texture_by_name)])
    prov.record('/materials/texture_bundles', texture_bundles, 'source', method='sorted character bundles containing at least one Texture2D asset',
                sources=[f'bundle:{s}.unity3d' for s in texture_bundles])
    prov.record('/materials/expected_texture_occurrences', len(texture_occurrences), 'source',
                method=('count of HQ-material-referenced Texture2D occurrences in allowed bundles (HQ_ONLY; unused/base-only excluded)' if hq_only else 'count of Texture2D assets across character bundles (including base/HQ duplicates)'),
                sources=[f'texture:{n}' for n in sorted(texture_by_name)])
    prov.record('/materials/expected_unique_texture_names', len(texture_by_name), 'derived',
                method=('unique included Texture2D asset names (HQ_ONLY referenced set)' if hq_only else 'unique Texture2D asset names across character bundles'),
                sources=[f'texture:{n}' for n in sorted(texture_by_name)])
    prov.record('/materials/texture_export_asset_count_expected', len(texture_occurrences), 'derived',
                method=('expected exported PNG count equals included HQ_ONLY texture occurrence count' if hq_only else 'expected exported PNG count equals Texture2D occurrence count'),
                sources=[f'bundle:{s}.unity3d' for s in texture_bundles])

    # Materials/shader bindings.
    material_records = raw_material_records
    if not material_records:
        _fail('no Material assets found in character source bundles')
    material_plan = []
    material_sources_for_names = []
    used_material_keys = set()
    embedded_shader_names = set()
    for stem in data_scan_stems:
        for srec in bundles[stem]['by_type'].get('Shader', []):
            sd = srec['data']
            sn = (sd.get('m_ParsedForm') or {}).get('m_Name') or sd.get('m_Name')
            if not sn:
                _fail(f'unnamed Shader asset in {stem}.unity3d @{srec["path_id"]}')
            embedded_shader_names.add(sn)
    for stem, b, rec in material_records:
        md = rec['data']
        mat_name = md.get('m_Name')
        variant = 'hq' if stem.endswith('_hq') else 'base'
        key = (variant, mat_name)
        if key in used_material_keys:
            _fail(f'ambiguous duplicate material key {key} across source bundles')
        used_material_keys.add(key)
        shader_ref = md.get('m_Shader') or {}
        shader_pid = G.ref_id(shader_ref)
        shader_rec = b['records'].get(shader_pid)
        if not shader_rec or shader_rec['type'] != 'Shader':
            _fail(f'material {mat_name} in {stem}.unity3d references unresolved shader PathID {shader_pid}')
        sd = shader_rec['data']
        shader_name = (sd.get('m_ParsedForm') or {}).get('m_Name') or sd.get('m_Name')
        if not shader_name:
            _fail(f'material {mat_name} in {stem}.unity3d shader PathID {shader_pid} has no shader name')
        raw_kw = md.get('m_ShaderKeywords')
        if raw_kw is None:
            raw_kw = ''
        elif isinstance(raw_kw, list):
            raw_kw = ' '.join(str(x) for x in raw_kw)
        elif not isinstance(raw_kw, str):
            _fail(f'material {mat_name} in {stem}.unity3d has unsupported m_ShaderKeywords type {type(raw_kw).__name__}')
        raw_refs = _material_texture_bindings(rec, b, stem, texture_entries_by_pid, prov)
        override_map_mat = {prop: ov for (v, mn, prop), ov in override_by_key.items() if v == variant and mn == mat_name}
        bindings = []
        binding_evidence = []
        binding_sources = []
        for r in raw_refs:
            prop = r['property']
            ov = override_map_mat.get(prop)
            ev = None
            if ov is not None:
                if r['required'] or r['binding_state'] != 'unset_or_default_texture':
                    _fail(f"inferred override {mat_name}.{prop} requires SOURCE_UNSET source state, found {r['binding_state']}")
                target = ov['texture_name']
                entries = texture_by_name.get(target, [])
                if not entries:
                    _fail(f"inferred override {mat_name}.{prop} references unknown texture {target}")
                chosen = sorted(entries, key=lambda e: e['stem'])[0]
                ev = prov.add_source(
                    f'texture:{target}', bundle=chosen['bundle'], bundle_sha256=bundle_hashes[chosen['bundle']]['sha256'],
                    asset_name=chosen['name'], asset_path_id=chosen['path_id'],
                    dump_json_rel_path=f"{chosen['stem']}/{chosen['rel_path']}",
                    extra={'occurrences': [{'bundle': e['bundle'], 'path_id': e['path_id']} for e in sorted(entries, key=lambda x: x['stem'])],
                           'binding_state': 'INFERRED', 'source_binding_state': 'SOURCE_UNSET'})
                binding = {'property': prop, 'binding_state': 'INFERRED',
                           'source_binding_state': 'SOURCE_UNSET',
                           'texture_name': target, 'required': True}
            else:
                if r['required']:
                    entries = texture_entries_by_pid[r['_pid']]
                    chosen = sorted(entries, key=lambda e: e['stem'])[0]
                    ev = prov.add_source(
                        f'texture:{r["texture_name"]}', bundle=chosen['bundle'], bundle_sha256=bundle_hashes[chosen['bundle']]['sha256'],
                        asset_name=chosen['name'], asset_path_id=chosen['path_id'],
                        dump_json_rel_path=f"{chosen['stem']}/{chosen['rel_path']}",
                        extra={'occurrences': [{'bundle': e['bundle'], 'path_id': e['path_id']} for e in sorted(entries, key=lambda x: x['stem'])]})
                    binding_evidence.append(ev)
                binding = {'property': r['property'], 'binding_state': r['binding_state'],
                           'texture_name': r['texture_name'], 'required': r['required']}
            bindings.append(binding)
            binding_sources.append(ev)
        mat_key = prov.add_source(
            f'material:{stem}:{mat_name}@{rec["path_id"]}', bundle=stem + '.unity3d',
            bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=mat_name,
            asset_path_id=rec['path_id'], dump_json_rel_path=f'{stem}/{rec["rel_path"]}',
            extra={'shader_name': shader_name, 'shader_path_id': shader_pid, 'shader_asset_path_id': shader_pid})
        shader_key = prov.add_source(
            f'shader:{stem}:{shader_name}@{shader_pid}', bundle=stem + '.unity3d',
            bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=shader_name,
            asset_path_id=shader_pid, dump_json_rel_path=f'{stem}/{shader_rec["rel_path"]}')
        entry = {
            'bundle': stem,
            'variant': variant,
            'name': mat_name,
            'shader_name': shader_name,
            'shader_path_id': shader_pid,
            'source_path_id': rec['path_id'],
            'shader_keywords': raw_kw,
            'texture_bindings': bindings,
        }
        idx = len(material_plan)
        provenance_entry = dict(entry)
        prov.record(f'/materials/material_plan/{idx}', provenance_entry, 'source',
                    method='source Material JSON: m_Name, m_Shader PathID -> Shader m_ParsedForm name, m_ShaderKeywords, m_TexEnvs path IDs -> Texture2D names',
                    sources=[mat_key, shader_key, *binding_evidence])
        prov.record(f'/materials/material_plan/{idx}/bundle', stem, 'source', method='source bundle stem', sources=[mat_key])
        prov.record(f'/materials/material_plan/{idx}/variant', variant, 'derived', method='bundle stem _hq suffix -> hq/base', sources=[mat_key])
        prov.record(f'/materials/material_plan/{idx}/name', mat_name, 'source', method='Material m_Name', sources=[mat_key])
        prov.record(f'/materials/material_plan/{idx}/shader_name', shader_name, 'source', method='Shader m_ParsedForm.m_Name', sources=[shader_key])
        prov.record(f'/materials/material_plan/{idx}/shader_path_id', shader_pid, 'source', method='Material m_Shader.m_PathID', sources=[mat_key, shader_key])
        prov.record(f'/materials/material_plan/{idx}/source_path_id', rec['path_id'], 'source', method='Material asset PathID', sources=[mat_key])
        prov.record(f'/materials/material_plan/{idx}/shader_keywords', raw_kw, 'source', method='Material m_ShaderKeywords', sources=[mat_key])
        for bi, b in enumerate(bindings):
            if b.get('binding_state') == 'INFERRED':
                prov.record(f'/materials/material_plan/{idx}/texture_bindings/{bi}', b, 'inferred_override',
                            method='declared INFERRED binding override applied to SOURCE_UNSET source PathID 0; source state retained in source_binding_state',
                            sources=[mat_key] + ([binding_sources[bi]] if binding_sources[bi] else []))
            else:
                prov.record(f'/materials/material_plan/{idx}/texture_bindings/{bi}', b, 'source',
                            method='Material m_TexEnvs entry; m_Texture.m_PathID=0 => SOURCE_UNSET otherwise resolved Texture2D',
                            sources=[mat_key] + ([binding_sources[bi]] if binding_sources[bi] else []))
        material_plan.append(entry)
        material_sources_for_names.append(mat_key)
    if texture_overrides_cfg:
        ov_sources = [k for k in prov.sources if k.startswith('texture:') and prov.sources[k].get('binding_state') == 'INFERRED']
        prov.record('/materials/texture_overrides', texture_overrides_cfg, 'inferred_override',
                    method=('declared config texture_binding_overrides for SOURCE_UNSET slots; INFERRED binding state recorded separately from source state; generated by variant-aware ColorBlend body _ble _MainTex policy and/or HQ_ONLY cheek convention'
                            if policy_override_count else
                            'declared config texture_binding_overrides for HQ_ONLY; source binding state SOURCE_UNSET recorded separately from INFERRED binding; generated by generic costume HQ-head cheek convention rule'),
                    sources=ov_sources, requires_review=True)
    shader_used = sorted({m['shader_name'] for m in material_plan})
    shader_extra = sorted(embedded_shader_names - set(shader_used))
    if set(shader_used) - embedded_shader_names:
        _fail(f'material shader names missing from embedded shader assets: {sorted(set(shader_used) - embedded_shader_names)}')
    prov.record('/materials/expected_material_occurrences', len(material_plan), 'source',
                method='count of Material assets across character source bundles', sources=material_sources_for_names)
    prov.record('/materials/expected_unique_material_names', len({m['name'] for m in material_plan}), 'derived',
                method='unique Material m_Name values', sources=material_sources_for_names)
    prov.record('/materials/material_plan', material_plan, 'source',
                method='Material assets sorted by (bundle stem, material name)', sources=material_sources_for_names)
    prov.record('/materials/shader_names_used', shader_used, 'derived',
                method='sorted unique shader names referenced by source materials', sources=material_sources_for_names)
    prov.record('/materials/shader_names_embedded_extra', shader_extra, 'derived',
                method='sorted embedded Shader asset names across character bundles minus shader_names_used',
                sources=[f'shader:{s}' for s in sorted(embedded_shader_names)])
    template_dir = resolve_config_path(defaults['tools']['shader_template_dir'], legacy_root=ROOT)
    template_set, template_key = _select_template_set(shader_used + shader_extra, template_dir, prov)
    try:
        _resolved_templates = shader_registry.resolve_template_set(template_dir, template_set)
        shader_registry.validate_no_blocked_materials(
            _resolved_templates, [m['name'] for m in material_plan], context=f'config {character_name} / {costume_name}')
    except shader_registry.ShaderRegistryError as exc:
        _fail(str(exc))
    prov.record('/materials/shader_template_set', template_set, 'source',
                method='minimal shared shader registry template set covering all used and embedded-extra shader names',
                sources=[template_key], rule='fail if none or multiple minimal candidate sets')
    prov.record('/names/shader_template_set', template_set, 'source',
                method='same shared registry selection as materials.shader_template_set', sources=[template_key])

    # Renderer plan in actual source SkinnedMeshRenderer m_Materials order.
    renderer_plan = []
    rank = {'M_Body': 0, 'M_Cheek': 1, 'M_Head': 2}
    for variant in active_variants:
        items = [it for it in renderer_items if it['variant'] == variant]
        for it in sorted(items, key=lambda x: (rank.get(x['renderer_name'], 99), x['renderer_name'])):
            rn = it['renderer_name']
            if rn == 'M_Body':
                suffix = 'Body'
            elif rn == 'M_Head':
                suffix = 'Head'
            elif rn == 'M_Cheek':
                suffix = 'M_Cheek'
            else:
                _fail(f'cannot derive renderer suffix for unknown source renderer {rn!r}')
            slots = []
            for i, mn in enumerate(it['material_names']):
                mat_exists = any(m['bundle'] == it['bundle_stem'] and m['name'] == mn and m['variant'] == variant for m in material_plan)
                if not mat_exists:
                    _fail(f'renderer {rn} in {it["bundle_stem"]}.unity3d references material not in derived material plan: {mn}')
                slots.append({'slot_index': i, 'material_name': mn})
            renderer_plan.append({'variant': variant, 'source_renderer': rn, 'suffix': suffix, 'slots': slots})
            idx = len(renderer_plan) - 1
            prov.record(f'/materials/renderer_plan/{idx}', renderer_plan[-1], 'source',
                        method=('SkinnedMeshRenderer.m_Materials order resolved to Material names; variant order hq only (HQ_ONLY)' if hq_only else 'SkinnedMeshRenderer.m_Materials order resolved to Material names; variant order base then hq'),
                        sources=[it['rig_evidence']])
            prov.record(f'/materials/renderer_plan/{idx}/suffix', suffix, 'human_choice',
                        method='standard renderer suffix naming convention (M_Body->Body, M_Head->Head, M_Cheek->M_Cheek)',
                        sources=[it['rig_evidence']], requires_review=True)
    prov.record('/materials/renderer_plan', renderer_plan, 'source',
                method=('one entry per source SkinnedMeshRenderer; slot order from m_Materials; variant hq only (HQ_ONLY)' if hq_only else 'one entry per source SkinnedMeshRenderer; slot order from m_Materials; variants base then hq'),
                sources=[it['rig_evidence'] for it in renderer_items])

    # Animation inventory via source_anim helpers using fresh dumps.
    head_bundles = sorted(stem for stem in bundles if bundles[stem]['by_type'].get('AnimationClip'))
    if len(head_bundles) != 2:
        _fail(f'ambiguous animation bundles: expected 2 clip-bearing bundles, found {head_bundles}')
    if set(head_bundles) != {head_base_stem, head_hq_stem}:
        _fail(f'animation clips found in unexpected bundles: {head_bundles}; expected {[head_base_stem, head_hq_stem]}')
    merged_tos, tos_by = A.collect_avatar_tos(head_bundles, index=bundle_index)
    if not merged_tos:
        _fail(f'no Avatar TOS table in clip-bearing head bundles {head_bundles}; cannot resolve animation target hashes')
    geom_head_for_rest = geom_stems[rig_variant]['head']
    rest_by = {stem: A.source_rest_for_bundle_or_fallback(stem, geom_head_for_rest, index=bundle_index) for stem in head_bundles}
    raw_by_pid = {}
    for stem in head_bundles:
        for rec in sorted(bundles[stem]['by_type'].get('AnimationClip', []), key=lambda r: (r['path_id'],)):
            cname = rec['data'].get('m_Name')
            if not cname:
                _fail(f'unnamed AnimationClip in {stem}.unity3d @{rec["path_id"]}')
            try:
                meta = A.decode_clip(rec, tos_by[stem])
                va = A.clip_value_analysis(meta, rest_by[stem])
            except Exception as exc:
                _fail(f'failed to decode source clip {cname} in {stem}.unity3d: {exc}')
            if meta.get('unresolved_target_hash_count'):
                _fail(f'clip {cname} in {stem}.unity3d has unresolved target hashes: {meta["unresolved_target_hash_count"]}')
            raw_by_pid.setdefault(rec['path_id'], {})[stem] = {
                'rec': rec, 'meta': meta, 'va': va, 'source_name': cname}
    for pid, per in sorted(raw_by_pid.items()):
        if set(per) != set(head_bundles):
            base_name = next(iter(per.values()))['source_name'] if per else '<missing>'
            _fail(f'clip PathID {pid} ({base_name}) is not present in every clip-bearing head bundle: {sorted(per)}')
        base = per[head_bundles[0]]
        for stem in head_bundles[1:]:
            other = per[stem]
            if (base['meta']['definition_sha256'] != other['meta']['definition_sha256'] or
                    base['meta']['constant_clip_values'] != other['meta']['constant_clip_values'] or
                    base['meta']['binding_records'] != other['meta']['binding_records']):
                _fail(f'clip PathID {pid} ({base["source_name"]}) differs between {head_bundles[0]} and {stem}; ambiguous animation source')
    naming_entries = [
        {'path_id': pid, 'source_name': per[head_bundles[0]]['source_name'],
         'signature': clip_naming.clip_value_signature(per[head_bundles[0]]['meta'])}
        for pid, per in sorted(raw_by_pid.items())
    ]
    naming = clip_naming.resolve_clip_names(
        naming_entries,
        controller_names=clip_naming.controller_clip_names([bundles[s] for s in head_bundles]),
        container_names=clip_naming.container_clip_names([bundles[s] for s in head_bundles]),
        reference=clip_reference, character_id=char_id, costume_id=costume_id)
    resolution_by_pid = {e['path_id']: e for e in naming['entries']}
    clip_sources = []
    for stem in head_bundles:
        for rec in sorted(bundles[stem]['by_type'].get('AnimationClip', []),
                          key=lambda r: ((r['data'].get('m_Name') or ''), r['path_id'])):
            pid = rec['path_id']
            cname = rec['data'].get('m_Name')
            res = resolution_by_pid[pid]
            logical = res['logical_name']
            if naming['needs_resolution']:
                extra = {'source_name': cname, 'name_source': res['name_source'],
                         'inferred': res['inferred']}
                if res.get('working_costume'):
                    extra['working_costume'] = res['working_costume']
                if res.get('working_clip'):
                    extra['working_clip'] = res['working_clip']
                clip_sources.append(prov.add_source(
                    f'clip:{stem}:{logical}@{pid}', bundle=stem + '.unity3d',
                    bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=logical,
                    asset_path_id=pid, dump_json_rel_path=f'{stem}/{rec["rel_path"]}', extra=extra))
            else:
                clip_sources.append(prov.add_source(
                    f'clip:{stem}:{cname}@{pid}', bundle=stem + '.unity3d',
                    bundle_sha256=bundle_hashes[stem + '.unity3d']['sha256'], asset_name=cname,
                    asset_path_id=pid, dump_json_rel_path=f'{stem}/{rec["rel_path"]}'))
    clips_by_name = {}
    for pid, per in sorted(raw_by_pid.items()):
        logical = resolution_by_pid[pid]['logical_name']
        if logical in clips_by_name:
            _fail(f'duplicate logical clip name {logical!r} for distinct PathIDs; refusing to merge/drop clips')
        clips_by_name[logical] = per
    occurrences = sum(len(v) for v in clips_by_name.values())
    unique_clip_names = sorted(clips_by_name)
    target_paths = sorted({p for v in clips_by_name.values() for p in v[head_bundles[0]]['meta']['target_paths']})
    source_prefix = _common_path_prefix(target_paths)
    rest_equivalent = sorted(n for n, v in clips_by_name.items() if v[head_bundles[0]]['va']['rest_equivalent'])
    raw_by_pid.clear()
    bundles.clear()
    bundle_index.clear()

    # Representative clips: human choice; propose standard face00 set if present, else first clips with review notice.
    rep_choice_reason = 'representative preview/playback clip selection is a human choice'
    default_suffixes = ['eyeL_open', 'eyeL_close', 'eyeR_close', 'mouth_a', 'mouth_smile', 'mouth_close']
    proposed_rep = []
    used_reps = set()
    for suffix in default_suffixes:
        matches = [n for n in unique_clip_names if n.endswith('_' + suffix) and 'face00' in n and n not in used_reps]
        if len(matches) == 1:
            proposed_rep.append(matches[0]); used_reps.add(matches[0])
    if len(proposed_rep) != len(default_suffixes):
        proposed_rep = unique_clip_names[:6]
        rep_choice_reason += '; standard face00 default set incomplete, proposed first sorted clips instead'
    preview_default = proposed_rep[:5]
    prov.record('/animation/head_bundles', head_bundles, 'source', method='sorted source bundles containing AnimationClip assets',
                sources=[f'bundle:{s}.unity3d' for s in head_bundles])
    prov.record('/animation/source_path_prefix', source_prefix, 'derived',
                method='longest common directory prefix of resolved source animation target paths',
                sources=clip_sources[:1] if clip_sources else [])
    prov.record('/animation/canonical_combined_path_prefix', canonical_prefix, 'derived',
                method='root-to-Head bone path in combined/body rig parent map plus trailing slash', sources=rig_evidence)
    prov.record('/animation/expected_occurrences', occurrences, 'source',
                method='count of AnimationClip assets across head bundles', sources=clip_sources)
    if naming['needs_resolution']:
        prov.record('/animation/expected_unique_clips', len(unique_clip_names), 'derived',
                    method='unique logical clip identities after deterministic duplicate-name resolution '
                           '(animator controller/container, INFERRED unique working-costume value match, or PathID fallback); '
                           'distinct PathIDs never merged/dropped',
                    sources=clip_sources)
        prov.record('/animation/clip_name_resolution', naming['entries'], 'derived',
                    method='duplicate source clip names resolved before PathID fallback; value matches against a working '
                           'costume of the same character are marked inferred=true/name_source=working_costume_value_match',
                    sources=clip_sources)
    else:
        prov.record('/animation/expected_unique_clips', len(unique_clip_names), 'derived',
                    method='unique AnimationClip m_Name across head bundles', sources=clip_sources)
    prov.record('/animation/expected_target_paths', len(target_paths), 'derived',
                method='union of resolved target paths from Avatar TOS across decoded clips', sources=clip_sources)
    prov.record('/animation/rest_equivalent_clips_expected', rest_equivalent, 'derived',
                method='clips whose decoded target values equal source rest transforms (rest_equivalent=True)',
                sources=clip_sources)
    prov.record('/animation/representative_clips', proposed_rep, 'human_choice',
                method='proposed standard face00 clip names present in source', sources=clip_sources, requires_review=True,
                rule=rep_choice_reason)
    prov.record('/animation/guid_prefix', f'm11-{character_slug}-{costume_slug}:animation:', 'human_choice',
                method='proposed unique deterministic animation GUID seed prefix', requires_review=True,
                rule='proposes m11-<character_slug>-<costume_slug>:animation:; existing configs may use legacy seeds')

    # Unity naming/layout and per-costume policy proposals; project-wide settings come from defaults.json.
    # New configs include both character and costume in asset_prefix so multiple costumes
    # of the same character never collide on Unity asset names/paths; existing configs
    # retain their explicit legacy asset_prefix and GUID seeds unchanged.
    asset_prefix = _asset_prefix(character_name) + _asset_prefix(costume_name)
    guid_seed = f'm11-{character_slug}-{costume_slug}'
    animation_guid_prefix = f'{guid_seed}:animation:'
    namespace = defaults['names']['namespace']
    assets_root = f'Assets/{asset_prefix}'
    controller_class = f'{asset_prefix}PrototypeController'
    builder_class = f'{asset_prefix}SceneBuilder'
    scene_asset_path = f'{assets_root}/Scenes/{asset_prefix}Prototype.unity'
    scene_root_name = f'{asset_prefix}_PrototypeRoot'
    prefab_paths = ({'HQ': f'{assets_root}/Prefabs/{asset_prefix}_HQ.prefab'} if hq_only else {
        'HQ': f'{assets_root}/Prefabs/{asset_prefix}_HQ.prefab',
        'Base': f'{assets_root}/Prefabs/{asset_prefix}_Base.prefab',
    })
    model_resource_hq = f'Models/{asset_prefix}_Integrated_HQ'
    model_fbx_hq = f'{assets_root}/Resources/{model_resource_hq}.fbx'
    names = {
        'assets_root': assets_root,
        'namespace': namespace,
        'asset_prefix': asset_prefix,
        'controller_class': controller_class,
        'builder_class': builder_class,
        'scene_asset_path': scene_asset_path,
        'scene_root_name': scene_root_name,
        'prefab_paths': prefab_paths,
        'model_resource_hq': model_resource_hq,
        'model_fbx_hq': model_fbx_hq,
        'controller_guid_prefix': f'{guid_seed}:guid:',
        'animation_guid_prefix': animation_guid_prefix,
        'pose_guid_prefix': f'{guid_seed}:pose',
        'shader_template_set': template_set,
    }
    if not hq_only:
        names['model_resource_base'] = f'Models/{asset_prefix}_Integrated_Base'
        names['model_fbx_base'] = f'{assets_root}/Resources/Models/{asset_prefix}_Integrated_Base.fbx'
    # Asset prefix and explicit GUID seeds remain per-costume choices; derived names,
    # paths and classes follow asset_prefix, and aliases are derived from one source.
    for path in ('/names/asset_prefix', '/names/controller_guid_prefix', '/names/pose_guid_prefix'):
        prov.record(path, _get_pointer({'names': names}, path), 'human_choice',
                    method='proposed asset prefix / deterministic GUID seed policy; names/paths/classes derive from asset_prefix',
                    requires_review=True,
                    rule='asset_prefix from alphanumeric character+costume names; names/paths/classes derived from it; GUID seed m11-<character_slug>-<costume_slug>:...')
    derived_name_records = {
        '/names/assets_root': (assets_root, 'Assets/<asset_prefix>'),
        '/names/builder_class': (builder_class, '<asset_prefix>SceneBuilder'),
        '/names/controller_class': (controller_class, '<asset_prefix>PrototypeController'),
        '/names/scene_asset_path': (scene_asset_path, '<assets_root>/Scenes/<asset_prefix>Prototype.unity'),
        '/names/scene_root_name': (scene_root_name, '<asset_prefix>_PrototypeRoot'),
        '/names/prefab_paths': (prefab_paths, '<assets_root>/Prefabs/<asset_prefix>_<Label>.prefab'),
        '/names/model_resource_hq': (model_resource_hq, 'Models/<asset_prefix>_Integrated_HQ'),
        '/names/model_fbx_hq': (model_fbx_hq, '<assets_root>/Resources/<model_resource_hq>.fbx'),
        '/names/animation_guid_prefix': (animation_guid_prefix, 'alias of animation.guid_prefix'),
        '/names/shader_template_set': (template_set, 'alias of materials.shader_template_set'),
    }
    for label, value in prefab_paths.items():
        derived_name_records[f'/names/prefab_paths/{label}'] = (
            value, f'<assets_root>/Prefabs/<asset_prefix>_{label}.prefab')
    if not hq_only:
        derived_name_records['/names/model_resource_base'] = (
            names['model_resource_base'], 'Models/<asset_prefix>_Integrated_Base')
        derived_name_records['/names/model_fbx_base'] = (
            names['model_fbx_base'], '<assets_root>/Resources/<model_resource_base>.fbx')
    for path, (value, rule) in derived_name_records.items():
        prov.record(path, value, 'derived', method=f'derived from asset_prefix: {rule}', rule=rule)
    prov.record('/names/namespace', namespace, 'shared_defaults',
                method='neutral shared namespace default for new projects; existing configs retain explicit namespace')
    variant_prefixes = ({'hq': f'{asset_prefix}_HQ'} if hq_only else {
        'base': f'{asset_prefix}_Base', 'hq': f'{asset_prefix}_HQ'})
    prov.record('/geometry/variant_prefixes', variant_prefixes, 'derived',
                method='derived from asset_prefix + source variant label',
                rule='variant prefixes <asset_prefix>_<Label>; explicit legacy prefixes in existing configs are retained as overrides')
    prov.record('/materials/neutral_include_name', defaults['materials']['neutral_include_name'], 'human_choice',
                method='proposed shared neutral include name', requires_review=True)
    prov.record('/materials/material_import_mode', defaults['materials']['material_import_mode'], 'human_choice',
                method='proposed Unity FBX materialImportMode value', requires_review=True,
                rule='materialImportMode 2 (ImportViaMaterialDescription) used by generated Unity template flow')
    prov.record('/blender/primary_executable', defaults['blender']['primary_executable'], 'human_choice',
                method='proposed pinned Blender primary executable from repo environment', requires_review=True)
    prov.record('/blender/secondary_executable', defaults['blender']['secondary_executable'], 'human_choice',
                method='proposed pinned Blender secondary executable from repo environment', requires_review=True)
    prov.record('/blender/preview_poses', preview_default, 'human_choice',
                method='proposed preview poses from representative clip list', requires_review=True)
    prov.record('/blender/render_previews', defaults['blender']['render_previews'], 'human_choice',
                method='proposed preview rendering policy', requires_review=True)
    prov.record('/blender/preview_resolution', defaults['blender']['preview_resolution'], 'human_choice',
                method='proposed preview render resolution', requires_review=True)
    prov.record('/tools', copy.deepcopy(defaults['tools']), 'shared_defaults',
                method='inherited from shared defaults file; tools.blender_* aliases derived from blender.*')
    prov.record('/tools/blender_primary', defaults['blender']['primary_executable'], 'derived',
                method='alias of blender.primary_executable', rule='single source blender.primary_executable')
    prov.record('/tools/blender_secondary', defaults['blender']['secondary_executable'], 'derived',
                method='alias of blender.secondary_executable', rule='single source blender.secondary_executable')
    prov.record('/unity/target_version', defaults['unity']['target_version'], 'human_choice',
                method='proposed Unity target version policy', requires_review=True)
    prov.record('/unity/render_pipeline', defaults['unity']['render_pipeline'], 'human_choice',
                method='proposed render pipeline policy', requires_review=True)
    prov.record('/unity/input_handler', defaults['unity']['input_handler'], 'human_choice',
                method='proposed input handler policy', requires_review=True)
    unity_paths = {
        'assets_root': assets_root,
        'resources_root': assets_root + '/Resources',
        'scene_path': scene_asset_path,
        'prefab_folder': assets_root + '/Prefabs',
        'controller_script': assets_root + '/Scripts/' + controller_class + '.cs',
        'controller_class': controller_class,
        'controller_namespace': namespace,
        'scene_builder': assets_root + '/Editor/' + builder_class + '.cs',
        'template_project': defaults['tools']['unity_project_template'],
        'camera': copy.deepcopy(defaults['unity']['camera']),
        'ground_material': defaults['unity']['ground_material'],
    }
    for k, v in unity_paths.items():
        if k in ('camera', 'ground_material'):
            prov.record(f'/unity/{k}', v, 'shared_defaults', method='inherited from shared defaults file')
        elif k == 'controller_namespace':
            prov.record(f'/unity/{k}', v, 'derived', method='alias of names.namespace',
                        rule='single source names.namespace (neutral shared default for new projects)')
        elif k == 'template_project':
            prov.record(f'/unity/{k}', v, 'derived', method='alias of tools.unity_project_template',
                        rule='single source tools.unity_project_template')
        else:
            prov.record(f'/unity/{k}', v, 'derived',
                        method='derived from asset_prefix via resolved names paths/classes',
                        rule='<assets_root>/Resources|Prefabs|Scripts/<controller_class>.cs|Editor/<builder_class>.cs')

    # Forbidden tokens: derive from all other known characters (models/source folders and existing configs).
    if forbidden_tokens is not None:
        cleaned_tokens = []
        for token in forbidden_tokens:
            if not isinstance(token, str) or not token.strip():
                _fail('forbidden_tokens entries must be non-empty strings')
            cleaned_tokens.append(token.strip())
        forbidden_tokens = list(dict.fromkeys(cleaned_tokens))
        forbidden_origins = {token: ['cli_forbidden_token'] for token in forbidden_tokens}
        forbidden_placeholder_used = False
        forbidden_origin = 'cli_forbidden_token'
        forbidden_rule = ('explicit human-reviewed forbidden tokens supplied on the command line'
                          if forbidden_tokens else
                          'explicit human-reviewed empty forbidden-token list supplied on the command line')
    else:
        forbidden_tokens, forbidden_origins = derive_forbidden_tokens_for_target({
            'name': character_name, 'slug': character_slug, 'character_id': char_id})
        forbidden_placeholder_used = False
        if not forbidden_tokens:
            forbidden_tokens = ['__REQUIRES_HUMAN_REVIEW_FORBIDDEN_TOKENS__']
            forbidden_placeholder_used = True
            forbidden_origin = 'human_choice'
            forbidden_rule = 'no other known characters found; placeholder must be replaced by a person'
        else:
            forbidden_origin = 'derived_known_characters'
            forbidden_rule = 'derived union of identifiers from other known characters/costumes (models/source folders and existing configs, target excluded); review list and override if deployment needs more tokens'
    forbidden_key = prov.add_source(
        f'forbidden_tokens:{run_name}',
        extra={'target_character': character_name, 'target_character_id': char_id,
               'known_characters_sources': 'other characters from models/<Character>/<Costume> and tools/character_pipeline/configs/*.json',
               'tokens': forbidden_tokens, 'origins': forbidden_origins})
    prov.record('/validation/forbidden_tokens', forbidden_tokens, forbidden_origin,
                method='derived from other known characters identifiers (names, compact names, slugs, IDs and asset-path prefixes); single source for unity.forbidden_tokens alias',
                sources=[forbidden_key], requires_review=True, rule=forbidden_rule)
    prov.record('/unity/forbidden_tokens', forbidden_tokens, 'derived',
                method='alias of validation.forbidden_tokens',
                sources=[forbidden_key], requires_review=False,
                rule='single source validation.forbidden_tokens')

    # Canonical minimal draft: derived names/paths/classes/counts/aliases are omitted.
    source_draft = {
        'source_root': _rel(source_abs),
        'shared_shader_root': _shared_shader_root_value(shared_shader_dir),
        'expected_shared_shader_bundles': shared_count,
        'bundle_roles': bundle_roles,
        'variants': variants_cfg,
    }
    if hq_only:
        source_draft['variant_profile'] = 'hq-only'
    elif requested_enabled is not None:
        source_draft['enabled_variants'] = list(requested_enabled)
    if ignored_bundles:
        source_draft['ignored_bundles'] = dict(sorted(ignored_bundles.items()))
    materials_draft = {
        'shader_names_embedded_extra': shader_extra,
        'expected_texture_occurrences': len(texture_occurrences),
        'material_plan': material_plan,
        'renderer_plan': renderer_plan,
        'texture_plan': texture_plan,
        'shader_template_set': template_set,
    }
    if texture_overrides_cfg:
        materials_draft['texture_overrides'] = texture_overrides_cfg
    geometry_draft = {
        'expected_mesh_names': canon_mesh_order,
        'expected_source_mesh_occurrences': len(geometry_occurrences),
        'expected_total_vertices': total_vertices,
        'expected_raw_triangles': total_raw_tris,
        'expected_unique_triangles': total_unique_tris,
        'max_influences': max_infl,
        'expected_shape_keys': total_shape_keys,
        'armature_names': armature_names,
        'bundle_stems': configured_bundle_stems,
    }
    draft = {
        'run_name': run_name,
        'character': {'name': character_name, 'slug': character_slug, 'character_id': char_id},
        'costume': {'name': costume_name, 'slug': costume_slug, 'costume_id': costume_id},
        'names': {
            'asset_prefix': asset_prefix,
            'controller_guid_prefix': f'{guid_seed}:guid:',
            'pose_guid_prefix': f'{guid_seed}:pose',
        },
        'source': source_draft,
        'geometry': geometry_draft,
        'armature': {
            'root_bone': root_bone,
            'attachment_bone': attachment_bone,
            'expected_body_bones': len(body_bones),
            'expected_head_bones': len(head_bones),
            'expected_union_bones': len(body_bones | head_bones),
            'expected_shared_bones': shared_bones,
            'alignment_note': f'align head at shared {attachment_bone} using measured attachment world transform; preserve body bones and add head-only descendants',
        },
        'materials': materials_draft,
        'animation': {
            'head_bundles': head_bundles,
            'source_path_prefix': source_prefix,
            'canonical_combined_path_prefix': canonical_prefix,
            'expected_occurrences': occurrences,
            'expected_unique_clips': len(unique_clip_names),
            'expected_target_paths': len(target_paths),
            'representative_clips': proposed_rep,
            'rest_equivalent_clips_expected': rest_equivalent,
            'guid_prefix': animation_guid_prefix,
            **({'clip_name_resolution': [
                {k: e[k] for k in ('path_id', 'source_name', 'logical_name', 'name_source',
                                   'inferred', 'working_costume', 'working_clip') if k in e}
                for e in naming['entries']
            ]} if naming['needs_resolution'] else {}),
        },
        'blender': {'preview_poses': preview_default},
        'validation': {'forbidden_tokens': list(forbidden_tokens)},
    }
    draft = _strip_equal_to_defaults(draft, defaults)
    if draft is _OMIT:
        draft = {}
    effective = normalize_config(draft, defaults)
    defaults_rel = _rel(DEFAULTS_PATH)
    defaults_sha = _sha(DEFAULTS_PATH)
    defaults_source_extra = {
        'path': defaults_rel, 'sha256': defaults_sha,
        'description': 'shared project-wide defaults (tool paths, Unity settings, Blender settings, shared pipeline policies)'}
    defaults_file_extra = {}
    override_path = defaults_override_path()
    if override_path is not None:
        override_rel = _rel(override_path)
        override_sha = _sha(override_path)
        defaults_source_extra.update({'override_path': override_rel, 'override_sha256': override_sha})
        defaults_file_extra = {'override_path': override_rel, 'override_sha256': override_sha}
    defaults_key = prov.add_source('shared_defaults', extra=defaults_source_extra)
    # Leaf provenance for every effective value; values inherited from defaults are marked shared_defaults.
    leaf_prov = prov.leaf_provenance(effective)
    inherited_default_fields = []
    for pointer, dvalue in _flatten_paths(defaults):
        if _pointer_present(effective, pointer) and _get_pointer(effective, pointer) == dvalue:
            inherited_default_fields.append(pointer)
            leaf_prov[pointer] = {
                'origin': 'shared_defaults',
                'value': dvalue,
                'method': f'inherited from shared defaults file {defaults_rel}',
                'evidence': [defaults_key],
                'rule': 'project-wide default; omitted from costume draft because equal to default',
            }
    inherited_default_fields.sort()
    # Human choices: per-costume policy fields still present in the draft (defaults inherited fields are not choices here).
    human_choices = []
    for p in sorted(prov.records):
        rec = prov.records[p]
        if rec.get('origin') != 'human_choice' or not rec.get('requires_review'):
            continue
        if not _pointer_present(draft, p):
            continue
        try:
            val = _get_pointer(draft, p)
        except Exception:
            val = rec.get('value')
        human_choices.append({
            'path': p,
            'proposed_value': val,
            'reason': rec.get('rule') or rec.get('method') or 'policy choice requiring human review',
            'requires_review': True,
        })
    human_decisions = []
    thematic = [
        ('Unity naming and deterministic GUID seeds', ['/names'],
         'Asset prefix and explicit deterministic GUID seed policies remain per-costume choices; names/paths/classes derive from asset_prefix, and existing configs retain legacy seeds, namespace and variant prefixes. Namespace is a neutral shared default for new projects. Review naming and seed policy; do not reuse another character seed.'),
        ('Blender preview plan', ['/blender/preview_poses'],
         'Preview pose list is per-costume and proposed from default face00 clips; executables/render toggle/resolution are shared defaults.'),
        ('Material/renderer policy fields', ['/materials/renderer_plan/*/suffix'],
         'Renderer object suffix conventions remain per-costume naming choices; variant prefixes derive from asset_prefix with explicit legacy overrides; neutral include/material import mode are shared defaults.'),
        ('Attachment bone interpretation', ['/armature/attachment_bone'],
         'Neck is proposed mechanically as shared parent of Head; confirm intended body/head alignment attachment.'),
        ('Representative clips / animation GUID prefix', ['/animation/representative_clips', '/animation/guid_prefix'],
         'Playback/preview representative clip list is a human choice; proposed standard face00 set where present. Animation GUID seed is proposed m11-<character_slug>-<costume_slug>:animation: (single source; names.animation_guid_prefix is a derived alias).'),
    ]
    for title, prefixes, reason in thematic:
        fields = sorted({h['path'] for h in human_choices if any(
            h['path'] == p or h['path'].startswith(p.rstrip('/') + '/') or
            (p.endswith('/*/suffix') and h['path'].startswith('/materials/renderer_plan/') and h['path'].endswith('/suffix'))
            for p in prefixes)})
        if fields:
            human_decisions.append({'decision': title, 'fields': fields, 'reason': reason, 'requires_review': True})
    report_source_bundles = {k: v for k, v in bundle_hashes.items() if k in imported_bundle_names}
    report_ignored = {
        name: {
            'role': role,
            'imported': False,
            'sha256': (bundle_hashes.get(name) or {}).get('sha256'),
            'size_bytes': (bundle_hashes.get(name) or {}).get('size_bytes'),
            'relative_path': (bundle_hashes.get(name) or {}).get('relative_path'),
        }
        for name, role in sorted(ignored_bundles.items())
    }
    report = {
        'schema_version': 1,
        'milestone': 'M13 init-config (configuration cleanup)',
        'status': 'PASSED',
        'source': {
            'source_root': _rel(source_abs),
            'source_bundles': report_source_bundles,
            'ignored_bundles': report_ignored,
            'ignored_files': list(ignored_files),
            'ignored_files_note': 'Source scanning reads only .unity3d bundles; these non-bundle files are listed and never passed to extraction.',
            'shared_shader_root': _shared_shader_root_value(shared_shader_dir),
            'shared_shader_bundle_count': shared_count,
            'dump_work_dir_note': work_dir_note or 'transient temporary work directory',
            'dump_evidence_note': 'All source-derived values come from fresh AssetStudio jsonDump output of extracted imported source bundles; optional recognized particle/stage bundles are listed as ignored and not imported. dump_json_rel_path entries are relative to each bundle dump directory.',
        },
        'defaults_file': {'path': defaults_rel, 'sha256': defaults_sha,
                          **defaults_file_extra,
                          'inherited_leaf_fields': inherited_default_fields,
                          'note': 'Project-wide tool paths, Unity settings, Blender settings and shared pipeline policies live in this shared defaults file. M13: draft overrides only fields that differ; duplicated values have one source and derived fields/aliases are omitted from the draft.'},
        'generated_config': draft,
        'effective_config': effective,
        'human_choices': human_choices,
        'human_decisions': human_decisions,
        'forbidden_tokens_review': {
            'tokens': forbidden_tokens,
            'origins': forbidden_origins,
            'path_fields': ['/validation/forbidden_tokens'],
            'derived_alias_fields': ['/unity/forbidden_tokens'],
            'derived_from': 'other known characters/costumes under models/ and existing configs (target character excluded)',
            'review_required': True,
            'placeholder_used': forbidden_placeholder_used,
            'note': 'Derived automatically for review; override/extend if deployment needs additional forbidden tokens.',
        },
        'draft_ready': not bool(find_unresolved_human_review(effective)),
        'ambiguities': [],
        'provenance': leaf_prov,
        'provenance_sources': prov.sources,
    }
    if ignored_bundles:
        report['ignored_bundles'] = dict(sorted(ignored_bundles.items()))
        if any(role == 'ignored_texture_bundle' for role in ignored_bundles.values()):
            report['ignored_bundles_note'] = ('Recognized particle/stage bundles and validated optional '
                                              'unreferenced texture-only bundles beside the complete costume set; '
                                              'not imported into geometry/material/texture/animation plans.')
        elif any(role == 'ignored_body_variant_bundle' for role in ignored_bundles.values()):
            report['ignored_bundles_note'] = ('Recognized particle/stage bundles and validated optional non-skinned '
                                              'body variant bundles beside the complete costume set; not imported into '
                                              'geometry/material/texture/animation plans.')
        else:
            report['ignored_bundles_note'] = 'Recognized particle/stage bundles beside the complete costume set; not imported into geometry/material/texture/animation plans.'
    if ignored_evidence:
        report['ignored_bundles_evidence'] = dict(sorted(ignored_evidence.items()))
    if naming['needs_resolution']:
        report['animation_clip_naming'] = {
            'counts': naming['counts'],
            'entries': naming['entries'],
        }
    if ignored_files:
        report['ignored_files'] = list(ignored_files)
    if hq_only:
        report['variant_profile'] = 'hq-only'
        report['variant_profile_label'] = 'HQ_ONLY'
        report['coverage'] = 'HQ_ONLY: HQ geometry/armature/materials/textures and facial clips only; Base geometry/material/texture variants absent by source packaging and not covered.'
        report['source']['base_head_role'] = 'clips-only (animation clips; no geometry/material/texture usage)'
        report['texture_plan_unused'] = {
            'note': 'HQ_ONLY includes only textures referenced by HQ materials (including declared INFERRED override targets); unused and base-head-only textures are excluded.',
            'base_head_textures_not_used': base_head_textures_unused,
            'unused_hq_or_allowed_bundle_textures': unused_texture_occurrences,
            'unused_unique_texture_names': sorted({t['name'] for t in unused_texture_occurrences}),
            'base_only_unique_texture_names': [],
        }
        report['override_declarations'] = texture_overrides_cfg
        unresolved = find_unresolved_human_review(effective)
        report['unresolved_human_review_fields'] = unresolved
        report['override_suggestions_review'] = {
            'requires_human_review': bool(unresolved),
            'placeholder_prefix': '__REQUIRES_HUMAN_REVIEW_',
            'note': ('init-config only suggests inferred overrides (approved variant-aware ColorBlend body _ble _MainTex policy and/or HQ_ONLY cheek convention); replace/remove the placeholder marker in materials.texture_overrides (for example with a human-approved reason) before run/plan readiness. Existing approved configs without placeholders remain runnable.'
                     if policy_override_count else
                     'init-config only suggests the HQ_ONLY cheek override; replace/remove the placeholder marker in materials.texture_overrides (for example with a human-approved reason) before run/plan readiness. Existing approved configs without placeholders remain runnable.'),
            'suggested_overrides': texture_overrides_cfg,
        }
    elif requested_enabled is not None:
        report['active_variants'] = list(active_variants)
        if base_disabled:
            report['variant_profile_label'] = 'BASE_DISABLED'
            report['base_variant_status'] = 'BASE_DISABLED'
            report['coverage'] = ('BASE_DISABLED: standard source package has Base bundles present but disabled; '
                                  'only HQ geometry/armature/materials/textures are validated and derived; '
                                  'Base head clips remain read for animation verification; Base mesh/rig differences are ignored.')
        else:
            report['variant_profile_label'] = 'STANDARD'
            report['base_variant_status'] = 'ENABLED'
            report['coverage'] = 'STANDARD: Base and HQ variants both enabled and validated.'
    if texture_overrides_cfg and not hq_only:
        report['override_declarations'] = texture_overrides_cfg
        unresolved = find_unresolved_human_review(effective)
        report['unresolved_human_review_fields'] = unresolved
        report['override_suggestions_review'] = {
            'requires_human_review': bool(unresolved),
            'placeholder_prefix': '__REQUIRES_HUMAN_REVIEW_',
            'note': 'init-config only suggests inferred overrides (approved variant-aware ColorBlend body _ble _MainTex policy); replace/remove the placeholder marker in materials.texture_overrides before run/plan readiness.',
            'suggested_overrides': texture_overrides_cfg,
        }
    return draft, report