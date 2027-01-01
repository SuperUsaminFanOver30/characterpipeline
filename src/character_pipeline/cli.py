from __future__ import annotations
import argparse, json, os, sys
from pathlib import Path
from character_pipeline.core.util import ROOT, write_json, read_json, sha256_file, resolve_user_path, workspace_root
from character_pipeline.configuration.config import DEFAULTS_ENV, load_config, find_unresolved_human_review
from .runner import run_pipeline, validate_existing, STAGE_ORDER, STAGE_TITLES
from .stages.discovery import discover_source
from character_pipeline.core.errors import CliUsageError, cli_exit_code

def _print_json(v):
    print(json.dumps(v, indent=2, sort_keys=True, ensure_ascii=False))

def _user_path(p):
    return resolve_user_path(p) if p is not None else None


_JSON_ERRORS = False
WORKSPACE_HELP = 'workspace root (default: CHARACTER_PIPELINE_WORKSPACE or <repo>/workspace)'


def _error_payload(command, exc):
    payload = {
        'schema_version': 1,
        'status': 'FAILED',
        'command': command,
        'error': str(exc),
        'code': type(exc).__name__,
        'exit_code': cli_exit_code(exc),
    }
    blockers = getattr(exc, 'blockers', None)
    if blockers:
        payload['blockers'] = blockers
    details = getattr(exc, 'details', None)
    if details:
        payload['details'] = details
    return payload


def _report_failure(command, exc, *, text=None):
    if _JSON_ERRORS:
        _print_json(_error_payload(command, exc))
    else:
        print(text or f'{command} failed: {exc}', file=sys.stderr)
    return cli_exit_code(exc)


def cmd_discover(args):
    try:
        src = _user_path(args.source)
        if not src.exists():
            raise CliUsageError(f'source does not exist: {src}')
        info = discover_source(src)
    except Exception as exc:
        return _report_failure('discover', exc)
    _print_json(info)
    return 0

def cmd_plan(args):
    plans = []
    for path in args.config:
        try:
            cfg = load_config(_user_path(path))
        except Exception as exc:
            return _report_failure('plan', exc, text=f'plan failed for {path}: {exc}')
        stages = [{'id': sid, 'name': STAGE_TITLES[sid], 'output_dir': f'stages/{sid}'} for sid in STAGE_ORDER]
        unresolved = find_unresolved_human_review(cfg)
        ready = not unresolved
        plan = {'config': cfg['_path'], 'run_name': cfg['run_name'], 'character': cfg['character'],
                'costume': cfg['costume'], 'stages': stages,
                'config_ready': ready,
                'readiness': 'READY' if ready else 'NOT_READY',
                'unresolved_human_review_fields': unresolved,
                'readiness_message': 'config is ready' if ready else 'config is NOT READY: unresolved human-review placeholder values must be replaced before run',
                'inputs': {'source_root': cfg['source']['source_root'], 'shared_shader_root': cfg['source']['shared_shader_root'],
                           'expected_total_bundles': cfg['source']['expected_total_bundles']},
                'tools': {'assetstudio': cfg['tools']['assetstudio_executable'], 'blender_primary': cfg['blender']['primary_executable'], 'blender_secondary': cfg['blender']['secondary_executable']},
                'outputs': {'unity_project': '<output>/unity_project', 'validation': '<output>/stages/08_validation/static_validation.json'}}
        if cfg['source'].get('variant_profile') == 'hq-only':
            plan['variant_profile_label'] = 'HQ_ONLY'
            plan['coverage'] = 'HQ_ONLY: HQ variant only; Base checks NOT_APPLICABLE'
        plans.append(plan)
    all_ready = all(p['config_ready'] for p in plans)
    _print_json({'dry_run': True, 'writes': [], 'config_ready': all_ready,
                 'readiness': 'READY' if all_ready else 'NOT_READY',
                 'readiness_message': 'all configs are ready' if all_ready else 'ONE OR MORE CONFIGS ARE NOT READY: unresolved human-review placeholder values must be replaced before run',
                 'plans': plans})
    return 0

def cmd_run(args):
    cfg_path = _user_path(args.config)
    out_path = _user_path(args.output) if args.output else None
    try:
        m = run_pipeline(cfg_path, out_path, from_stage=args.from_stage, to_stage=args.to_stage,
                         overwrite=args.overwrite, resume=args.resume, quiet=False,
                         workspace=args.workspace, run_id=args.run_id,
                         scheduler=getattr(args, 'scheduler', 'linear'),
                         workers=getattr(args, 'workers', None))
    except Exception as exc:
        return _report_failure('run', exc)
    output = m.get('run_dir') or (str(out_path) if out_path is not None else None)
    print(json.dumps({'run_name': m['run_name'], 'overall_status': m['overall_status'], 'output': output}, indent=2))
    return 0 if m.get('requested_status') == 'PASSED' else 1

def cmd_batch(args):
    ws = workspace_root(args.workspace)
    explicit_root = args.output_root is not None
    root = _user_path(args.output_root) if explicit_root else (ws / 'runs')
    if explicit_root and root.exists() and any(root.iterdir()) and not (args.overwrite or args.resume):
        exc = CliUsageError(f'output root already exists and is non-empty: {root}; use --overwrite or --resume')
        return _report_failure('batch', exc)
    root.mkdir(parents=True, exist_ok=True)
    results = []
    for cfg_path_raw in args.configs:
        cfg_path = _user_path(cfg_path_raw)
        try:
            cfg = load_config(cfg_path)
            if explicit_root:
                run_dir = root / cfg['run_name']
                m = run_pipeline(cfg_path, run_dir, overwrite=args.overwrite, resume=args.resume, quiet=False, workspace=ws)
                run_dir_out = run_dir
            else:
                m = run_pipeline(cfg_path, None, overwrite=args.overwrite, resume=args.resume, quiet=False,
                                 workspace=ws, run_id=cfg['run_name'])
                run_dir_out = Path(m.get('run_dir') or (ws / 'runs'))
            results.append({'config': cfg['_path'], 'run_name': cfg['run_name'],
                            'output': str(run_dir_out.relative_to(ROOT)) if run_dir_out.is_relative_to(ROOT) else str(run_dir_out),
                            'status': m['overall_status']})
        except Exception as exc:
            results.append({'config': str(cfg_path), 'run_name': None, 'status': 'FAILED', 'error': str(exc)})
    summary = {'schema_version': 1, 'batch_status': 'PASSED' if all(r['status'] == 'PASSED' for r in results) else 'FAILED', 'runs': results}
    summary_path = (root if explicit_root else ws / 'runs') / 'batch_summary.json'
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(summary_path, summary)
    print(json.dumps(summary, indent=2))
    return 0 if summary['batch_status'] == 'PASSED' else 1

def cmd_validate(args):
    try:
        res = validate_existing(_user_path(args.config), _user_path(args.output) if args.output else None,
                                workspace=args.workspace, run_id=args.run_id)
    except Exception as exc:
        return _report_failure('validate', exc)
    print(json.dumps({'status': res.get('status'), 'passed': res.get('passed'), 'failed': res.get('failed'), 'total': res.get('total'),
                      'report': res.get('report_path')}, indent=2))
    return 0 if res.get('status') == 'PASSED' else 1

def cmd_init_config(args):
    try:
        from character_pipeline.configuration.config_generator import init_config
        report = init_config(_user_path(args.source), _user_path(args.output) if args.output else None,
                             report=_user_path(args.report), work_dir=_user_path(args.work_dir),
                             shared_shader_root=_user_path(args.shared_shader_root),
                             variant_profile=getattr(args, 'variant_profile', 'standard'),
                             workspace=getattr(args, 'workspace', None),
                             run_id=getattr(args, 'run_id', 'init_config'),
                             forbidden_tokens=_forbidden_token_args(args))
    except Exception as exc:
        return _report_failure('init-config', exc)
    payload = {'status': report.get('status'), 'output_config': report.get('output_config'),
               'report': report.get('report_path'), 'human_decisions': len(report.get('human_decisions', [])),
               'human_choice_fields': len(report.get('human_choices', [])),
               'draft_ready': report.get('draft_ready'),
               'forbidden_tokens_review': report.get('forbidden_tokens_review', {}).get('tokens', []),
               'independent_verification': report.get('independent_verification', {}).get('status'),
               'config_schema_validation': report.get('config_schema_validation')}
    if report.get('variant_profile') == 'hq-only':
        payload['variant_profile'] = 'hq-only'
        payload['variant_profile_label'] = 'HQ_ONLY'
    print(json.dumps(payload, indent=2))
    return 0

def cmd_shared_init(args):
    try:
        from character_pipeline.shared.shared_project import init_shared_project
        rep = init_shared_project(_user_path(args.project) if args.project else None, workspace=args.workspace)
    except Exception as exc:
        return _report_failure('shared-init', exc)
    _print_json(rep)
    return 0


def cmd_shared_sync(args, plan=False):
    try:
        from character_pipeline.shared.shared_project import shared_sync
        rep = shared_sync(_user_path(args.project) if args.project else None, _user_path(args.config),
                          work_dir=_user_path(args.work_dir),
                          plan=plan, reuse_work_dir=not getattr(args, 'no_reuse_work_dir', False),
                          workspace=args.workspace,
                          run_id=getattr(args, 'run_id', None) or ('shared_plan' if plan else 'shared_sync'))
    except Exception as exc:
        return _report_failure('shared-plan' if plan else 'shared-sync', exc)
    _print_json(rep)
    return 0


def cmd_shared_remove(args):
    try:
        from character_pipeline.shared.shared_project import shared_remove
        rep = shared_remove(_user_path(args.project) if args.project else None, args.costume, workspace=args.workspace)
    except Exception as exc:
        return _report_failure('shared-remove', exc)
    _print_json(rep)
    return 0


def cmd_shared_validate(args):
    try:
        from character_pipeline.shared.shared_project import shared_validate
        rep = shared_validate(_user_path(args.project) if args.project else None, costume_id=args.costume, workspace=args.workspace)
    except Exception as exc:
        return _report_failure('shared-validate', exc)
    _print_json(rep)
    return 0 if rep.get('status') == 'PASSED' else 1


def cmd_shared_upgrade(args):
    try:
        from character_pipeline.shared.shared_project import shared_upgrade
        rep = shared_upgrade(_user_path(args.project) if args.project else None, action=args.action, backup_id=args.backup,
                             templates_root=_user_path(args.templates_dir), workspace=args.workspace)
    except Exception as exc:
        return _report_failure('shared-upgrade', exc)
    _print_json(rep)
    return 0 if rep.get('status') in ('PASSED', 'PLAN') else 1


def cmd_shared_prefab_migrate(args):
    try:
        from character_pipeline.shared.shared_project import shared_prefab_migrate
        rep = shared_prefab_migrate(
            _user_path(args.project) if args.project else None,
            action=args.action,
            unity=_user_path(args.unity) if getattr(args, 'unity', None) else None,
            timeout=getattr(args, 'timeout', 1800),
            workspace=args.workspace,
        )
    except Exception as exc:
        return _report_failure('shared-prefab-migrate', exc)
    _print_json(rep)
    return 0 if rep.get('status') in ('PASSED', 'PLAN') else 1


def cmd_shared_avatar_setup(args):
    try:
        from character_pipeline.shared.shared_project import shared_avatar_setup
        rep = shared_avatar_setup(
            _user_path(args.project) if args.project else None,
            action=args.action,
            unity=_user_path(args.unity) if getattr(args, 'unity', None) else None,
            timeout=getattr(args, 'timeout', 1800),
            force=bool(getattr(args, 'force', False)),
            workspace=args.workspace,
        )
    except Exception as exc:
        return _report_failure('shared-avatar-setup', exc)
    _print_json(rep)
    return 0 if rep.get('status') in ('PASSED', 'PLAN') else 1


def _rel_display(path):
    p = Path(path)
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(p)


def _log_add_error(entry):
    """Emit a per-source add failure immediately (do not defer to the final report)."""
    source = entry.get('source') or '<unknown>'
    status = entry.get('status') or 'FAILED'
    message = entry.get('error')
    if not message:
        blockers = entry.get('blockers') or []
        parts = []
        for blocker in blockers:
            if isinstance(blocker, dict):
                parts.append(str(blocker.get('code') or blocker.get('path') or blocker.get('detail') or blocker))
            else:
                parts.append(str(blocker))
        message = '; '.join(parts) or status
    print(f'[{source}] {status} add: {message}', file=sys.stderr, flush=True)


def _add_batch_entry(source_path, rep):
    entry = {
        'source': rep.get('source', _rel_display(source_path)),
        'status': rep.get('status'),
        'operation': rep.get('operation', 'add'),
    }
    for key in ('mode', 'dry_run', 'costume_id', 'profile', 'approved_config_path',
                'config_out_path', 'reused_approved_config', 'report_path', 'export_folder',
                'error', 'blockers', 'warnings', 'no_writes_performed'):
        if key in rep:
            entry[key] = rep[key]
    return entry


def _resolve_add_sources(raw_sources, recursive):
    """Expand add source arguments in deterministic order.

    Non-recursive mode preserves exact input paths so existing single-source
    validation/errors remain unchanged. Recursive mode treats the first
    directory containing direct .unity3d bundles as a costume source and does
    not descend into it (nested bundles remain ambiguous for detect_profile).
    """
    entries = []
    seen = set()
    for raw_source in raw_sources:
        path = _user_path(raw_source)
        if not recursive:
            key = str(path)
            if key in seen:
                continue
            seen.add(key)
            entries.append(('source', path))
            continue
        if not path.exists():
            entries.append(('failure', {
                'source': _rel_display(path), 'status': 'FAILED', 'operation': 'add',
                'error': f'recursive source directory does not exist: {path}',
            }))
            continue
        if not path.is_dir():
            entries.append(('failure', {
                'source': _rel_display(path), 'status': 'FAILED', 'operation': 'add',
                'error': f'recursive source is not a directory: {path}',
            }))
            continue
        found = []
        for dirpath, dirnames, filenames in os.walk(path, topdown=True, followlinks=False):
            here = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if not d.startswith('.'))
            if any(Path(name).suffix.lower() == '.unity3d' for name in filenames):
                found.append(here)
                dirnames[:] = []
        if not found:
            entries.append(('failure', {
                'source': _rel_display(path), 'status': 'FAILED', 'operation': 'add',
                'error': f'no .unity3d source bundles found recursively under {path}',
            }))
            continue
        for source_path in sorted(found, key=lambda p: p.as_posix()):
            key = str(source_path)
            if key in seen:
                continue
            seen.add(key)
            entries.append(('source', source_path))
    return entries


def cmd_add(args):
    command = getattr(args, 'command', 'add')
    raw_sources = list(getattr(args, 'sources', None) or []) + list(getattr(args, 'sources_option', None) or [])
    if not raw_sources:
        exc = CliUsageError('at least one source is required')
        return _report_failure(command, exc)
    recursive = bool(getattr(args, 'recursive', False))
    yes = bool(getattr(args, 'yes', False) or recursive)
    batch_mode = recursive or len(raw_sources) > 1
    try:
        from character_pipeline.add.costume import add_costume, M15Error
    except Exception as exc:
        return _report_failure(command, exc)
    if not batch_mode:
        try:
            rep = add_costume(
                _user_path(raw_sources[0]),
                project=_user_path(args.project), export_to=_user_path(args.export_to),
                enable_base=args.enable_base, dry_run=args.dry_run,
                overwrite=args.overwrite, yes=yes,
                approve_inferred_bindings=args.approve_inferred_binding,
                allow_urp_hdrp=args.allow_urp_hdrp,
                approve_shader_upgrade=args.approve_shared_shader_upgrade,
                work_dir=_user_path(getattr(args, 'work_dir', None)),
                config_out=_user_path(getattr(args, 'config_out', None)),
                report_out=_user_path(getattr(args, 'report_out', None)),
                workspace=args.workspace, run_id=getattr(args, 'run_id', None),
                forbidden_tokens=_forbidden_token_args(args),
            )
        except Exception as exc:
            return _report_failure(command, exc)
        _print_json(rep)
        if rep.get('status') == 'BLOCKED':
            return 2
        return 0 if rep.get('status') in ('PASSED', 'PLAN') else 1
    if any(getattr(args, name, None) is not None for name in ('work_dir', 'config_out', 'report_out')):
        exc = CliUsageError('--work-dir, --config-out and --report-out require a single explicit source')
        return _report_failure(command, exc)
    try:
        forbidden_tokens = _forbidden_token_args(args)
    except Exception as exc:
        return _report_failure(command, exc)
    project = _user_path(args.project)
    export_to = _user_path(args.export_to)
    if project is not None and export_to is not None:
        exc = CliUsageError('specify only one of --project or --export-to')
        return _report_failure(command, exc)
    ws = workspace_root(args.workspace)
    mode = 'export' if export_to is not None else 'shared'
    target = export_to if export_to is not None else (
        project if project is not None else ws / 'projects' / 'shared_unity_project')
    results = []
    for kind, value in _resolve_add_sources(raw_sources, recursive):
        if kind == 'failure':
            _log_add_error(value)
            results.append(value)
            continue
        source_path = value
        try:
            rep = add_costume(
                source_path,
                project=project, export_to=export_to,
                enable_base=args.enable_base, dry_run=args.dry_run,
                overwrite=args.overwrite, yes=yes,
                approve_inferred_bindings=args.approve_inferred_binding,
                allow_urp_hdrp=args.allow_urp_hdrp,
                approve_shader_upgrade=args.approve_shared_shader_upgrade,
                workspace=args.workspace, run_id=getattr(args, 'run_id', None),
                forbidden_tokens=forbidden_tokens,
            )
            entry = _add_batch_entry(source_path, rep)
            if entry.get('status') not in ('PASSED', 'PLAN'):
                _log_add_error(entry)
            results.append(entry)
        except M15Error as exc:
            entry = {
                'source': _rel_display(source_path), 'status': 'FAILED', 'operation': 'add',
                'error': str(exc), 'blockers': exc.blockers, 'details': exc.details,
            }
            _log_add_error(entry)
            results.append(entry)
        except Exception as exc:
            entry = {
                'source': _rel_display(source_path), 'status': 'FAILED', 'operation': 'add',
                'error': str(exc),
            }
            _log_add_error(entry)
            results.append(entry)
    success_statuses = ('PASSED', 'PLAN')
    batch_status = 'PASSED' if results and all(r.get('status') in success_statuses for r in results) else 'FAILED'
    summary = {
        'schema_version': 1,
        'operation': 'add',
        'batch_status': batch_status,
        'dry_run': bool(args.dry_run),
        'recursive': recursive,
        'mode': mode,
        'target': _rel_display(target),
        'no_writes_performed': bool(args.dry_run),
        'runs': results,
    }
    if not args.dry_run:
        summary_path = ws / 'runs' / 'add_batch_summary.json'
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary['summary_path'] = _rel_display(summary_path)
        write_json(summary_path, summary)
    else:
        summary['summary_path'] = None
    print(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if batch_status == 'PASSED' else 1

def cmd_cache_info(args):
    try:
        from character_pipeline.ops.cache_ops import cache_info
        report = cache_info(workspace=getattr(args, 'workspace', None))
    except Exception as exc:
        return _report_failure('cache-info', exc)
    _print_json(report)
    return 0


def cmd_cache_prune(args):
    try:
        from character_pipeline.ops.cache_ops import cache_prune
        report = cache_prune(workspace=getattr(args, 'workspace', None),
                             apply=bool(getattr(args, 'apply', False)),
                             costume_id=getattr(args, 'costume', None),
                             run_id=getattr(args, 'run_id', None))
    except Exception as exc:
        return _report_failure('cache-prune', exc)
    _print_json(report)
    return 0


def cmd_doctor(args):
    try:
        from character_pipeline.ops.doctor import run_doctor, format_doctor_report
        report = run_doctor(config_path=args.config, source=args.source)
    except Exception as exc:
        return _report_failure('doctor', exc)
    if getattr(args, 'json', False):
        _print_json(report)
    else:
        print(format_doctor_report(report))
    return 0 if report.get('ok') else 1


def _add_workspace_option(sp):
    sp.add_argument('--workspace', default=argparse.SUPPRESS, help=WORKSPACE_HELP)


def _forbidden_token_args(args):
    values = list(getattr(args, 'forbidden_token', None) or [])
    if getattr(args, 'no_forbidden_tokens', False):
        if values:
            raise CliUsageError('use either --forbidden-token or --no-forbidden-tokens, not both')
        return []
    # Forbidden tokens are optional; the default is an empty list.
    return values


def _add_costume_parser(sp, *, include_single_output_options):
    sp.add_argument('sources', nargs='*', metavar='SOURCE',
                    help='costume source directory(ies) containing exact standard or HQ-only AssetBundles')
    sp.add_argument('--sources', dest='sources_option', nargs='+', default=[], metavar='SOURCE',
                    help='one or more costume source directories (identical to positional SOURCE arguments)')
    sp.add_argument('--recursive', action='store_true',
                    help='recursively discover costume source directories containing .unity3d bundles under each SOURCE (implies --yes)')
    g = sp.add_mutually_exclusive_group(required=False)
    g.add_argument('--project', help='shared project target (default: <workspace>/projects/shared_unity_project)')
    g.add_argument('--export-to', help='export Unity asset folder into this existing Unity project instead of syncing')
    _add_workspace_option(sp)
    sp.add_argument('--run-id', help='per-costume workspace run id (default: add_shared / add_export)')
    sp.add_argument('--enable-base', action='store_true', help='opt in to Base variant for standard source packages')
    sp.add_argument('--dry-run', action='store_true', help='read-only plan for every source; no prompts and no target/config/summary writes')
    sp.add_argument('--overwrite', action='store_true', help='allow replacing existing same-costume target folder(s)')
    sp.add_argument('--yes', '-y', action='store_true', help='confirm general add decisions non-interactively (implied by --recursive; does not approve inferred bindings)')
    sp.add_argument('--approve-inferred-binding', action='append', default=[], metavar='MATERIAL.PROPERTY=TEXTURE',
                    help='explicit separate approval for an inferred texture binding (repeatable)')
    sp.add_argument('--allow-urp-hdrp', action='store_true', help='explicit override allowing export/sync into URP/HDRP/unknown SRP target with Built-in shaders')
    sp.add_argument('--approve-shared-shader-upgrade', action='store_true',
                    help='approve upgrading differing shared export shader files and validating all exported costumes')
    sp.add_argument('--forbidden-token', action='append', default=[], metavar='TOKEN',
                    help='optional explicit forbidden token for generated config(s) (repeatable; default: none)')
    sp.add_argument('--no-forbidden-tokens', action='store_true',
                    help='use an empty forbidden-token list for generated config(s) (default; kept for compatibility)')
    if include_single_output_options:
        sp.add_argument('--work-dir', help='isolated per-costume work directory (single explicit source only)')
        sp.add_argument('--config-out', help='approved config path (single explicit source only)')
        sp.add_argument('--report-out', help='optional JSON report output path outside target project (single explicit source only)')
    return sp


_MANUAL_COMMAND_NAMES = frozenset({
    'discover', 'plan', 'batch', 'validate', 'init-config', 'run',
    'shared-init', 'shared-sync', 'shared-plan', 'shared-remove',
    'shared-validate', 'shared-upgrade', 'shared-prefab-migrate',
    'shared-avatar-setup',
})


def _add_global_passthrough_options(parser):
    parser.add_argument('--defaults', metavar='PATH', default=argparse.SUPPRESS,
                        help='partial defaults override JSON (same as global --defaults)')
    parser.add_argument('--json-errors', action='store_true', default=argparse.SUPPRESS,
                        help='on failure print one JSON error object to stdout and keep stderr quiet')
    opts = {opt for action in parser._actions for opt in action.option_strings}
    if '--workspace' not in opts:
        parser.add_argument('--workspace', default=argparse.SUPPRESS, help=WORKSPACE_HELP)


def _add_manual_commands(sub):
    sp = sub.add_parser('discover', help='discover source bundles and print inventory (read-only)')
    sp.add_argument('source'); sp.set_defaults(func=cmd_discover)
    sp = sub.add_parser('plan', help='validate config(s) and print dry-run plan without writing outputs')
    sp.add_argument('--config', action='append', required=True)
    sp.set_defaults(func=cmd_plan)
    sp = sub.add_parser('batch', help='run multiple configs; one failure does not stop others')
    sp.add_argument('--configs', nargs='+', required=True); sp.add_argument('--output-root', help='explicit output root (default: <workspace>/runs)')
    _add_workspace_option(sp)
    sp.add_argument('--overwrite', action='store_true'); sp.add_argument('--resume', action='store_true')
    sp.set_defaults(func=cmd_batch)
    sp = sub.add_parser('validate', help='run validation on existing output directory')
    sp.add_argument('--config', required=True); sp.add_argument('--output')
    _add_workspace_option(sp); sp.add_argument('--run-id')
    sp.set_defaults(func=cmd_validate)
    sp = sub.add_parser('init-config', help='draft a costume configuration from source bundles (read-only on source)')
    sp.add_argument('--source', required=True, help='costume source directory containing .unity3d bundles')
    sp.add_argument('--output', help='new draft config JSON path (default: <workspace>/configs/<costume>/draft.json)')
    _add_workspace_option(sp); sp.add_argument('--run-id')
    sp.add_argument('--report', help='new provenance/report JSON path (default: <output stem>.report.json)')
    sp.add_argument('--work-dir', help='optional new/empty work directory for extraction/dump evidence')
    sp.add_argument('--shared-shader-root', default=None, help='shared shader library root (default: source.shared_shader_root from defaults override/user config, falling back to <repo>/shaders)')
    sp.add_argument('--variant-profile', choices=['standard', 'hq-only'], default='standard',
                    help='source variant template profile: standard (Base+HQ 11-bundle template) or explicit hq-only (9-bundle HQ-only package; no Base coverage)')
    sp.add_argument('--forbidden-token', action='append', default=[], metavar='TOKEN',
                    help='optional explicit forbidden token for the generated config (repeatable; default: none)')
    sp.add_argument('--no-forbidden-tokens', action='store_true',
                    help='use an empty forbidden-token list (default; kept for compatibility)')
    sp.set_defaults(func=cmd_init_config)
    sp = sub.add_parser('run', help='run pipeline for one config')
    sp.add_argument('--config', required=True); sp.add_argument('--output', help='explicit output run directory (default: <workspace>/runs/<costume>/<run_id>)')
    sp.add_argument('--run-id'); _add_workspace_option(sp)
    sp.add_argument('--from', dest='from_stage', choices=STAGE_ORDER); sp.add_argument('--to', dest='to_stage', choices=STAGE_ORDER)
    sp.add_argument('--scheduler', choices=['linear', 'dag'], default='linear',
                    help='stage scheduler: linear (default, fail-fast) or dag (dependency-based parallel workers)')
    sp.add_argument('--workers', type=int, default=None, help='max parallel stages for --scheduler=dag (default: 2)')
    sp.add_argument('--overwrite', action='store_true'); sp.add_argument('--resume', action='store_true')
    sp.set_defaults(func=cmd_run)
    sp = sub.add_parser('shared-init', help='initialize one shared Unity project for multiple costumes')
    sp.add_argument('--project')
    _add_workspace_option(sp)
    sp.set_defaults(func=cmd_shared_init)
    sp = sub.add_parser('shared-sync', help='install/update one costume in a shared Unity project')
    sp.add_argument('--project'); sp.add_argument('--config', required=True)
    _add_workspace_option(sp); sp.add_argument('--run-id')
    sp.add_argument('--work-dir', help='isolated cache work directory (default under workspace/cache)')
    sp.add_argument('--no-reuse-work-dir', action='store_true', help='rerun source stages even if work cache matches')
    sp.set_defaults(func=lambda args: cmd_shared_sync(args, plan=False))
    sp = sub.add_parser('shared-plan', help='plan one costume shared-project sync without writing')
    sp.add_argument('--project'); sp.add_argument('--config', required=True)
    _add_workspace_option(sp); sp.add_argument('--run-id')
    sp.add_argument('--work-dir', help='isolated cache work directory')
    sp.add_argument('--no-reuse-work-dir', action='store_true')
    sp.set_defaults(func=lambda args: cmd_shared_sync(args, plan=True))
    sp = sub.add_parser('shared-remove', help='remove one costume from a shared Unity project')
    sp.add_argument('--project'); _add_workspace_option(sp); sp.add_argument('--costume', required=True)
    sp.set_defaults(func=cmd_shared_remove)
    sp = sub.add_parser('shared-validate', help='validate shared project and all installed costumes')
    sp.add_argument('--project'); _add_workspace_option(sp); sp.add_argument('--costume')
    sp.set_defaults(func=cmd_shared_validate)
    sp = sub.add_parser('shared-upgrade', help='plan/apply/rollback shared code and shader payload upgrades')
    sp.add_argument('--project'); _add_workspace_option(sp)
    g = sp.add_mutually_exclusive_group()
    g.add_argument('--plan', dest='action', action='store_const', const='plan')
    g.add_argument('--apply', dest='action', action='store_const', const='apply')
    g.add_argument('--rollback', metavar='BACKUP_ID', help='restore a previous shared-upgrade backup')
    sp.set_defaults(action='plan')
    sp.add_argument('--templates-dir', help='internal: alternate shared templates root for upgrade planning/testing')
    def _upgrade_action(args):
        if args.rollback:
            args.action = 'rollback'
            args.backup = args.rollback
        else:
            args.backup = None
        return cmd_shared_upgrade(args)
    sp.set_defaults(func=_upgrade_action)
    sp = sub.add_parser('shared-prefab-migrate', help='plan or explicitly run Unity-owned shared prefab rebuild/migration')
    sp.add_argument('--project'); _add_workspace_option(sp)
    g = sp.add_mutually_exclusive_group()
    g.add_argument('--plan', dest='action', action='store_const', const='plan')
    g.add_argument('--apply', dest='action', action='store_const', const='apply')
    sp.set_defaults(action='plan')
    sp.add_argument('--unity', help='Unity Editor executable override for --apply (default: tools.unity_executable from config)')
    sp.add_argument('--timeout', type=int, default=1800)
    sp.set_defaults(func=cmd_shared_prefab_migrate)
    sp = sub.add_parser('shared-avatar-setup', help='plan or run Unity Avatar Setup (Humanoid + VRChat descriptor) for shared costumes')
    sp.add_argument('--project'); _add_workspace_option(sp)
    g = sp.add_mutually_exclusive_group()
    g.add_argument('--plan', dest='action', action='store_const', const='plan')
    g.add_argument('--apply', dest='action', action='store_const', const='apply')
    sp.set_defaults(action='plan')
    sp.add_argument('--unity', help='Unity Editor executable override for --apply (default: tools.unity_executable from config)')
    sp.add_argument('--force', action='store_true', help='re-run Unity Avatar Setup even when already marked configured')
    sp.add_argument('--timeout', type=int, default=1800)
    sp.set_defaults(func=cmd_shared_avatar_setup)


def build_parser():
    p = argparse.ArgumentParser(
        prog='character_pipeline', description='Character Integration Automation CLI',
        epilog='Exit codes: 0 success, 1 pipeline/validation failure, 2 CLI/config/usage error. '
               'Global options --defaults PATH, --json-errors and --workspace PATH may appear before or after the subcommand. '
               'Secondary/manual commands live under the "manual" subcommand; legacy direct command names are also accepted.')
    p.add_argument('--version', action='version', version='character_pipeline 1.0.0')
    p.add_argument('--defaults', metavar='PATH',
                   help='partial defaults override JSON (deep-merged over packaged defaults; relative paths resolve against this file)')
    p.add_argument('--json-errors', action='store_true',
                   help='on failure print one JSON error object to stdout and keep stderr quiet')
    p.add_argument('--workspace', metavar='PATH', help=WORKSPACE_HELP)
    sub = p.add_subparsers(dest='command', required=True)
    # Main commands.
    sp = sub.add_parser('add', help='one-step add one or more costumes: detect profile, draft config, confirm, sync or export')
    _add_costume_parser(sp, include_single_output_options=True)
    sp.set_defaults(func=cmd_add)
    sp = sub.add_parser('doctor', help='read-only environment, tool, template, and source diagnostics')
    sp.add_argument('--config', help='optional config JSON to validate and use for source/tool resolution')
    sp.add_argument('--source', help='optional costume source directory to inspect')
    sp.add_argument('--json', action='store_true', help='print structured JSON report')
    sp.set_defaults(func=cmd_doctor)
    sp = sub.add_parser('cache-info', help='report workspace cache entries and apparent/allocated sizes (read-only)')
    _add_workspace_option(sp)
    sp.set_defaults(func=cmd_cache_info)
    sp = sub.add_parser('cache-prune', help='dry-run or explicitly delete regenerable workspace cache entries')
    _add_workspace_option(sp)
    prune_mode = sp.add_mutually_exclusive_group()
    prune_mode.add_argument('--dry-run', action='store_true', help='report candidates without deleting (default)')
    prune_mode.add_argument('--apply', action='store_true', help='actually delete selected cache entries')
    sp.add_argument('--costume', help='limit pruning to one costume id')
    sp.add_argument('--run-id', help='limit pruning to one run id')
    sp.set_defaults(func=cmd_cache_prune)
    manual = sub.add_parser('manual', help='secondary/manual commands: discover, plan, batch, validate, init-config, run, shared-*')
    manual_sub = manual.add_subparsers(dest='command', required=True, title='manual commands')
    _add_manual_commands(manual_sub)
    # Allow global --defaults / --json-errors / --workspace options after subcommands too.
    _add_global_passthrough_options(manual)
    for child in manual_sub.choices.values():
        _add_global_passthrough_options(child)
    for name, child in sub.choices.items():
        if name == 'manual':
            continue
        _add_global_passthrough_options(child)
    return p


def _normalize_legacy_argv(argv):
    """Map legacy top-level secondary commands to ``manual <command>``."""
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ('--defaults', '--workspace'):
            i += 2
            continue
        if tok.startswith('--defaults=') or tok.startswith('--workspace='):
            i += 1
            continue
        if tok == '--json-errors':
            i += 1
            continue
        if tok in ('-h', '--help', '--version'):
            return list(argv)
        if not tok.startswith('-') and tok in _MANUAL_COMMAND_NAMES:
            return list(argv[:i]) + ['manual'] + list(argv[i:])
        return list(argv)
    return list(argv)

def main(argv=None):
    global _JSON_ERRORS
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = _normalize_legacy_argv(argv)
    p = build_parser(); args = p.parse_args(argv)
    override = getattr(args, 'defaults', None)
    previous = os.environ.get(DEFAULTS_ENV)
    previous_json_errors = _JSON_ERRORS
    _JSON_ERRORS = bool(getattr(args, 'json_errors', False))
    if override:
        os.environ[DEFAULTS_ENV] = str(_user_path(override))
    try:
        try:
            return args.func(args)
        except Exception as exc:
            return _report_failure(getattr(args, 'command', 'character_pipeline'), exc)
    finally:
        _JSON_ERRORS = previous_json_errors
        if override:
            if previous is None:
                os.environ.pop(DEFAULTS_ENV, None)
            else:
                os.environ[DEFAULTS_ENV] = previous
