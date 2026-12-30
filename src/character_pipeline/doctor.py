"""Read-only Windows/Unix environment diagnostics for the character pipeline CLI."""
from __future__ import annotations

import os
import platform
import re
import subprocess
import sys
from pathlib import Path

from . import config
from .config import ConfigValidationError, load_config, load_defaults, defaults_override_path
from .util import ROOT, templates_root, resolve_config_path, resolve_user_path

DOTNET_RUNTIME_RE = re.compile(r'Microsoft\.NETCore\.App\s+(\d+)\.(\d+)\.(\d+)')


def _check_python() -> dict:
    version = platform.python_version()
    return {
        'version': version,
        'executable': sys.executable,
        'ok': sys.version_info >= (3, 11),
        'detail': f'Python {version} (requires >= 3.11)',
    }


def _runtime_output(executable: Path, args: list[str], timeout: int = 20) -> dict:
    try:
        cp = subprocess.run([str(executable)] + args, capture_output=True, text=True,
                            timeout=timeout, check=False)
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
        return result
    run = _runtime_output(executable, ['--list-runtimes'])
    result['commands']['list_runtimes'] = run
    if run['returncode'] != 0:
        result['detail'] = f'dotnet --list-runtimes failed: {run["error"] or run["stderr"] or run["stdout"]}'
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
    return result


def _check_tool(configured: str, cfg: dict, *, run_version: bool = False) -> dict:
    resolved = resolve_config_path(configured, config_path=cfg.get('_path'), legacy_root=ROOT)
    result = {'configured': configured, 'resolved': str(resolved), 'exists': resolved.is_file(),
              'commands': {}, 'ok': resolved.is_file()}
    if resolved.is_file():
        result['detail'] = str(resolved)
        if run_version:
            run = _runtime_output(resolved, ['--version'], timeout=30)
            result['commands']['version'] = run
            first_line = next((ln.strip() for ln in run['stdout'].splitlines() if ln.strip()), '')
            result['version'] = first_line
            result['ok'] = run['returncode'] == 0
            result['detail'] = first_line or (run['error'] or run['stderr'] or str(resolved))
    else:
        result['detail'] = f'missing: {resolved}'
    return result


def _check_source_root(value, cfg: dict, label: str) -> dict:
    resolved = resolve_config_path(value, config_path=cfg.get('_path'), legacy_root=ROOT)
    result = {'configured': value, 'root': str(resolved), 'exists': resolved.is_dir(),
              'bundle_count': 0, 'ok': False}
    if not resolved.is_dir():
        result['detail'] = f'missing directory: {resolved}'
        return result
    bundles = sorted(p.name for p in resolved.rglob('*.unity3d'))
    result['bundle_count'] = len(bundles)
    result['ok'] = bool(bundles)
    result['detail'] = f'{resolved} ({len(bundles)} .unity3d bundles)'
    if not bundles:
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
    report = {
        'schema_version': 1,
        'python': _check_python(),
        'platform': {'os_name': os.name, 'system': platform.system(),
                     'release': platform.release(), 'machine': platform.machine(),
                     'ok': True, 'detail': f'{platform.system()} {platform.release()} ({platform.machine()})'},
        'templates': _check_templates(),
    }
    cfg = None
    loaded_defaults = None
    defaults_error = None
    try:
        loaded_defaults = load_defaults()
        override = defaults_override_path()
        report['defaults'] = {'builtin': str(config.DEFAULTS_PATH),
                              'override': str(override) if override else None,
                              'ok': True, 'detail': str(override) if override else 'packaged defaults.json'}
    except Exception as exc:
        defaults_error = exc
        report['defaults'] = {'builtin': str(config.DEFAULTS_PATH), 'override': None,
                              'ok': False, 'detail': str(exc)}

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
        for key in ('shared_shader_root', 'source_root', 'assetstudio', 'dotnet', 'blender'):
            report[key] = {'ok': False, 'detail': error_text}
        report['config'] = config_check
        report['checks'] = _flatten_checks(report)
        report['ok'] = False
        report['status'] = 'FAILED'
        return report

    source_cfg = effective.get('source') or {}
    shared = _check_source_root(source_cfg.get('shared_shader_root', 'shaders'), effective, 'shared_shader_root')
    report['shared_shader_root'] = shared
    source_value = None
    if cfg is not None:
        source_value = source_cfg.get('source_root')
    elif source is not None:
        source_value = str(resolve_user_path(source))
    if source_value:
        report['source_root'] = _check_source_root(source_value, effective, 'source_root')
    else:
        report['source_root'] = {'configured': None, 'ok': None, 'skipped': True,
                                 'detail': 'not configured (pass --config or --source)'}

    tools = effective.get('tools') or {}
    blender_cfg = effective.get('blender') or {}
    report['assetstudio'] = _check_tool(tools.get('assetstudio_executable', ''), effective)
    report['dotnet'] = _check_dotnet(effective)
    report['blender'] = _check_tool(blender_cfg.get('primary_executable', ''), effective,
                                    run_version=True)
    report['config'] = config_check
    report['checks'] = _flatten_checks(report)
    report['ok'] = all(c['ok'] for c in report['checks'] if c.get('ok') is not None)
    report['status'] = 'PASSED' if report['ok'] else 'FAILED'
    return report


def _flatten_checks(report: dict) -> list[dict]:
    keys = ('python', 'platform', 'defaults', 'templates', 'shared_shader_root',
            'source_root', 'assetstudio', 'dotnet', 'blender')
    checks = []
    for key in keys:
        item = report.get(key)
        if not isinstance(item, dict):
            continue
        checks.append({'name': key, 'ok': item.get('ok'),
                       'skipped': bool(item.get('skipped')),
                       'detail': item.get('detail', '')})
    if report.get('config') is not None:
        checks.append({'name': 'config', 'ok': report['config'].get('ok'),
                       'skipped': False, 'detail': report['config'].get('detail', '')})
    return checks


def format_doctor_report(report: dict) -> str:
    lines = ['Character Pipeline Doctor']
    for check in report.get('checks') or []:
        if check.get('skipped') or check.get('ok') is None:
            mark = 'SKIP'
        else:
            mark = 'OK' if check.get('ok') else 'FAIL'
        lines.append(f'[{mark}] {check["name"]}: {check.get("detail", "")}')
    lines.append(f'Status: {report.get("status", "FAILED")}')
    return '\n'.join(lines)
