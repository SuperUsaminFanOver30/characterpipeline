"""Read-only Windows/Unix environment diagnostics for the character pipeline CLI."""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from character_pipeline.configuration import config
from character_pipeline.configuration.config import ConfigValidationError, load_config, load_defaults, defaults_override_path
from character_pipeline.core.util import ROOT, templates_root, resolve_config_path, resolve_user_path

DOTNET_RUNTIME_RE = re.compile(r'Microsoft\.NETCore\.App\s+(\d+)\.(\d+)\.(\d+)')


def _check_python() -> dict:
    version = platform.python_version()
    return {
        'version': version,
        'executable': sys.executable,
        'ok': sys.version_info >= (3, 11),
        'detail': f'Python {version} (requires >= 3.11)',
    }


def _runtime_output(executable: Path, args: list[str], timeout: int = 20,
                    env: dict | None = None) -> dict:
    try:
        cp = subprocess.run([str(executable)] + args, capture_output=True, text=True,
                            timeout=timeout, check=False, env=env)
    except Exception as exc:
        return {'returncode': None, 'stdout': '', 'stderr': f'{type(exc).__name__}: {exc}',
                'error': f'{type(exc).__name__}: {exc}'}
    return {'returncode': cp.returncode, 'stdout': cp.stdout.strip(),
            'stderr': cp.stderr.strip(), 'error': None}


def _check_dotnet(cfg: dict) -> dict:
    raw = cfg['tools']['dotnet_root']
    root = resolve_config_path(raw, config_path=cfg.get('_path'), legacy_root=ROOT)
    executable = root / ('dotnet.exe' if config.IS_WINDOWS else 'dotnet')
    result = {'configured': raw, 'root': str(root), 'executable': str(executable),
              'exists': executable.is_file(), 'runtime_versions': [], 'runtime_10_ok': False,
              'commands': {}, 'ok': False}
    if not root.is_dir() or not executable.is_file():
        result['detail'] = f'missing dotnet executable: {executable}'
        result['hint'] = ('Install the .NET 10 runtime (Microsoft.NETCore.App 10.x) from '
                          'https://dotnet.microsoft.com/download/dotnet/10.0 and point '
                          f'tools.dotnet_root at the directory containing dotnet.exe/dotnet ({root}).')
        return result
    run = _runtime_output(executable, ['--list-runtimes'])
    result['commands']['list_runtimes'] = run
    if run['returncode'] != 0:
        result['detail'] = f'dotnet --list-runtimes failed: {run["error"] or run["stderr"] or run["stdout"]}'
        result['hint'] = 'Ensure tools.dotnet_root points at a working .NET 10 installation.'
        return result
    versions = []
    for line in run['stdout'].splitlines():
        match = DOTNET_RUNTIME_RE.search(line)
        if match:
            versions.append('.'.join(match.groups()))
    result['runtime_versions'] = sorted(set(versions))
    result['runtime_10_ok'] = any(int(v.split('.')[0]) >= 10 for v in versions)
    result['ok'] = result['runtime_10_ok']
    if result['ok']:
        result['detail'] = f'Microsoft.NETCore.App {", ".join(result["runtime_versions"])}'
    else:
        result['detail'] = ('Microsoft.NETCore.App 10.x runtime not found; install .NET 10 '
                            f'(reported: {", ".join(result["runtime_versions"]) or "none"})')
        result['hint'] = ('Install the .NET 10 runtime from '
                          'https://dotnet.microsoft.com/download/dotnet/10.0 (Microsoft.NETCore.App 10.x).')
    return result


def _check_tool(configured: str, cfg: dict, *, run_version: bool = False,
                run_help: bool = False, env: dict | None = None,
                hint: str = '') -> dict:
    if configured is None or not str(configured).strip():
        result = {'configured': configured, 'resolved': None, 'exists': False,
                  'commands': {}, 'ok': False, 'detail': 'not configured'}
        if hint:
            result['hint'] = hint
        return result
    resolved = resolve_config_path(configured, config_path=cfg.get('_path'), legacy_root=ROOT)
    result = {'configured': configured, 'resolved': str(resolved), 'exists': resolved.is_file(),
              'commands': {}, 'ok': resolved.is_file()}
    if resolved.is_file():
        result['detail'] = str(resolved)
        if run_help:
            run = _runtime_output(resolved, ['--help'], timeout=30, env=env)
            result['commands']['help'] = run
            first_line = next((ln.strip() for ln in run['stdout'].splitlines() if ln.strip()), '')
            result['ok'] = run['returncode'] == 0
            result['detail'] = (f'{resolved} ({first_line})' if result['ok']
                                else f'{resolved} failed --help: '
                                     f'{run["error"] or run["stderr"] or run["stdout"]}')
            if not result['ok']:
                result['hint'] = hint or f'Replace or reinstall the executable at {resolved}.'
        elif run_version:
            run = _runtime_output(resolved, ['--version'], timeout=30, env=env)
            result['commands']['version'] = run
            first_line = next((ln.strip() for ln in run['stdout'].splitlines() if ln.strip()), '')
            result['version'] = first_line
            result['ok'] = run['returncode'] == 0
            result['detail'] = first_line or (run['error'] or run['stderr'] or str(resolved))
            if not result['ok']:
                result['hint'] = hint or f'Replace or reinstall the executable at {resolved}.'
    else:
        result['detail'] = f'missing: {resolved}'
        if hint:
            result['hint'] = hint
    return result


def _check_unity(cfg: dict) -> dict:
    tools = cfg.get('tools') or {}
    target = (cfg.get('unity') or {}).get('target_version') or ''
    configured = tools.get('unity_executable', '')
    hint = (
        'Install Unity Editor'
        + (f' {target}' if target else '')
        + ' and set tools.unity_executable in a defaults override'
        ' (scripts/setup_windows.ps1 discovers typical Unity Hub/Editor install paths),'
        ' or pass --unity <path> to shared Unity commands.'
    )
    result = _check_tool(configured, cfg, hint=hint)
    result['target_version'] = target
    if not result.get('ok') and result.get('exists') is False and not result.get('hint'):
        result['hint'] = hint
    return result


def _check_source_root(value, cfg: dict, label: str, *,
                       allow_packaged_templates: bool = False) -> dict:
    resolved = resolve_config_path(value, config_path=cfg.get('_path'), legacy_root=ROOT)
    result = {'configured': value, 'root': str(resolved), 'exists': resolved.is_dir(),
              'bundle_count': 0, 'ok': False}
    if not resolved.is_dir():
        result['detail'] = f'missing directory: {resolved}'
        return result
    bundles = sorted(p.name for p in resolved.rglob('*.unity3d'))
    result['bundle_count'] = len(bundles)
    is_packaged_templates = False
    if allow_packaged_templates:
        try:
            is_packaged_templates = resolved.resolve() == (templates_root() / 'shaders').resolve()
        except OSError:
            is_packaged_templates = False
    result['ok'] = bool(bundles) or is_packaged_templates
    result['detail'] = f'{resolved} ({len(bundles)} .unity3d bundles)'
    if not bundles:
        if is_packaged_templates:
            result['detail'] = (f'{resolved} (packaged shader templates; self-contained reference, '
                                'no shared .unity3d shader bundles present)')
            result['template_only'] = True
        else:
            result['detail'] = f'no .unity3d bundles found under {resolved}'
    return result


def _check_templates() -> dict:
    root = templates_root()
    required = {
        'controller': root / 'shared/runtime/CharacterPrototypeController.cs',
        'shader_registry': root / 'shaders/shader_registry.json',
        'unity_project': root / 'unity_project/ProjectSettings/ProjectVersion.txt',
    }
    missing = [name for name, path in required.items() if not path.is_file()]
    result = {'root': str(root), 'files': {k: str(v) for k, v in required.items()},
              'missing': missing, 'ok': not missing}
    result['detail'] = f'{root}' if not missing else f'missing templates: {", ".join(missing)}'
    return result


def run_doctor(*, config_path=None, source=None) -> dict:
    templates_check = _check_templates()
    if not templates_check.get('ok'):
        templates_check['hint'] = ('Packaged runtime templates are missing; reinstall the package '
                                   '(python -m pip install .) or repair the checkout.')
    report = {
        'schema_version': 1,
        'python': _check_python(),
        'platform': {'os_name': os.name, 'system': platform.system(),
                     'release': platform.release(), 'machine': platform.machine(),
                     'ok': True, 'detail': f'{platform.system()} {platform.release()} ({platform.machine()})'},
        'templates': templates_check,
    }
    cfg = None
    loaded_defaults = None
    defaults_error = None
    try:
        loaded_defaults = load_defaults()
        override = defaults_override_path()
        report['defaults'] = {'builtin': str(config.DEFAULTS_PATH),
                              'override': str(override) if override else None,
                              'ok': True,
                              'detail': str(override) if override else 'packaged defaults.json (no user override)'}
    except Exception as exc:
        defaults_error = exc
        report['defaults'] = {'builtin': str(config.DEFAULTS_PATH), 'override': None,
                              'ok': False, 'detail': str(exc),
                              'hint': 'Fix the defaults override JSON (UTF-8, no BOM recommended) or pass --defaults PATH.'}

    config_check = None
    if config_path is not None:
        resolved_cfg = resolve_user_path(config_path)
        try:
            cfg = load_config(resolved_cfg)
            config_check = {'path': str(resolved_cfg), 'ok': True,
                            'run_name': cfg.get('run_name'),
                            'variant_profile': (cfg.get('source') or {}).get('variant_profile') or 'standard',
                            'detail': f'valid: {cfg.get("run_name")}'}
        except Exception as exc:
            config_check = {'path': str(resolved_cfg), 'ok': False, 'detail': str(exc)}

    effective = cfg if cfg is not None else loaded_defaults
    if effective is None:
        error_text = str(defaults_error or 'defaults unavailable')
        for key in ('shared_shader_root', 'source_root', 'assetstudio', 'dotnet', 'blender', 'unity_executable'):
            report[key] = {'ok': False, 'detail': error_text,
                           'hint': 'Fix the defaults override JSON and retry doctor.'}
        if isinstance(report.get('defaults'), dict):
            report['defaults']['hint'] = 'Fix the defaults override JSON and retry doctor.'
        report['config'] = config_check
        report['checks'] = _flatten_checks(report)
        report['ok'] = False
        report['status'] = 'FAILED'
        return report

    source_cfg = effective.get('source') or {}
    shared = _check_source_root(source_cfg.get('shared_shader_root', 'shaders'), effective, 'shared_shader_root', allow_packaged_templates=True)
    if not shared.get('ok'):
        shared['hint'] = (f'Place shared shader .unity3d bundles under {shared.get("root")} '
                          'or set source.shared_shader_root in a defaults override '
                          '(--defaults PATH / CHARACTER_PIPELINE_DEFAULTS).')
    report['shared_shader_root'] = shared
    source_value = None
    if cfg is not None:
        source_value = source_cfg.get('source_root')
    elif source is not None:
        source_value = str(resolve_user_path(source))
    if source_value:
        source_check = _check_source_root(source_value, effective, 'source_root')
        if not source_check.get('ok'):
            source_check['hint'] = (f'Check that {source_check.get("root")} exists and contains '
                                    'costume .unity3d bundles, or pass a different --config/--source.')
        report['source_root'] = source_check
    else:
        report['source_root'] = {'configured': None, 'ok': None, 'skipped': True, 'warning': True,
                                 'detail': 'not configured (pass --config or --source); source checks skipped'}

    tools = effective.get('tools') or {}
    blender_cfg = effective.get('blender') or {}
    dotnet_check = _check_dotnet(effective)
    report['dotnet'] = dotnet_check
    dotnet_root = dotnet_check.get('root')
    as_env = dict(os.environ)
    if dotnet_root:
        as_env['DOTNET_ROOT'] = str(dotnet_root)
    as_path = resolve_config_path(tools.get('assetstudio_executable', ''),
                                  config_path=effective.get('_path'), legacy_root=ROOT)
    report['assetstudio'] = _check_tool(
        tools.get('assetstudio_executable', ''), effective, run_help=True, env=as_env,
        hint=(f'Install AssetStudioModCLI v0.20.0 portable (AssetStudioModCLI.exe) at {as_path} '
              'or set tools.assetstudio_executable in a defaults override.'))
    blender_path = resolve_config_path(blender_cfg.get('primary_executable', ''),
                                       config_path=effective.get('_path'), legacy_root=ROOT)
    report['blender'] = _check_tool(
        blender_cfg.get('primary_executable', ''), effective, run_version=True,
        hint=(f'Download Blender 5.3.1 Windows x64 and place blender.exe at {blender_path}, '
              'or set blender.primary_executable in your defaults override.'))
    report['unity_executable'] = _check_unity(effective)
    if config_check is not None and not config_check.get('ok'):
        config_check['hint'] = 'Fix the config JSON or pass a different --config PATH.'
    report['config'] = config_check
    report['checks'] = _flatten_checks(report)
    report['ok'] = all(c['ok'] for c in report['checks'] if c.get('ok') is not None)
    report['status'] = 'PASSED' if report['ok'] else 'FAILED'
    return report


def _flatten_checks(report: dict) -> list[dict]:
    keys = ('python', 'platform', 'defaults', 'templates', 'shared_shader_root',
            'source_root', 'assetstudio', 'dotnet', 'blender', 'unity_executable')
    checks = []
    for key in keys:
        item = report.get(key)
        if not isinstance(item, dict):
            continue
        checks.append({'name': key, 'ok': item.get('ok'),
                       'skipped': bool(item.get('skipped')),
                       'warning': bool(item.get('warning')),
                       'detail': item.get('detail', ''),
                       'hint': item.get('hint')})
    if report.get('config') is not None:
        checks.append({'name': 'config', 'ok': report['config'].get('ok'),
                       'skipped': False, 'warning': False,
                       'detail': report['config'].get('detail', ''),
                       'hint': report['config'].get('hint')})
    return checks


def format_doctor_report(report: dict) -> str:
    lines = ['Character Pipeline Doctor']
    for check in report.get('checks') or []:
        if check.get('skipped') or check.get('ok') is None:
            mark = 'WARN' if check.get('warning') else 'SKIP'
        else:
            mark = 'OK' if check.get('ok') else 'FAIL'
        lines.append(f'[{mark}] {check["name"]}: {check.get("detail", "")}')
        if check.get('hint') and mark in ('FAIL', 'WARN'):
            lines.append(f'       hint: {check["hint"]}')
    lines.append('Defaults precedence: --defaults PATH > CHARACTER_PIPELINE_DEFAULTS > '
                 'platform user config (%APPDATA% on Windows, XDG on POSIX).')
    lines.append('Tip: --defaults and --json-errors may be placed before or after the subcommand.')
    lines.append(f'Status: {report.get("status", "FAILED")}')
    return '\n'.join(lines)
