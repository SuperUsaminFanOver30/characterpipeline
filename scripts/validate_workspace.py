#!/usr/bin/env python3
"""Read-only workspace validation for configs, shared project, and export project.

Replaces the historical M8_AUTOMATION-rooted delivery script. The default workspace
is the configured workspace root (``--workspace``, CHARACTER_PIPELINE_WORKSPACE, or
``<repo>/workspace``). Only discovered existing artifacts are validated; no files are
written.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE_DIR / 'src'))

from character_pipeline.configuration.config import find_unresolved_human_review, load_config
from character_pipeline.add import assets as E
from character_pipeline.shared.shared_project import validate_shared_project
from character_pipeline.core.util import resolve_user_path, workspace_root


def validate_workspace(workspace=None, *, shared_project=None, export_project=None) -> dict:
    ws = resolve_user_path(workspace) if workspace else workspace_root()
    result = {
        'schema_version': 1,
        'workspace': str(ws),
        'configs': {},
        'shared_project': {'status': 'NOT_FOUND'},
        'export_project': {'status': 'NOT_FOUND'},
    }
    config_root = ws / 'configs'
    if config_root.is_dir():
        for p in sorted(config_root.rglob('*.json')):
            if p.name == 'draft.json' or p.name.endswith('.report.json'):
                # init-config default draft/report artifacts are not approved configs.
                continue
            rel = p.relative_to(ws).as_posix()
            try:
                cfg = load_config(p)
                unresolved = find_unresolved_human_review(cfg)
                result['configs'][rel] = {
                    'status': 'NOT_READY' if unresolved else 'READY',
                    'run_name': cfg.get('run_name'),
                    'character': (cfg.get('character') or {}).get('slug'),
                    'costume': (cfg.get('costume') or {}).get('slug'),
                    'unresolved_human_review_fields': unresolved,
                }
            except Exception as exc:
                result['configs'][rel] = {'status': 'FAILED', 'error': str(exc)}

    shared_path = resolve_user_path(shared_project) if shared_project else ws / 'projects/shared_unity_project'
    if shared_path.is_dir():
        try:
            rep = validate_shared_project(shared_path, write_report=False)
            result['shared_project'] = {
                'status': rep.get('status'),
                'project': rep.get('project'),
                'passed': rep.get('passed'),
                'total': rep.get('total'),
                'installed_costumes': rep.get('installed_costumes', []),
                'issues': (rep.get('issues') or [])[:20],
                'failed_checks': [c['name'] for c in rep.get('checks', []) if c.get('status') == 'FAILED'],
            }
        except Exception as exc:
            result['shared_project'] = {'status': 'FAILED', 'project': str(shared_path), 'error': str(exc)}

    export_path = resolve_user_path(export_project) if export_project else ws / 'projects/export_project'
    if export_path.is_dir():
        try:
            rep = E.validate_exported_project(export_path)
            result['export_project'] = {
                'status': rep.get('status'),
                'target': rep.get('target'),
                'exported_costumes': rep.get('exported_costumes', []),
                'issues': (rep.get('shared_issues') or [])[:20] + (rep.get('issues') or [])[:20],
                'failed_costumes': [cid for cid, rec in sorted((rep.get('costumes') or {}).items())
                                    if rec.get('status') != 'PASSED'],
            }
        except Exception as exc:
            result['export_project'] = {'status': 'FAILED', 'target': str(export_path), 'error': str(exc)}

    failed = any(c.get('status') in ('FAILED', 'NOT_READY') for c in result['configs'].values())
    failed = failed or result['shared_project'].get('status') not in ('PASSED', 'NOT_FOUND')
    failed = failed or result['export_project'].get('status') not in ('PASSED', 'NOT_FOUND')
    result['status'] = 'FAILED' if failed else 'PASSED'
    result['counts'] = {
        'configs': len(result['configs']),
        'configs_ready': sum(1 for c in result['configs'].values() if c.get('status') == 'READY'),
        'shared_project_validated': result['shared_project'].get('status') == 'PASSED',
        'export_project_validated': result['export_project'].get('status') == 'PASSED',
    }
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Read-only validation of a character pipeline workspace')
    parser.add_argument('--workspace', default=None,
                        help='workspace root (default: CHARACTER_PIPELINE_WORKSPACE or <repo>/workspace)')
    parser.add_argument('--shared-project', default=None,
                        help='explicit shared Unity project (default: <workspace>/projects/shared_unity_project)')
    parser.add_argument('--export-project', default=None,
                        help='explicit export Unity project (default: <workspace>/projects/export_project)')
    args = parser.parse_args(argv)
    result = validate_workspace(args.workspace, shared_project=args.shared_project,
                                export_project=args.export_project)
    print(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False))
    return 0 if result['status'] == 'PASSED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
