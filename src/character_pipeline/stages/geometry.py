from __future__ import annotations
import json, os, shutil
from pathlib import Path
from ..util import resolve_config_path, ROOT, read_json, write_json, sha256_file, run_command, resource_path
from ..config import configured_variants, is_hq_only

STAGE_ID = "03_geometry"

def _find_single_fbx(base: Path):
    found = sorted(base.rglob('*.fbx'))
    if len(found) != 1:
        raise RuntimeError(f'expected exactly one FBX under {base}, found {len(found)}')
    return found[0]

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    asset = resolve_config_path(cfg['tools']['assetstudio_executable'], config_path=cfg.get('_path'), legacy_root=ROOT); blender = resolve_config_path(cfg['blender']['primary_executable'], config_path=cfg.get('_path'), legacy_root=ROOT)
    env_as = {'DOTNET_ROOT': str(resolve_config_path(cfg['tools']['dotnet_root'], config_path=cfg.get('_path'), legacy_root=ROOT)), 'LD_PRELOAD': str(resolve_config_path(cfg['tools']['fbx_zlib_preload'], config_path=cfg.get('_path'), legacy_root=ROOT))}
    buckets = {}
    splits = {}
    stems = cfg['geometry']['bundle_stems']
    variants = configured_variants(cfg)
    hq_only = is_hq_only(cfg)
    for variant in variants:
        for part in ('head', 'body'):
            stem = stems[f'{part}_{variant}']; bundle = ctx.stage_dir('01_discovery') / 'extracted/character' / f'{stem}.unity3d'
            outdir = sd / 'fbx_exports' / f'{part}_{variant}'
            if outdir.exists(): shutil.rmtree(outdir)
            outdir.mkdir(parents=True)
            cmd = [asset, bundle, '-o', outdir, '-m', 'splitObjects', '--fbx-animation', 'skip', '--fbx-dump-materials', '-f', 'assetName_pathID', '--log-level', 'info']
            r = run_command(cmd, env=env_as, log_path=logs / f'split_{part}_{variant}.log')
            if r['exit_code'] != 0: raise RuntimeError(f'AssetStudio splitObjects failed for {part}_{variant}: exit {r["exit_code"]}')
            fbx = _find_single_fbx(outdir)
            splits[f'{part}_{variant}'] = {'bundle_stem': stem, 'fbx_path': fbx.relative_to(ROOT).as_posix() if fbx.is_relative_to(ROOT) else str(fbx),
                                            'fbx_sha256': sha256_file(fbx), 'fbx_size': fbx.stat().st_size,
                                            'output_dir': outdir.relative_to(ROOT).as_posix() if outdir.is_relative_to(ROOT) else str(outdir)}
    imports = {}; combines = {}; roundtrips = {}
    for variant in variants:
        prefix = cfg['geometry']['variant_prefixes'][variant]
        names = cfg['geometry']['armature_names'][variant]
        head_fbx = ROOT / splits[f'head_{variant}']['fbx_path']; body_fbx = ROOT / splits[f'body_{variant}']['fbx_path']
        imp_blend = sd / 'combined_blend' / f'import_{variant}.blend'; imp_json = sd / 'reports' / f'import_{variant}.json'
        out_blend = sd / 'combined_blend' / f'{prefix}.blend'
        out_fbx = sd / 'fbx' / f'{prefix}_Integrated_{variant.upper()}.fbx'
        combine_json = sd / 'reports' / f'combine_{variant}.json'
        cmd = [blender, '--background', '--factory-startup',
               '--python', str(resource_path('templates/blender/blender_import_combine.py')), '--',
               '--fbx1', head_fbx, '--fbx2', body_fbx,
               '--import-blend', imp_blend, '--import-json', imp_json, '--label', f'{cfg["run_name"]}_{variant}',
               '--prefix', prefix, '--body-name', names['body'], '--head-name', names['head'],
               '--attachment-bone', cfg['armature']['attachment_bone'],
               '--out-blend', out_blend, '--out-fbx', out_fbx, '--report', combine_json]
        r = run_command(cmd, log_path=logs / f'import_combine_{variant}.log')
        if r['exit_code'] != 0: raise RuntimeError(f'Blender combined import/combine failed for {variant}: exit {r["exit_code"]}')
        imports[variant] = read_json(imp_json)
        combines[variant] = read_json(combine_json)
        if combines[variant].get('status') != 'PASSED': raise RuntimeError(f'combine validation FAILED for {variant}')
        rt_json = sd / 'reports' / f'roundtrip_{variant}.json'
        cmd = [blender, '--background', '--factory-startup', '--python', str(resource_path('templates/blender/validate_integrated_fbx.py')), '--',
               '--fbx', out_fbx, '--report', rt_json, '--expected-bones', str(cfg['armature']['expected_union_bones']),
               '--required-bone', cfg['armature']['root_bone'],
               '--expected-max-influences', str(cfg['geometry']['max_influences'])]
        r = run_command(cmd, log_path=logs / f'roundtrip_{variant}.log')
        if r['exit_code'] != 0: raise RuntimeError(f'Blender roundtrip validation failed for {variant}: exit {r["exit_code"]}')
        roundtrips[variant] = read_json(rt_json)
        if roundtrips[variant].get('status') != 'PASSED': raise RuntimeError(f'roundtrip FAILED for {variant}')
    # validate aggregate metrics
    meshes = []
    for variant in variants:
        for m in roundtrips[variant]['meshes']:
            meshes.append({'variant': variant, **m})
    total_vertices = sum(m['vertices'] for m in meshes)
    total_triangles = sum(m['triangles'] for m in meshes)
    all_unweighted = sum(m['unweighted_vertices'] for m in meshes)
    all_nonnorm = sum(m['non_normalized_vertices'] for m in meshes)
    max_infl = max(m['max_influences'] for m in meshes)
    shape_keys = sum(m['shape_keys'] for m in meshes)
    roundtrip_check_name = 'roundtrip_passed_all_configured_variants' if hq_only else 'roundtrip_passed_both'
    checks = {
        'variant_prefixes_match_expected': all(combines[v]['output_blend']['path'].endswith(cfg['geometry']['variant_prefixes'][v] + '.blend') for v in variants),
        'union_bones_expected': all(combines[v]['bone_union']['canonical_bone_count'] == cfg['armature']['expected_union_bones'] for v in variants),
        'body_bones_expected': all(combines[v]['bone_union']['body_bone_count'] == cfg['armature']['expected_body_bones'] for v in variants),
        'head_bones_expected': all(combines[v]['bone_union']['head_bone_count'] == cfg['armature']['expected_head_bones'] for v in variants),
        'total_vertices_expected': total_vertices == cfg['geometry']['expected_total_vertices'],
        'unique_triangles_expected': (cfg['geometry']['expected_unique_triangles'] is None) or (total_triangles == cfg['geometry']['expected_unique_triangles']),
        'no_unweighted_vertices': all_unweighted == 0,
        'no_non_normalized_weights': all_nonnorm == 0,
        'max_influences_within_expected': max_infl <= cfg['geometry']['max_influences'],
        'shape_keys_expected': shape_keys == cfg['geometry']['expected_shape_keys'],
        roundtrip_check_name: all(roundtrips[v]['status'] == 'PASSED' for v in variants),
    }
    failed = [k for k, v in checks.items() if not v]
    if failed: raise RuntimeError(f'geometry/armature/skinning validation failed: {failed}')
    geometry_report = {
        'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED', 'checks': checks,
        'mesh_names': cfg['geometry']['expected_mesh_names'],
        'variants': {v: {'integrated_prefix': cfg['geometry']['variant_prefixes'][v],
                         'fbx_path': combines[v]['fbx_export']['path'], 'fbx_sha256': combines[v]['fbx_export']['sha256'],
                         'blend_path': combines[v]['output_blend']['path'], 'blend_sha256': combines[v]['output_blend']['sha256'],
                         'mesh_checks': combines[v]['mesh_checks'],
                         'roundtrip_status': roundtrips[v]['status']} for v in variants},
        'fresh_meshes': meshes,
        'totals': {'vertices': total_vertices, 'triangles_after_duplicate_cleanup': total_triangles,
                   'unweighted_vertices': all_unweighted, 'non_normalized_vertices': all_nonnorm,
                   'max_influences': max_infl, 'shape_keys': shape_keys,
                   'raw_triangles_expected_config': cfg['geometry']['expected_raw_triangles']},
        'limitations': ['Blender validates FBX import/skinning; Unity import/runtime remains NOT_TESTED.']
    }
    armature_report = {
        'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
        'expected': cfg['armature'],
        'variants': {v: {'bone_union': {k: val for k, val in combines[v]['bone_union'].items() if k != 'added_bones'},
                         'alignment': combines[v]['alignment'],
                         'roundtrip_armature': {'bone_count': roundtrips[v]['armatures'][0]['bone_count'],
                                                'root_bones': roundtrips[v]['armatures'][0]['root_bones']}} for v in variants}
    }
    skin_report = {
        'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
        'fresh_meshes': [{'variant': m['variant'], 'name': m['name'], 'vertices': m['vertices'], 'triangles': m['triangles'],
                          'unweighted': m['unweighted_vertices'], 'non_normalized': m['non_normalized_vertices'],
                          'max_influences': m['max_influences'], 'shape_keys': m['shape_keys']} for m in meshes],
        'corrections_applied': 0,
        'note': 'Source weights preserved; no cross-character corrections applied.'
    }
    if hq_only:
        na = [{'name': 'base_geometry_armature_skinning_checks', 'status': 'NOT_APPLICABLE',
               'reason': 'declared HQ_ONLY profile: Base geometry/rig bundles absent; all HQ geometry/rig/skinning checks run'}]
        geometry_report['variant_profile_label'] = 'HQ_ONLY'
        geometry_report['coverage'] = 'HQ_ONLY: HQ body/head meshes, armature and skinning only; Base variant absent'
        geometry_report['not_applicable_checks'] = na
        armature_report['variant_profile_label'] = 'HQ_ONLY'
        armature_report['not_applicable_checks'] = na
        skin_report['variant_profile_label'] = 'HQ_ONLY'
        skin_report['not_applicable_checks'] = na
    fbx_report = {'schema_version': 1, 'splits': splits, 'imports': imports, 'combines': combines, 'roundtrips': roundtrips}
    if hq_only:
        fbx_report['variant_profile_label'] = 'HQ_ONLY'
        fbx_report['coverage'] = 'HQ_ONLY: HQ FBX/blend split/combine/roundtrip only; Base variant absent'
    write_json(sd / 'geometry.json', geometry_report)
    write_json(sd / 'armature.json', armature_report)
    write_json(sd / 'skinning.json', skin_report)
    write_json(sd / 'fbx_exports.json', fbx_report)
    return geometry_report
