from __future__ import annotations
import json, shutil, tempfile
from pathlib import Path
from character_pipeline.core.util import ROOT, read_json, write_json, sha256_file, run_command, resolve_user_path, path_for_io, remove_tree, resolve_config_source_root, prepare_selected_source, source_ignored_files
from character_pipeline.core.inspector_runtime import inspector_command, inspector_env
from character_pipeline.configuration.config import is_hq_only
from ..runner import WORK_PROFILE_CANDIDATE_ASSETS

STAGE_ID = "01_discovery"

def discover_source(source: Path):
    source = resolve_user_path(source)
    files = sorted(source.rglob('*.unity3d')) if source.is_dir() else ([source] if source.is_file() and source.suffix == '.unity3d' else [])
    ignored = source_ignored_files(source) if source.is_dir() else []
    return {"source": str(source.relative_to(ROOT)) if source.is_relative_to(ROOT) else str(source),
            "bundle_count": len(files),
            "bundles": [{"bundle_file": p.name, "relative_path": str(p.relative_to(source)) if source.is_dir() else p.name,
                         "size_bytes": path_for_io(p).stat().st_size, "sha256": sha256_file(p)} for p in files],
            "ignored_files": ignored,
            "ignored_file_details": [{"relative_path": rel, "name": Path(rel).name,
                                      "size_bytes": path_for_io(source / rel).stat().st_size} for rel in ignored]}

def run(ctx) -> dict:
    cfg = ctx.cfg; sd = ctx.stage_dir(STAGE_ID); sd.mkdir(parents=True, exist_ok=True)
    logs = ctx.run_dir / 'logs' / STAGE_ID; logs.mkdir(parents=True, exist_ok=True)
    candidate_profile = ctx.work_profile == WORK_PROFILE_CANDIDATE_ASSETS
    reports = {}
    extracted = {}
    ignored_cfg = cfg['source'].get('ignored_bundles') or {}
    ignored_inventory = []
    for key, root_key, expected in [
        ('character', 'source_root', cfg['source']['expected_bundles']),
        ('shaders', 'shared_shader_root', None)]:
        root = resolve_config_source_root(cfg, root_key)
        src_disc = discover_source(root)
        selected_names = None
        if expected is not None:
            found_bundles = {x['bundle_file']: x for x in src_disc['bundles']}
            found = sorted(found_bundles)
            required = sorted(expected)
            missing = sorted(set(required) - set(found))
            extra = sorted(set(found) - set(required))
            unrecognized = sorted(n for n in extra if n not in ignored_cfg)
            missing_ignored = sorted(set(ignored_cfg) - set(found))
            if missing or unrecognized or missing_ignored:
                raise ValueError(f"source bundle set mismatch for {key}: missing={missing or missing_ignored} "
                                 f"extra={unrecognized}")
            selected_names = required
            for name, role in sorted(ignored_cfg.items()):
                b = found_bundles[name]
                ignored_inventory.append({'group': key, 'bundle_file': name, 'role': role,
                                          'ignored': True, 'imported': False,
                                          'size_bytes': b['size_bytes'], 'sha256': b['sha256']})
        if key == 'shaders':
            n = cfg['source']['expected_shared_shader_bundles']
            if src_disc['bundle_count'] != n:
                raise ValueError(f"shared shader bundle count {src_disc['bundle_count']} != expected {n}")
        if key == 'shaders' and not expected and cfg['source']['expected_shared_shader_bundles'] == 0:
            # No shared shader .unity3d bundles configured (self-contained/legacy optional input).
            (sd / 'extracted' / 'shaders').mkdir(parents=True, exist_ok=True)
            reports['shaders'] = {
                'inspect_summary': None,
                'extract_summary': None,
                'inspect_report': None,
                'extract_report': None,
                'source_path': root.relative_to(ROOT).as_posix() if root.is_relative_to(ROOT) else str(root),
                'bundle_count': 0,
                'ignored_bundle_count': 0,
                'ignored_files': src_disc['ignored_files'],
                'ignored_file_details': src_disc['ignored_file_details'],
            }
            extracted['shaders'] = sd / 'extracted' / 'shaders'
            continue
        if candidate_profile and key == 'shaders':
            # Candidate work caches only need character bundles for stages 03-05.
            # Keep the directory-listed shader bundle count and file inventory in
            # reports, but do not run inspector/extraction subprocesses or write
            # extracted shader bundles.
            reports[key] = {
                'inspect_summary': None,
                'extract_summary': None,
                'inspect_report': None,
                'extract_report': None,
                'source_path': root.relative_to(ROOT).as_posix() if root.is_relative_to(ROOT) else str(root),
                'bundle_count': src_disc['bundle_count'],
                'ignored_bundle_count': 0,
                'ignored_files': src_disc['ignored_files'],
                'ignored_file_details': src_disc['ignored_file_details'],
                'skipped': True,
                'skipped_for_work_profile': WORK_PROFILE_CANDIDATE_ASSETS,
            }
            continue
        outdir = sd / 'extracted' / key
        insp_json = sd / f'inspect_{key}.json'; ext_json = sd / f'extract_{key}.json'
        env = inspector_env()
        # Keep temporary clean-source selection on the stage/cache filesystem (not /tmp
        # tmpfs) so hardlinks succeed instead of falling back to full bundle copies.
        selection_names = selected_names if selected_names is not None else sorted(p.name for p in root.glob('*.unity3d'))
        seeded_snapshot = bool(getattr(ctx, 'source_snapshot_seeded', False)) and key == 'character'
        if seeded_snapshot:
            if not outdir.is_dir():
                raise RuntimeError(f"seeded source snapshot missing extracted directory for {key}: {outdir}")
            missing_extracted = [n for n in selection_names if not (outdir / n).is_file()]
            if missing_extracted:
                raise RuntimeError(f"seeded source snapshot is incomplete for {key}: missing extracted bundles {missing_extracted}")
            if not insp_json.is_file() or not ext_json.is_file():
                raise RuntimeError(f"seeded source snapshot missing inspector reports for {key}: {insp_json.name}/{ext_json.name}")
            ir = read_json(insp_json); er = read_json(ext_json)
        else:
            with tempfile.TemporaryDirectory(prefix=f'stage01_select_{key}_', dir=sd) as selection_tmp:
                input_root = prepare_selected_source(root, selection_names, Path(selection_tmp) / 'source')
                r1 = run_command(inspector_command('inspect', input_root, '--recursive', '--json', insp_json), env=env, log_path=logs / f'inspect_{key}.log')
                if r1['exit_code'] != 0: raise RuntimeError(f"bundle inspector inspect failed for {key}: exit {r1['exit_code']}")
                if outdir.exists():
                    # fresh stage dir expected; remove only stage-local prior extraction if resume rerun
                    remove_tree(outdir)
                r2 = run_command(inspector_command('extract', input_root, '--recursive', '--output', outdir, '--json', ext_json), env=env, log_path=logs / f'extract_{key}.log')
                if r2['exit_code'] != 0: raise RuntimeError(f"bundle inspector extract failed for {key}: exit {r2['exit_code']}")
            ir = read_json(insp_json); er = read_json(ext_json)
        if not ir['summary']['all_passed'] or not er['summary']['all_passed']:
            raise RuntimeError(f"bundle inspector reported failures for {key}")
        expected_count = len(expected) if expected is not None else src_disc['bundle_count']
        reports[key] = {'inspect_summary': ir['summary'], 'extract_summary': er['summary'],
                        'inspect_report': str(insp_json.relative_to(ROOT)) if insp_json.is_relative_to(ROOT) else str(insp_json),
                        'extract_report': str(ext_json.relative_to(ROOT)) if ext_json.is_relative_to(ROOT) else str(ext_json),
                        'source_path': root.relative_to(ROOT).as_posix() if root.is_relative_to(ROOT) else str(root),
                        'bundle_count': expected_count,
                        'ignored_bundle_count': len(ignored_cfg) if expected is not None else 0,
                        'ignored_files': src_disc['ignored_files'],
                        'ignored_file_details': src_disc['ignored_file_details']}
        extracted[key] = outdir
    total = reports['character']['bundle_count'] + reports['shaders']['bundle_count']
    if total != cfg['source']['expected_total_bundles']:
        raise ValueError(f'total source bundles {total} != expected {cfg["source"]["expected_total_bundles"]}')
    extracted_roots = {'character': str((sd / 'extracted/character').relative_to(ROOT)) if (sd / 'extracted/character').is_relative_to(ROOT) else str(sd / 'extracted/character')}
    if not candidate_profile:
        extracted_roots['shaders'] = str((sd / 'extracted/shaders').relative_to(ROOT)) if (sd / 'extracted/shaders').is_relative_to(ROOT) else str(sd / 'extracted/shaders')
    result = {
        'schema_version': 1, 'stage': STAGE_ID, 'status': 'PASSED',
        'config': cfg['_path'], 'run_name': cfg['run_name'],
        'source': {'character_root': cfg['source']['source_root'], 'shared_shader_root': cfg['source']['shared_shader_root']},
        'bundle_counts': {'character': reports['character']['bundle_count'], 'shaders': reports['shaders']['bundle_count'], 'total': total},
        'ignored_bundles': ignored_inventory,
        'ignored_files': sorted(set(reports['character']['ignored_files']) | set(reports['shaders']['ignored_files'])),
        'ignored_files_by_group': {k: reports[k]['ignored_files'] for k in ('character', 'shaders')},
        'ignored_file_details': {k: reports[k]['ignored_file_details'] for k in ('character', 'shaders')},
        'reports': reports,
        'extracted_roots': extracted_roots,
    }
    if candidate_profile:
        result['work_profile'] = WORK_PROFILE_CANDIDATE_ASSETS
    # deterministic bundle inventory list
    bundles = []
    for group in ('character', 'shaders'):
        root = resolve_config_source_root(cfg, 'source_root' if group == 'character' else 'shared_shader_root')
        for p in sorted(root.glob('*.unity3d')):
            if group == 'shaders' or p.name in cfg['source']['expected_bundles']:
                bundles.append({'group': group, 'bundle_file': p.name, 'role': cfg['source']['bundle_roles'].get(p.name, 'shared_shader_library_dependency'),
                                'size_bytes': path_for_io(p).stat().st_size, 'sha256': sha256_file(p)})
    result['bundles'] = sorted(bundles, key=lambda x: (x['group'], x['bundle_file']))
    if is_hq_only(cfg):
        result['variant_profile_label'] = 'HQ_ONLY'
        result['coverage'] = 'HQ_ONLY: declared 9-bundle HQ-only source profile (Base md_body/tx_body absent); 10 shared shader bundles; total 19'
        result['not_applicable_checks'] = [{'name': 'base_variant_source_bundles', 'status': 'NOT_APPLICABLE',
                                            'reason': 'declared HQ_ONLY profile: Base md_body and tx_body bundles confirmed absent'}]
    write_json(sd / 'discovery.json', result)
    return result
