"""Source extraction and AssetStudio jsonDump preparation for init-config."""
from __future__ import annotations

import tempfile
from pathlib import Path

from character_pipeline.configuration.cg_common import InitConfigError, _rel
from character_pipeline.core.util import ROOT, extract_warning_lines, prepare_selected_source, read_json, resolve_config_path, cleanup_tempdir, run_command as _default_run_command, source_needs_clean_selection
from character_pipeline.core.inspector_runtime import inspector_command, inspector_env

WORK_LAYOUT_INIT = 'init'
WORK_LAYOUT_STAGE_CACHE = 'stage_cache'

def _prepare_extraction_and_dumps(source_abs: Path, work_dir: Path,
                                  shared_shader_dir: Path, tools: dict,
                                  bundle_names: list[str] | None = None, *,
                                  layout: str = WORK_LAYOUT_INIT,
                                  run_command=None) -> tuple[Path, Path]:
    if run_command is None:
        run_command = _default_run_command
    if layout not in (WORK_LAYOUT_INIT, WORK_LAYOUT_STAGE_CACHE):
        raise InitConfigError(f'unknown init work layout: {layout!r}')
    stage_cache = layout == WORK_LAYOUT_STAGE_CACHE
    if stage_cache:
        stage01 = work_dir / 'stages/01_discovery'
        stage02 = work_dir / 'stages/02_analysis'
        extracted = stage01 / 'extracted/character'
        dumps = stage02 / 'dumps/character'
        log01 = work_dir / 'logs/01_discovery'
        log02 = work_dir / 'logs/02_analysis'
        for d in (extracted, dumps, log01, log02):
            d.mkdir(parents=True, exist_ok=True)
        inspect_json = stage01 / 'inspect_character.json'
        extract_json = stage01 / 'extract_character.json'
        logs = None
    else:
        extracted = work_dir / 'extracted_character'
        dumps = work_dir / 'dumps_character'
        logs = work_dir / 'logs'
        for d in (extracted, dumps, logs):
            d.mkdir(parents=True, exist_ok=True)
        inspect_json = extract_json = None
        log01 = log02 = None
    all_names = sorted(p.name for p in source_abs.glob('*.unity3d'))
    selected_names = sorted(bundle_names) if bundle_names is not None else all_names
    if not selected_names:
        raise InitConfigError(f'no imported source bundles selected from {_rel(source_abs)}')
    env_insp = inspector_env()
    selection_ctx = None
    extract_input = source_abs
    try:
        if selected_names != all_names or source_needs_clean_selection(source_abs, selected_names):
            selection_dir = stage01 if stage_cache else work_dir
            selection_ctx = tempfile.TemporaryDirectory(prefix='character_pipeline_select_', dir=selection_dir, ignore_cleanup_errors=True)
            extract_input = prepare_selected_source(
                source_abs, selected_names, Path(selection_ctx.name) / 'selected_source')
        if stage_cache:
            r1 = run_command(inspector_command('inspect', extract_input, '--recursive', '--json', inspect_json),
                             env=env_insp, log_path=log01 / 'inspect_character.log')
            if r1['exit_code'] != 0:
                raise InitConfigError(f'source bundle inspection failed for {_rel(source_abs)}: exit {r1["exit_code"]}')
            r2 = run_command(inspector_command('extract', extract_input, '--recursive', '--output', extracted, '--json', extract_json),
                             env=env_insp, log_path=log01 / 'extract_character.log')
            if r2['exit_code'] != 0:
                raise InitConfigError(f'source bundle extraction failed for {_rel(source_abs)}: exit {r2["exit_code"]}')
            ir = read_json(inspect_json); er = read_json(extract_json)
            if not ir['summary']['all_passed'] or not er['summary']['all_passed']:
                raise InitConfigError(f'bundle inspector reported failures for {_rel(source_abs)}')
        else:
            cmd = inspector_command('extract', extract_input, '--recursive', '--output', extracted)
            r = run_command(cmd, env=env_insp, log_path=logs / 'inspect_extract.log')
            if r['exit_code'] != 0:
                raise InitConfigError(f'source bundle extraction failed for {_rel(source_abs)}: exit {r["exit_code"]}')
    finally:
        if selection_ctx is not None:
            cleanup_tempdir(selection_ctx)
    asset = resolve_config_path(tools['assetstudio_executable'], legacy_root=ROOT)
    env_as = {'DOTNET_ROOT': str(resolve_config_path(tools['dotnet_root'], legacy_root=ROOT))}
    for name in selected_names:
        src = source_abs / name
        extracted_bundle = extracted / src.name
        if not extracted_bundle.is_file():
            raise InitConfigError(f'extracted source bundle missing after inspector extract: {src.name}')
        stem = src.stem
        outdir = dumps / stem
        outdir.mkdir(parents=True, exist_ok=True)
        cmd = [str(asset), str(extracted_bundle), '-m', 'jsonDump', '--load-all', '-g', 'container',
               '-f', 'assetName_pathID', '-o', str(outdir)]
        log_path = (log02 / f'dump_character_{stem}.log') if stage_cache else (logs / f'dump_{stem}.log')
        r = run_command(cmd, env=env_as, log_path=log_path)
        if r['exit_code'] != 0:
            raise InitConfigError(f'AssetStudio jsonDump failed for {src.name}: exit {r["exit_code"]}')
        warnings = extract_warning_lines(r)
        if warnings:
            raise InitConfigError(f'AssetStudio jsonDump reported warning/error for {src.name}: {warnings[:3]}')
        if not list(outdir.rglob('*.json')):
            raise InitConfigError(f'AssetStudio jsonDump produced no JSON for {src.name}')
    return extracted, dumps