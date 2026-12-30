from __future__ import annotations
import shutil
import traceback
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from character_pipeline.configuration.config import config_hash, load_config, find_unresolved_human_review, is_hq_only, preflight_tool_paths
from character_pipeline.core.util import ROOT, read_json, write_json, tree_manifest, json_hash, resolve_user_path, workspace_root, ensure_workspace
from character_pipeline.core.fingerprint import SourceManifest, build_source_manifest, pipeline_code_hashes, tool_identities
from . import __version__
from character_pipeline.core.errors import CliUsageError, ConfigValidationError

STAGE_ORDER = ['01_discovery','02_analysis','03_geometry','04_materials','05_animation','06_blender','07_unity','08_validation']
STAGE_DEPENDENCIES = {
    '01_discovery': (),
    '02_analysis': ('01_discovery',),
    '03_geometry': ('01_discovery',),
    '04_materials': ('02_analysis',),
    '05_animation': ('02_analysis',),
    '06_blender': ('03_geometry', '04_materials', '05_animation'),
    '07_unity': ('03_geometry', '04_materials', '05_animation'),
    '08_validation': ('06_blender', '07_unity'),
}
WORK_PROFILE_FULL = 'full'
WORK_PROFILE_CANDIDATE_ASSETS = 'candidate_assets'
WORK_PROFILES = (WORK_PROFILE_FULL, WORK_PROFILE_CANDIDATE_ASSETS)
STAGE_TITLES = {
 '01_discovery':'Discovery and extraction', '02_analysis':'Asset analysis and dependency mapping',
 '03_geometry':'Geometry, armature and skinning', '04_materials':'Textures, materials and shaders',
 '05_animation':'Animation conversion', '06_blender':'Blender prototype and FBX export',
 '07_unity':'Unity project generation', '08_validation':'Static validation, provenance and report'}

_STAGE_MODULE_NAMES = {
    '01_discovery': 'discovery',
    '02_analysis': 'analysis',
    '03_geometry': 'geometry',
    '04_materials': 'materials',
    '05_animation': 'animation',
    '06_blender': 'blender',
    '07_unity': 'unity',
    '08_validation': 'validation',
}


def _stage_module(stage_id):
    import importlib
    return importlib.import_module(f'.stages.{_STAGE_MODULE_NAMES[stage_id]}', __package__)

class StageContext:
    def __init__(self, cfg, run_dir: Path, cache_dir: Path | None = None, *, work_profile: str = WORK_PROFILE_FULL,
                 source_snapshot_seeded: bool = False):
        if work_profile not in WORK_PROFILES:
            raise CliUsageError(f'unknown work profile {work_profile!r}; expected one of {WORK_PROFILES}')
        self.cfg = cfg
        self.run_dir = Path(run_dir).resolve()
        self.cache_dir = Path(cache_dir).resolve() if cache_dir is not None else self.run_dir
        self.work_profile = work_profile
        self.source_snapshot_seeded = bool(source_snapshot_seeded)
    def stage_dir(self, stage_id: str) -> Path:
        return self.cache_dir / 'stages' / stage_id

def _workspace_run_dirs(cfg: dict, workspace=None, run_id: str | None = None):
    ws = ensure_workspace(workspace_root(workspace))
    costume = f"{cfg['character']['slug'].replace('-', '_')}_{cfg['costume']['slug'].replace('-', '_')}"
    run_id = run_id or cfg['run_name']
    return ws / 'runs' / costume / run_id, ws / 'cache' / costume / run_id, ws

def _materialize_run_reports(cache_dir: Path, run_dir: Path):
    """Copy curated JSON/MD reports and validation output from cache to run dir."""
    import shutil as _shutil
    if cache_dir.resolve() == run_dir.resolve():
        return
    skip_dirs = {'extracted', 'dumps', 'proposed_unity', 'fbx_exports', 'combined_blend', 'work', 'extracted_character', 'dumps_character'}
    stages = cache_dir / 'stages'
    if not stages.is_dir():
        return
    for sd in sorted(p for p in stages.iterdir() if p.is_dir()):
        for f in sorted(sd.rglob('*')):
            if not f.is_file() or f.suffix.lower() not in ('.json', '.md', '.txt'):
                continue
            rel = f.relative_to(sd)
            if any(part in skip_dirs for part in rel.parts):
                continue
            if f.stat().st_size > 10 * 1024 * 1024:
                continue
            if sd.name == '08_validation':
                dest = run_dir / 'validation' / rel
            else:
                dest = run_dir / 'reports' / sd.name / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            _shutil.copy2(f, dest)

def compute_fingerprint(cfg, *, source_manifest: SourceManifest | None = None, tool_cache=None) -> dict:
    manifest = source_manifest if source_manifest is not None else build_source_manifest(cfg)
    inputs = manifest.input_hashes()
    tools = tool_identities(cfg, cache=tool_cache, include_pipeline_code=True)
    return {'config_hash': config_hash(cfg), 'input_hashes': inputs,
            'input_hash': json_hash(inputs), 'tool_hashes': tools, 'tool_hash': json_hash(tools),
            'fingerprint': json_hash({'config': config_hash(cfg), 'inputs': inputs, 'tools': tools})}

def _stage_traceback_path(ctx, sid):
    return ctx.run_dir / 'logs' / sid / 'traceback.log'


def _write_stage_traceback(ctx, sid, *, clear=False):
    path = _stage_traceback_path(ctx, sid)
    if clear:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(traceback.format_exc(), encoding='utf-8')
    return path


def _execute_pipeline_stage(ctx, cfg, sid, quiet=False):
    sdir = ctx.stage_dir(sid); sdir.mkdir(parents=True, exist_ok=True)
    _write_stage_traceback(ctx, sid, clear=True)
    try:
        if not quiet:
            print(f'[{cfg["run_name"]}] running {sid} ({STAGE_TITLES[sid]})', flush=True)
        mod = _stage_module(sid)
        mod.run(ctx)
        write_json(sdir / 'status.json', {'stage': sid, 'status': 'PASSED'})
        return {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'PASSED'}
    except Exception as exc:
        try:
            _write_stage_traceback(ctx, sid)
        except OSError:
            pass
        write_json(sdir / 'status.json', {
            'stage': sid, 'status': 'FAILED', 'error_type': type(exc).__name__, 'message': str(exc)})
        if not quiet:
            print(f'[{cfg["run_name"]}] FAILED {sid}: {exc}', flush=True)
        return {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'FAILED', 'error': str(exc)}


def _run_dag_stages(ctx, cfg, selected_ids, workers, quiet, stages_out):
    selected_set = set(selected_ids)
    stage_status = {}
    pending = []
    for sid in selected_ids:
        existing = stages_out.get(sid) or {}
        if existing.get('status') == 'PASSED':
            stage_status[sid] = 'PASSED'
        else:
            # Failed/blocked stages from an earlier resume are re-run in this invocation;
            # do not let stale statuses block their dependents before the retry completes.
            stage_status[sid] = None
            pending.append(sid)
    running = {}

    def mark_blocked(sid):
        sdir = ctx.stage_dir(sid); sdir.mkdir(parents=True, exist_ok=True)
        write_json(sdir / 'status.json', {'stage': sid, 'status': 'BLOCKED', 'reason': 'dependency failed'})
        stages_out[sid] = {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'BLOCKED',
                           'reason': 'dependency failed'}
        stage_status[sid] = 'BLOCKED'

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or running:
            for sid in list(pending):
                deps = [d for d in STAGE_DEPENDENCIES[sid] if d in selected_set]
                if any(stage_status.get(d) in ('FAILED', 'BLOCKED') for d in deps):
                    pending.remove(sid)
                    mark_blocked(sid)
                    continue
                if all(stage_status.get(d) == 'PASSED' for d in deps):
                    pending.remove(sid)
                    fut = pool.submit(_execute_pipeline_stage, ctx, cfg, sid, quiet)
                    running[fut] = sid
            if not running:
                if pending:
                    for sid in list(pending):
                        pending.remove(sid)
                        mark_blocked(sid)
                    continue
                break
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for fut in done:
                sid = running.pop(fut)
                rec = fut.result()
                stages_out[sid] = rec
                stage_status[sid] = rec['status']
    return stages_out


def run_pipeline(cfg_or_path, output_dir=None, *, from_stage=None, to_stage=None, overwrite=False, resume=False, quiet=False,
                 workspace=None, run_id=None, scheduler='linear', workers=None):
    if scheduler not in ('linear', 'dag'):
        raise CliUsageError(f'unknown scheduler {scheduler!r}; expected linear or dag')
    max_workers = 2 if workers is None else int(workers)
    if max_workers < 1:
        raise CliUsageError('workers must be >= 1')
    cfg = load_config(resolve_user_path(cfg_or_path)) if not isinstance(cfg_or_path, dict) else cfg_or_path
    unresolved = find_unresolved_human_review(cfg)
    if unresolved:
        fields = ', '.join(sorted({u['path'] for u in unresolved}))
        raise ConfigValidationError(f'refusing to run config with unresolved human-review placeholder values: {fields}')
    workspace_mode = output_dir is None
    if workspace_mode:
        run_dir, cache_dir, ws = _workspace_run_dirs(cfg, workspace=workspace, run_id=run_id)
    else:
        run_dir = resolve_user_path(output_dir)
        cache_dir = run_dir
        ws = workspace_root(workspace)
    # safety: refuse output inside protected source/deliverable dirs
    protected = [ROOT/x for x in ('models','shaders','nao-knight','M1','M2','M3','M4','M5','M6','M7')]
    if run_dir == ROOT or any(run_dir == p or p in run_dir.parents for p in protected):
        raise CliUsageError(f'refusing unsafe output directory: {run_dir}')
    if from_stage and from_stage not in STAGE_ORDER: raise CliUsageError(f'unknown --from stage {from_stage}')
    if to_stage and to_stage not in STAGE_ORDER: raise CliUsageError(f'unknown --to stage {to_stage}')
    start_i = STAGE_ORDER.index(from_stage) if from_stage else 0
    end_i = STAGE_ORDER.index(to_stage) if to_stage else len(STAGE_ORDER)-1
    if start_i > end_i: raise CliUsageError('--from stage must not be after --to stage')
    requested_start_i = start_i
    requested_end_i = end_i
    selected_stages = set(STAGE_ORDER[start_i:end_i + 1])
    need_assetstudio = bool(selected_stages & {'02_analysis', '03_geometry', '04_materials'})
    need_blender = bool(selected_stages & {'03_geometry', '06_blender'})
    preflight_tool_paths(cfg, require_assetstudio=need_assetstudio,
                         require_dotnet=need_assetstudio, require_blender=need_blender)
    source_manifest = build_source_manifest(cfg)
    fp = compute_fingerprint(cfg, source_manifest=source_manifest)
    manifest_path = run_dir / 'run_manifest.json'
    if run_dir.exists() and any(run_dir.iterdir()):
        if overwrite:
            shutil.rmtree(run_dir)
        elif manifest_path.exists() and resume:
            manifest = read_json(manifest_path)
            if manifest.get('fingerprint') != fp['fingerprint']:
                raise ConfigValidationError('resume refused: configuration, source bundle or tool hashes differ from existing run; rerun with --overwrite')
            # resume: skip stages already PASSED in manifest
            stages = {s['id']: s for s in manifest.get('stages', [])}
            completed = [sid for sid in STAGE_ORDER if stages.get(sid, {}).get('status') == 'PASSED']
            all_done = len(completed) == len(STAGE_ORDER)
            if all_done:
                if not quiet: print(f'[{cfg["run_name"]}] resume: all stages already PASSED ({run_dir})')
                return manifest
            start_i = STAGE_ORDER.index(next(sid for sid in STAGE_ORDER if sid not in completed))
        else:
            raise ConfigValidationError(f'output directory already exists and is not empty: {run_dir}; use --overwrite or --resume')
    run_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)
    ctx = StageContext(cfg, run_dir, cache_dir if workspace_mode else None)
    stages_out = {}
    if resume and manifest_path.exists():
        for s in read_json(manifest_path).get('stages', []): stages_out[s['id']] = s
    if scheduler == 'linear':
        blocked = False
        for idx, sid in enumerate(STAGE_ORDER):
            if idx < start_i or idx > end_i:
                if sid in stages_out: continue
                stages_out[sid] = {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'BLOCKED' if idx > end_i else 'NOT_RUN'}
                continue
            if sid in stages_out and stages_out[sid].get('status') == 'PASSED':
                continue
            sdir = ctx.stage_dir(sid); sdir.mkdir(parents=True, exist_ok=True)
            if blocked:
                write_json(sdir / 'status.json', {'stage': sid, 'status': 'BLOCKED', 'reason': 'dependency failed'})
                stages_out[sid] = {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'BLOCKED', 'reason': 'dependency failed'}
                continue
            rec = _execute_pipeline_stage(ctx, cfg, sid, quiet)
            stages_out[sid] = rec
            if rec['status'] != 'PASSED':
                blocked = True
    else:
        for idx, sid in enumerate(STAGE_ORDER):
            if idx < requested_start_i or idx > requested_end_i:
                if sid in stages_out: continue
                stages_out[sid] = {'id': sid, 'name': STAGE_TITLES[sid],
                                   'status': 'BLOCKED' if idx > requested_end_i else 'NOT_RUN'}
        stages_out = _run_dag_stages(ctx, cfg, STAGE_ORDER[requested_start_i:requested_end_i+1],
                                     max_workers, quiet, stages_out)
    ordered = [stages_out.get(sid, {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'NOT_RUN'}) for sid in STAGE_ORDER]
    overall = 'PASSED' if all(s['status'] == 'PASSED' for s in ordered) else ('FAILED' if any(s['status'] == 'FAILED' for s in ordered) else 'PARTIAL')
    requested = [stages_out.get(sid, {'id': sid, 'name': STAGE_TITLES[sid], 'status': 'NOT_RUN'})
                 for sid in STAGE_ORDER[requested_start_i:requested_end_i+1]]
    requested_status = 'PASSED' if all(s['status'] == 'PASSED' for s in requested) else ('FAILED' if any(s['status'] == 'FAILED' for s in requested) else 'PARTIAL')
    # Materialize curated reports before computing the deterministic output manifest.
    # Exclude logs, temp files and run_manifest.json itself so self-hashing never occurs.
    manifest = {
        'schema_version': 1, 'pipeline_version': __version__, 'run_name': cfg['run_name'],
        'character': cfg['character'], 'costume': cfg['costume'], 'config_path': cfg['_path'],
        'config_hash': fp['config_hash'], 'input_hash': fp['input_hash'], 'tool_hash': fp['tool_hash'],
        'tool_hashes': fp['tool_hashes'], 'fingerprint': fp['fingerprint'],
        'overall_status': overall, 'requested_status': requested_status, 'stages': ordered,
    }
    if is_hq_only(cfg):
        manifest['variant_profile_label'] = 'HQ_ONLY'
        manifest['coverage'] = 'HQ_ONLY: HQ variant only; Base geometry/material/texture variants absent; Base checks listed NOT_APPLICABLE; not full Base+HQ coverage'
    if workspace_mode:
        manifest['workspace'] = ws.relative_to(ROOT).as_posix() if ws.is_relative_to(ROOT) else str(ws)
        manifest['run_dir'] = run_dir.relative_to(ROOT).as_posix() if run_dir.is_relative_to(ROOT) else str(run_dir)
        manifest['cache_dir'] = cache_dir.relative_to(ROOT).as_posix() if cache_dir.is_relative_to(ROOT) else str(cache_dir)
        _materialize_run_reports(cache_dir, run_dir)
    manifest['output_manifest'] = tree_manifest(run_dir, exclude_dirs=('logs',), exclude_names=('run_manifest.json',), exclude_suffixes=('.tmp',))
    write_json(run_dir / 'run_manifest.json', manifest)
    return manifest

def validate_existing(cfg_path, output_dir=None, *, workspace=None, run_id=None):
    from .stages import validation
    cfg = load_config(resolve_user_path(cfg_path))
    if output_dir is None:
        run_dir, cache_dir, _ = _workspace_run_dirs(cfg, workspace=workspace, run_id=run_id)
        ctx = StageContext(cfg, run_dir, cache_dir)
    else:
        run_dir = resolve_user_path(output_dir)
        ctx = StageContext(cfg, run_dir)
    return validation.validate_only(ctx)
