from __future__ import annotations
import json
from pathlib import Path
from character_pipeline.core.util import resolve_config_path, ROOT, read_json, write_json, run_command, sha256_file, extract_warning_lines, assetstudio_env, path_for_io
from character_pipeline.source.asset_classifier import classify_dump
from character_pipeline.configuration.config import is_hq_only
from ..runner import WORK_PROFILE_CANDIDATE_ASSETS

STAGE_ID = "02_analysis"

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    candidate_profile = ctx.work_profile == WORK_PROFILE_CANDIDATE_ASSETS
    disc = read_json(ctx.stage_dir('01_discovery') / 'discovery.json')
    asset = resolve_config_path(cfg['tools']['assetstudio_executable'], config_path=cfg.get('_path'), legacy_root=ROOT)
    env = assetstudio_env(cfg)
    groups = (('character', 'character'),) if candidate_profile else (('character', 'character'), ('shaders', 'shaders'))
    seeded_snapshot = bool(getattr(ctx, 'source_snapshot_seeded', False))
    records = []
    deps = {}
    for group, extracted_key in groups:
        for b in [x for x in disc['bundles'] if x['group'] == group]:
            stem = Path(b['bundle_file']).stem
            bundle = ctx.stage_dir('01_discovery') / 'extracted' / extracted_key / b['bundle_file']
            outdir = sd / 'dumps' / group / stem
            if seeded_snapshot:
                if not outdir.is_dir():
                    raise RuntimeError(f"seeded source snapshot missing dump directory for {b['bundle_file']}: {outdir}")
                r = {'exit_code': 0, 'stdout': '', 'stderr': ''}
            else:
                if outdir.exists():
                    from character_pipeline.core.util import remove_tree; remove_tree(outdir)
                outdir.mkdir(parents=True)
                cmd = [asset, bundle, '-m', 'jsonDump', '--load-all', '-g', 'container', '-f', 'assetName_pathID', '-o', outdir]
                r = run_command(cmd, env=env, log_path=logs / f"dump_{group}_{stem}.log")
                if r['exit_code'] != 0:
                    raise RuntimeError(f"AssetStudio jsonDump failed for {b['bundle_file']}: exit {r['exit_code']}")
            files = sorted(outdir.rglob('*.json'))
            if not files:
                raise RuntimeError(f"AssetStudio jsonDump produced no JSON for {b['bundle_file']}: {outdir}")
            counts = {}; names = {'Material': [], 'Texture2D': [], 'AnimationClip': [], 'Shader': [], 'SkinnedMeshRenderer': [], 'Mesh': []}
            warnings = [] if seeded_snapshot else extract_warning_lines(r)
            dep_value = None
            file_bytes = sum(path_for_io(p).stat().st_size for p in files)
            for p in files:
                try:
                    d = read_json(p)
                except Exception as exc:
                    raise RuntimeError(
                        f'failed to parse analysis JSON for bundle {b["bundle_file"]} at {p}: {exc}') from exc
                if not isinstance(d, dict):
                    raise RuntimeError(
                        f'invalid analysis JSON for bundle {b["bundle_file"]} at {p}: expected object')
                if dep_value is None and 'm_Dependencies' in d:
                    dep_value = [str(x) for x in d.get('m_Dependencies', [])]
                t = classify_dump(d); counts[t] = counts.get(t, 0) + 1
                if t in names:
                    n = d.get('m_Name') or (d.get('m_ParsedForm') or {}).get('m_Name')
                    if t == 'SkinnedMeshRenderer':
                        n = None
                    if n is not None: names[t].append(n)
            if dep_value is not None:
                deps[stem] = dep_value
            records.append({'group': group, 'bundle_file': b['bundle_file'], 'bundle_stem': stem,
                            'dump_dir': outdir.relative_to(ROOT).as_posix() if outdir.is_relative_to(ROOT) else str(outdir),
                            'json_file_count': len(files), 'json_bytes': file_bytes,
                            'asset_counts': {k: counts[k] for k in sorted(counts)},
                            'material_names': sorted(set(names['Material'])),
                            'texture_names': sorted(set(names['Texture2D'])),
                            'animation_clip_names': sorted(set(names['AnimationClip'])),
                            'shader_names': sorted(set(names['Shader'])),
                            'warning_error_lines': warnings,
                            'dump_succeeded': len(files) > 0 and not warnings})
    total_files = sum(r['json_file_count'] for r in records)
    failed = [r['bundle_file'] for r in records if not r['dump_succeeded']]
    if failed: raise RuntimeError(f'AssetStudio dump warnings/empty bundles: {failed}')
    result = {'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
              'summary': {'bundle_count': len(records), 'total_json_files': total_files,
                          'warning_error_lines': sum(len(r['warning_error_lines']) for r in records),
                          'dump_failed_count': 0},
              'bundles': sorted(records, key=lambda x: (x['group'], x['bundle_file'])),
              'declared_dependencies': deps,
              'material_occurrences': sum(len(r['material_names']) for r in records if r['group'] == 'character'),
              'unique_material_names': len({n for r in records if r['group'] == 'character' for n in r['material_names']}),
              'unique_texture_names': len({n for r in records if r['group'] == 'character' for n in r['texture_names']}),
              'unique_clip_names': len({n for r in records if r['group'] == 'character' for n in r['animation_clip_names']})}
    if candidate_profile:
        shader_count = (disc.get('bundle_counts') or {}).get('shaders')
        if shader_count is None:
            shader_count = sum(1 for b in disc.get('bundles', []) if b.get('group') == 'shaders')
        result['work_profile'] = WORK_PROFILE_CANDIDATE_ASSETS
        result['skipped_groups'] = ['shaders']
        result['skipped_shader_bundle_count'] = shader_count
    if is_hq_only(cfg):
        result['variant_profile_label'] = 'HQ_ONLY'
        if candidate_profile:
            result['coverage'] = (f'HQ_ONLY: fresh dumps cover present {len(records)} character bundles only '
                                  '(candidate_assets work profile; shared shader bundles skipped)')
        else:
            result['coverage'] = 'HQ_ONLY: fresh dumps cover present 9 character bundles + 10 shared shader bundles'
        result['not_applicable_checks'] = [{'name': 'base_variant_analysis', 'status': 'NOT_APPLICABLE',
                                            'reason': 'declared HQ_ONLY profile: Base md_body/tx_body absent; base head analyzed for clips only'}]
    write_json(sd / 'analysis.json', result)
    return result
