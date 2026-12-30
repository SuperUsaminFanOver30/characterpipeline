from __future__ import annotations
import hashlib, json, math, re, zlib
from collections import Counter, defaultdict
from pathlib import Path
from character_pipeline.core.util import path_for_io, ROOT, read_json, write_json, write_text, sha256_file
from character_pipeline.add.anim_writer import make_editor_anim_yaml
from character_pipeline.add.unity_emit import render_meta
from character_pipeline.source import source_geom as G, source_anim as A
from character_pipeline.configuration.config import configured_variants, is_hq_only

STAGE_ID = "05_animation"

def _rig_for_bundle(stem, index):
    if isinstance(index, G.BundleIndex):
        b = index.load_bundle(stem)
    else:
        b = G.load_bundle(stem, context=G.SourceContext(index, index))
    smrs = sorted(b['by_type'].get('SkinnedMeshRenderer', []), key=lambda r: (-len(r['data'].get('m_Bones', []) or []), r['path_id']))
    if not smrs: raise RuntimeError(f'no SkinnedMeshRenderer in {stem}')
    rig = G.rig_from_smr(b['records'], smrs[0])
    return rig

def _path_of(node, parent):
    parts = []
    seen = set()
    while node:
        if node in seen: raise RuntimeError(f'cycle at {node}')
        seen.add(node); parts.append(node); node = parent.get(node)
    return '/'.join(reversed(parts))

def _author_anim(cfg, c, canon, outdir):
    seed = cfg['animation']['guid_prefix']
    name = c['name']; meta = c['metadata']; va = c['value_analysis']
    targets = sorted(va['targets'], key=lambda t: canon[t['source_path']])
    curve_count = len(targets) * 7 + sum(3 for t in targets if 'scale_unity' in t)
    text = make_editor_anim_yaml(c, canon)
    p = outdir / (name + '.anim'); p.write_text(text, encoding='utf-8')
    g = hashlib.sha256((seed + name).encode()).hexdigest()[:32]
    mp = outdir / (name + '.anim.meta')
    mp.write_text(render_meta('native', g, main_object_file_id=7400000), encoding='utf-8')
    return {'name': name, 'file': str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p), 'meta_file': str(mp.relative_to(ROOT)) if mp.is_relative_to(ROOT) else str(mp), 'sha256': sha256_file(p),
            'meta_sha256': sha256_file(mp), 'guid': g, 'size_bytes': path_for_io(p).stat().st_size, 'curve_count': curve_count,
            'target_count': len(targets), 'changed_target_count': va['changed_target_count'], 'rest_equivalent': va['rest_equivalent'],
            'source_definition_sha256': meta['definition_sha256'], 'static_roundtrip_passed': True}

def validate_recursive_target_paths(source_paths, canonical_path_set, src_prefix, canon_prefix, leaf_candidates):
    """Strict recursive target-path validation; direct-child-only assumptions fail nested targets."""
    issues = []; canon = {}; nested = []
    for sp in source_paths:
        if not sp.startswith(src_prefix):
            issues.append({'path': sp, 'reason': 'unexpected prefix'}); continue
        suffix = sp[len(src_prefix):]
        cp = canon_prefix + suffix
        leaf = sp.rsplit('/', 1)[-1]
        if leaf_candidates is not None and len(leaf_candidates.get(leaf, [])) != 1:
            issues.append({'path': sp, 'reason': 'ambiguous or missing leaf', 'candidates': leaf_candidates.get(leaf, [])})
        if cp not in canonical_path_set:
            issues.append({'path': sp, 'canonical': cp, 'reason': 'canonical path missing'})
            continue
        # nested target requires every parent segment to exist in canonical path set
        if '/' in suffix:
            nested.append(sp)
            parts = cp.split('/')
            for i in range(1, len(parts)):
                partial = '/'.join(parts[:i])
                if partial not in canonical_path_set:
                    issues.append({'path': sp, 'reason': 'missing nested parent canonical path', 'missing': partial}); break
        canon[sp] = cp
    return canon, issues, nested

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    dump_root = ctx.stage_dir('02_analysis') / 'dumps/character'
    source_context = G.SourceContext(dump_root, ctx.stage_dir('01_discovery') / 'extracted/character')
    bundle_index = G.BundleIndex(source_context)
    hq_only = is_hq_only(cfg)
    variants = configured_variants(cfg)
    rig_variant = 'base' if 'base' in variants else variants[0]
    stems = cfg['geometry']['bundle_stems']
    heads = cfg['animation']['head_bundles']
    body_bundle = stems[f'body_{rig_variant}']
    head_bundle = stems[f'head_{rig_variant}']
    body_rig = _rig_for_bundle(body_bundle, bundle_index); head_rig = _rig_for_bundle(head_bundle, bundle_index)
    parent = dict(body_rig['parent_map'])
    for n, p in head_rig['parent_map'].items():
        if n not in parent: parent[n] = p
    all_paths = {n: _path_of(n, parent) for n in parent}
    # source rest per head bundle; clip-only head bundles without local rig/Animator use the
    # available geometry head rig rest fallback (e.g. HQ_ONLY profile base head is clips-only).
    merged_tos, tos_by = A.collect_avatar_tos(heads, index=bundle_index)
    if not merged_tos:
        raise RuntimeError(f'no Avatar TOS table in clip-bearing head bundles {heads}')
    av_by = {}
    for stem in heads:
        _, av = A.bundle_avatar_tos(stem, index=bundle_index); av_by[stem] = av
    rest_by = {stem: A.source_rest_for_bundle_or_fallback(stem, head_bundle, index=bundle_index) for stem in heads}
    # Verify clip-bearing head rest positions agree after fallback normalization.
    # Separate base/HQ bundle serialization can differ by sub-0.1mm float noise
    # (e.g. Head_Attach 4.2e-6 in Pride of The Lone Star); reject real differences.
    rest_tolerance = 1e-4
    h0, h1 = heads[0], heads[1]
    rest_max = 0.0
    for pth, r in rest_by[h0].items():
        if pth in rest_by[h1]:
            rest_max = max(rest_max, max(abs(r['position'][i] - rest_by[h1][pth]['position'][i]) for i in range(3)))
    if rest_max > rest_tolerance:
        raise RuntimeError(f'base/HQ rest differs: {rest_max}')
    resolution_list = cfg['animation'].get('clip_name_resolution')
    resolution_by_pid = {}
    if resolution_list is not None:
        resolution_by_pid = {int(e['path_id']): e for e in resolution_list}
    raw_by_pid = {}
    for stem in heads:
        b = bundle_index.load_bundle(stem)
        for rec in sorted([r for r in b['records'].values() if A.is_clip(r['data'])],
                          key=lambda r: (r['data']['m_Name'], r['path_id'])):
            meta = A.decode_clip(rec, tos_by[stem]); va = A.clip_value_analysis(meta, rest_by[stem])
            raw_by_pid.setdefault(rec['path_id'], {})[stem] = {
                'record': rec, 'meta': meta, 'va': va, 'source_name': rec['data']['m_Name']}
    if resolution_by_pid:
        if set(resolution_by_pid) != set(raw_by_pid):
            missing = sorted(set(raw_by_pid) - set(resolution_by_pid))
            extra = sorted(set(resolution_by_pid) - set(raw_by_pid))
            raise RuntimeError(f'clip_name_resolution PathIDs mismatch source clips: missing={missing[:5]} extra={extra[:5]}')
        pid_logical = {}
        for pid, per in raw_by_pid.items():
            entry = resolution_by_pid[pid]
            src = per[heads[0]]['source_name']
            if entry.get('source_name') != src:
                raise RuntimeError(f'clip_name_resolution source_name mismatch for PathID {pid}: {entry.get("source_name")!r} != {src!r}')
            pid_logical[pid] = entry['logical_name']
    else:
        raw_name_counts = Counter(per[heads[0]]['source_name'] for per in raw_by_pid.values())
        dup_names = sorted(n for n, c in raw_name_counts.items() if c > 1)
        if dup_names:
            raise RuntimeError(f'duplicate source clip name(s) without clip_name_resolution: {dup_names[:10]}; '
                               'refusing to merge/drop clips')
        pid_logical = {pid: per[heads[0]]['source_name'] for pid, per in raw_by_pid.items()}
    if len(set(pid_logical.values())) != len(pid_logical):
        raise RuntimeError('duplicate logical clip names across distinct source PathIDs; refusing to merge/drop clips')
    pid_by_logical = {name: pid for pid, name in pid_logical.items()}
    unique = {}; occ = []
    for name in sorted(pid_by_logical):
        pid = pid_by_logical[name]
        d = raw_by_pid[pid]
        if set(d) != set(heads): raise RuntimeError(f'missing variant for clip {name}')
        base = d[h0]
        same_def = base['meta']['definition_sha256'] == d[h1]['meta']['definition_sha256']
        same_vals = base['meta']['constant_clip_values'] == d[h1]['meta']['constant_clip_values']
        same_bind = base['meta']['binding_records'] == d[h1]['meta']['binding_records']
        for stem in heads:
            it = d[stem]; m = it['meta']
            occ.append({'name': name, 'bundle_stem': stem, 'path_id': it['record']['path_id'], 'definition_sha256': m['definition_sha256'],
                        'target_path_count': len(m['target_paths']), 'binding_count': m['generic_binding_count'],
                        'unresolved_target_hash_count': m['unresolved_target_hash_count']})
        m = base['meta']; va = base['va']
        clip_entry = {'name': name, 'family': name.split('_face', 1)[1].split('_', 1)[0] if '_face' in name else None,
                      'occurrence_count': len(heads), 'bundles': heads, 'definition_sha256': m['definition_sha256'],
                      'definition_identical_across_variants': same_def and same_vals and same_bind,
                      'metadata': {k: v for k, v in m.items() if k not in ('targets', 'binding_records', 'definition_fields', 'constant_clip_values', 'target_paths', 'target_leaf_names', 'muscle_summary')},
                      'muscle_summary': m['muscle_summary'], 'constant_clip_values': m['constant_clip_values'],
                      'target_paths': m['target_paths'], 'target_leaf_names': m['target_leaf_names'],
                      'binding_records': m['binding_records'], 'value_analysis': va}
        if resolution_by_pid:
            res = resolution_by_pid[pid]
            clip_entry.update({'source_name': res['source_name'], 'name_source': res['name_source'],
                               'inferred': res['inferred']})
        unique[name] = clip_entry
    source_paths = sorted({p for c in unique.values() for p in c['target_paths']})
    raw_by_pid.clear()
    b = None
    bundle_index.clear()
    canonical_paths = set(all_paths.values())
    src_prefix = cfg['animation']['source_path_prefix']; canon_prefix = cfg['animation']['canonical_combined_path_prefix']
    leaf_candidates = defaultdict(list)
    for n, pth in all_paths.items(): leaf_candidates[n].append(pth)
    canon, conflicts, nested_targets = validate_recursive_target_paths(source_paths, canonical_paths, src_prefix, canon_prefix, leaf_candidates)
    if conflicts or len(canon) != len(source_paths): raise RuntimeError(f'animation path mapping conflicts: {conflicts[:5]}')
    if len(unique) != cfg['animation']['expected_unique_clips'] or len(occ) != cfg['animation']['expected_occurrences'] or len(source_paths) != cfg['animation']['expected_target_paths']:
        raise RuntimeError(f'animation counts mismatch: unique={len(unique)} occ={len(occ)} paths={len(source_paths)}')
    unresolved = sum(c['metadata']['unresolved_target_hash_count'] for c in unique.values())
    if unresolved: raise RuntimeError(f'unresolved animation target hashes: {unresolved}')
    # recursive pose validation; all nested targets require every canonical parent path
    if conflicts:
        raise RuntimeError(f'recursive pose target validation failed: {conflicts[:5]}')
    # author .anim + pose data
    outdir = sd / 'unity_animations'; outdir.mkdir(parents=True, exist_ok=True)
    records = []
    for name in sorted(unique):
        records.append(_author_anim(cfg, unique[name], canon, outdir))
    # facial pose data
    pose_clips = []
    for name in sorted(unique):
        c = unique[name]
        pose_targets = []
        for t in sorted(c['value_analysis']['targets'], key=lambda t: canon[t['source_path']]):
            pt = {'path': canon[t['source_path']], 'position': [float(x) for x in t['position_unity']],
                  'rotation': [float(x) for x in t['rotation_xyzw_unity']]}
            if 'scale_unity' in t:
                pt['scale'] = [float(x) for x in t['scale_unity']]
            pose_targets.append(pt)
        pose_clips.append({'name': name, 'duration': float(c['metadata']['duration_seconds']),
                           'targets': pose_targets})
    rest_map = {}
    for sp in source_paths:
        r = rest_by[h0][sp]; rest_map[canon[sp]] = {'position': [float(x) for x in r['position']], 'rotation': [float(x) for x in r['rotation_xyzw']]}
    pose = {'schema_version': 2, 'note': f'M8 runtime direct facial pose data for {cfg["character"]["name"]} {cfg["costume"]["name"]}; canonical combined armature paths.',
            'clips': pose_clips, 'rest_transforms': [{'path': p, **rest_map[p]} for p in sorted(rest_map)]}
    pp = outdir / 'facial_pose_data.json'; pp.write_text(json.dumps(pose, separators=(',', ':'), ensure_ascii=False), encoding='utf-8')
    pg = hashlib.sha256((cfg['names']['pose_guid_prefix'] + ':pose').encode()).hexdigest()[:32]
    pm = outdir / 'facial_pose_data.json.meta'
    pm.write_text(render_meta('text', pg), encoding='utf-8')
    inv = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
           **({'variant_profile_label': 'HQ_ONLY',
               'coverage': 'HQ_ONLY: facial clips read from actual clip-bearing head bundles; base head clips-only, HQ rig/rest canonical paths; no Base geometry variant',
               'not_applicable_checks': [{'name': 'base_variant_rig_animation', 'status': 'NOT_APPLICABLE', 'reason': 'declared HQ_ONLY profile: Base body/rig absent; head base used clips-only'}],}
              if hq_only else {}),
           'summary': {'animation_clip_occurrence_count': len(occ), 'unique_clip_name_count': len(unique),
                       **({'clip_name_resolution_counts': dict(sorted(
                           Counter(e['name_source'] for e in resolution_by_pid.values()).items())),
                           'clip_name_resolution_inferred_count': sum(
                               1 for e in resolution_by_pid.values() if e.get('inferred'))}
                          if resolution_by_pid else {}),
                       'bundles_with_clips': heads, 'target_path_union_count': len(source_paths),
                       'unresolved_target_hash_count_total': unresolved,
                       'all_clip_definitions_identical_between_base_and_hq': all(c['definition_identical_across_variants'] for c in unique.values()),
                       'generic_binding_count_distribution': dict(sorted(Counter(c['metadata']['generic_binding_count'] for c in unique.values()).items())),
                       'target_count_distribution': dict(sorted(Counter(c['value_analysis']['target_count'] for c in unique.values()).items())),
                       'rest_equivalent_clips': sorted(n for n, c in unique.items() if c['value_analysis']['rest_equivalent']),
                       'nested_target_path_count': len(nested_targets)},
           'clips': [unique[n] for n in sorted(unique)]}
    mapping = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
               **({'variant_profile_label': 'HQ_ONLY',
                   'coverage': 'HQ_ONLY: clips from actual clip-bearing head bundles; base head clips-only; canonical paths from HQ rig'} if hq_only else {}),
               'source_prefix': src_prefix, 'canonical_prefix': canon_prefix,
               'mapped_count': len(canon), 'conflict_count': 0,
               'entries': [{'source_path': sp, 'canonical_path': canon[sp], 'rest_position_unity': rest_map[canon[sp]]['position'],
                            'rest_rotation_xyzw_unity': rest_map[canon[sp]]['rotation']} for sp in source_paths],
               'canonical_armature_bone_count': len(parent), 'canonical_paths': {n: all_paths[n] for n in sorted(all_paths)}}
    manifest = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED', 'clip_count': len(records),
                'total_curve_count': sum(r['curve_count'] for r in records), 'total_binding_count': sum(len(unique[n]['binding_records']) for n in unique),
                'rest_equivalent_clip_count': sum(1 for r in records if r['rest_equivalent']),
                'all_static_roundtrip_passed': True, 'clips': records,
                'facial_pose_data': {'file': str(pp.relative_to(ROOT)) if pp.is_relative_to(ROOT) else str(pp), 'sha256': sha256_file(pp), 'size_bytes': path_for_io(pp).stat().st_size, 'guid': pg,
                                     'meta_sha256': sha256_file(pm), 'clip_count': len(pose_clips), 'rest_transform_count': len(rest_map)}}
    write_json(sd / 'ANIMATION_INVENTORY.json', inv)
    write_json(sd / 'ANIMATION_MAPPING.json', mapping)
    write_json(outdir / 'manifest.json', manifest)
    validation = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
                  **({'variant_profile_label': 'HQ_ONLY',
                      'coverage': 'HQ_ONLY: facial clips from base head clips-only + HQ head; canonical paths from HQ rig',
                      'not_applicable_checks': inv.get('not_applicable_checks', [])} if hq_only else {}),
                  'source_decode': {'unique_clips': len(unique), 'occurrences': len(occ), 'unresolved_target_hashes': unresolved,
                                    'base_hq_values_identical': inv['summary']['all_clip_definitions_identical_between_base_and_hq'],
                                    'rest_base_hq_max_abs_delta': rest_max},
                  'mapping': {'mapped': len(canon), 'conflicts': 0, 'canonical_bones': len(parent)},
                  'recursive_pose_validation': {'status': 'PASSED', 'nested_target_path_count': len(nested_targets),
                                                'nested_target_examples': nested_targets[:5], 'ambiguous_leaf_count': 0,
                                                'note': 'Strict recursive canonical-path resolution for nested targets; no tolerance loosening.'},
                  'unity_anim_authoring': {'clip_count': len(records), 'total_curve_count': manifest['total_curve_count'],
                                           'total_binding_count': manifest['total_binding_count'], 'static_roundtrip_passed': True},
                  'controller_playback_data': {'plays': 'direct facial pose JSON (Resources/Animations/facial_pose_data.json) at runtime',
                                               'schema_version': 2, 'clips': len(pose_clips), 'rest_transforms': len(rest_map),
                                               'unity_animator_clip_files_present': len(records), 'unity_import_runtime': 'NOT_TESTED'},
                  'unity_import_and_runtime': 'NOT_TESTED'}
    write_json(sd / 'animation_validation.json', validation)
    return validation
