"""Shared project lifecycle operations (init, sync, remove, upgrade)."""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
from pathlib import Path

from character_pipeline.configuration.config import bundled_unity_template_project, load_config, load_defaults
from character_pipeline.core.util import ROOT, ensure_workspace, read_json, resolve_config_path, resolve_user_path, run_command, sha256_file, stable_guid, workspace_root, write_json, write_text, path_for_io, extended_path, remove_tree
from character_pipeline.add.unity_emit import render_meta
from character_pipeline.shared.shared_candidate import _atomic_copy_file, _atomic_write_bytes, _build_costume_candidate, _build_migration_record, _candidate_staging_dir, _copy_stream, _diff_file_sets, _validate_candidate_config
from character_pipeline.shared.shared_avatar_setup import AVATAR_SETUP_CONFIG_KIND, avatar_setup_config_rel, build_avatar_setup_config
from character_pipeline.shared.shared_common import COSTUME_MANIFEST_DIR, FOLDER_META_KIND, MIGRATION_DIR, PREFAB_LAYOUT_VERSION, SHARED_CODE_ROOT, SHARED_FEATURES, SHARED_MANIFEST, SHARED_NAMESPACE, SHARED_PAYLOAD_VERSION, UNITY_AVATAR_SETUP_VERSION, UNITY_AVATAR_SETUP_CODE_DIR, STAGING_DIR, UPGRADE_BACKUP_DIR, SharedProjectError, _extract_guid, _fail, _is_folder_meta, _project_mutation_lock, _project_path, _require_initialized, _shared_state_digest, assert_not_locked
from character_pipeline.shared.shared_manifests import build_shared_payload, costume_guid, missing_vrchat_unity_dependencies, resolve_variants, shared_costume_id, VRCHAT_UNITY_DEPENDENCIES, _clean_editor_build_settings, _shared_payload_digest, _write_folder_metas
from character_pipeline.shared.shared_snapshot import ProjectSnapshot, _assert_clean_drift, _collision_error, _preflight_collisions, _project_files, _read_manifests
from character_pipeline.shared.shared_validation import validate_shared_project
from character_pipeline.shared.shared_work_cache import _prepare_work

def init_shared_project(project=None, *, templates_root=None, workspace=None) -> dict:
    project_path = _project_path(project, workspace=workspace)
    with _project_mutation_lock(project_path, 'shared-init', workspace=workspace):
        return _init_shared_project_impl(project_path, templates_root=templates_root, workspace=workspace)


def _init_shared_project_impl(project, *, templates_root=None, workspace=None) -> dict:
    project = _project_path(project, workspace=workspace)
    if project.exists() and any(project.iterdir()):
        raise SharedProjectError(f'refusing to initialize non-empty shared project directory: {project}')
    # Resolve all inputs before mutating the target so a missing template/package
    # resource cannot leave a partially initialized non-empty project behind.
    payload_files, payload_manifest = build_shared_payload(templates_root)
    template = bundled_unity_template_project()
    project_preexisting = project.exists()
    try:
        project.mkdir(parents=True, exist_ok=True)
        (project / 'Assets').mkdir()
        (project / 'Assets/Characters').mkdir(parents=True)
        # Copy template Unity project settings/packages/.gitignore.
        for sub in ('ProjectSettings', 'Packages'):
            shutil.copytree(template / sub, project / sub)
        shutil.copy2(template / '.gitignore', project / '.gitignore')
        # Shared project identity and clean build settings (no debug scenes in builds).
        ps = project / 'ProjectSettings/ProjectSettings.asset'
        pst = ps.read_text(encoding='utf-8')
        pst = re.sub(r'^  companyName: .*$', '  companyName: M14Pipeline', pst, flags=re.M)
        pst = re.sub(r'^  productName: .*$', '  productName: CharacterPipeline_Shared', pst, flags=re.M)
        pst = re.sub(r'^  productGUID: .*$', '  productGUID: ' + stable_guid('m14-shared-project', 'productGUID'), pst, flags=re.M)
        ps.write_text(pst, encoding='utf-8')
        _clean_editor_build_settings(project)
        # Write shared code/shader payload.
        for rel in sorted(payload_files):
            p = project / rel
            io_p = path_for_io(p)
            io_p.parent.mkdir(parents=True, exist_ok=True)
            io_p.write_bytes(payload_files[rel]['content'])
        _write_folder_metas(project, project / 'Assets')
        project_files = {}
        for rel in _project_files(project):
            if rel.startswith('Assets/'):
                if rel.endswith('.meta') and _is_folder_meta(project, rel):
                    g = _extract_guid((project / rel).read_text(encoding='utf-8', errors='replace'))
                    project_files[rel] = {'sha256': sha256_file(project / rel), 'guid': g, 'kind': FOLDER_META_KIND}
                continue
            project_files[rel] = {'sha256': sha256_file(project / rel)}
        manifest = {
            'schema_version': 1,
            'project_type': 'character_pipeline_shared_unity_project',
            'shared_namespace': SHARED_NAMESPACE,
            'shared_payload_version': SHARED_PAYLOAD_VERSION,
            'shared_payload_digest': _shared_payload_digest(payload_manifest),
            'shared_payload': payload_manifest,
            'prefab_layout_version': PREFAB_LAYOUT_VERSION,
            'prefab_build_authority': 'unity_editor',
            'unity_avatar_setup_version': UNITY_AVATAR_SETUP_VERSION,
            'shared_features': list(SHARED_FEATURES),
            'project_files': project_files,
            'code_layout': {
                'runtime': f'{SHARED_CODE_ROOT}/Runtime',
                'editor': f'{SHARED_CODE_ROOT}/Editor',
                'shaders': f'{SHARED_CODE_ROOT}/Shaders',
                'characters': 'Assets/Characters',
            },
        }
        write_json(project / SHARED_MANIFEST, manifest)
        for d in (COSTUME_MANIFEST_DIR, MIGRATION_DIR, 'Pipeline/validation', UPGRADE_BACKUP_DIR):
            (project / d).mkdir(parents=True, exist_ok=True)
    except Exception:
        # The directory was empty/nonexistent before this operation, so cleanup is safe.
        if project.exists():
            try:
                remove_tree(project)
            except Exception:
                pass
            if project_preexisting:
                try:
                    project.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
        raise
    return {'status': 'PASSED', 'project': project.relative_to(ROOT).as_posix() if project.is_relative_to(ROOT) else str(project),
            'shared_payload_version': SHARED_PAYLOAD_VERSION,
            'shared_payload_digest': manifest['shared_payload_digest'],
            'shared_payload_files': len(payload_manifest),
            'namespace': SHARED_NAMESPACE}

def _backup_costume_state(project: Path, cid: str, backup_dir: Path):
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = project / 'Assets/Characters' / cid
    if path_for_io(target).exists():
        shutil.copytree(target, backup_dir / 'costume')
    root_meta = project / 'Assets/Characters' / (cid + '.meta')
    if root_meta.is_file():
        shutil.copy2(root_meta, backup_dir / 'root.meta')
    mpath = project / COSTUME_MANIFEST_DIR / f'{cid}.json'
    if mpath.exists():
        shutil.copy2(mpath, backup_dir / 'manifest.json')
    mig = project / MIGRATION_DIR / f'{cid}.json'
    if mig.exists():
        shutil.copy2(mig, backup_dir / 'migration.json')


def _restore_costume_state(project: Path, cid: str, backup_dir: Path):
    target = project / 'Assets/Characters' / cid
    if path_for_io(target).exists():
        remove_tree(target)
    if path_for_io(backup_dir / 'costume').exists():
        shutil.copytree(extended_path(backup_dir / 'costume'), extended_path(target))
    root_meta = project / 'Assets/Characters' / (cid + '.meta')
    if path_for_io(backup_dir / 'root.meta').is_file():
        shutil.copy2(extended_path(backup_dir / 'root.meta'), extended_path(root_meta))
    elif path_for_io(root_meta).is_file():
        root_meta.unlink()
    mpath = project / COSTUME_MANIFEST_DIR / f'{cid}.json'
    if path_for_io(backup_dir / 'manifest.json').exists():
        path_for_io(mpath).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(extended_path(backup_dir / 'manifest.json'), extended_path(mpath))
    elif path_for_io(mpath).exists():
        mpath.unlink()
    mig = project / MIGRATION_DIR / f'{cid}.json'
    if path_for_io(backup_dir / 'migration.json').exists():
        path_for_io(mig).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(extended_path(backup_dir / 'migration.json'), extended_path(mig))
    elif path_for_io(mig).exists():
        mig.unlink()

def shared_sync(project=None, config=None, *, work_dir=None, plan=False, reuse_work_dir=True, use_m15_runtime_clips=False,
                workspace=None, run_id='shared', use_validation_cache=False,
                validation_cache_path=None, prepare_work_fn=None,
                validate_shared_project_fn=None, write_json_fn=None, build_migration_fn=None) -> dict:
    prepare_work = prepare_work_fn or _prepare_work
    validate_project = validate_shared_project_fn or validate_shared_project
    write_json_out = write_json_fn or write_json
    build_migration = build_migration_fn or _build_migration_record
    ws = workspace_root(workspace)
    project_was_default = project is None or str(project) == ''
    project_path_raw = project
    project = _project_path(project, workspace=workspace)
    managed = (workspace is not None) or project_was_default or project.resolve().is_relative_to(ws.resolve())
    assert_not_locked(project, 'shared-plan' if plan else 'shared-sync')
    shared_manifest = _require_initialized(project)
    if config is None:
        _fail('shared_sync requires a config path')
    cfg = load_config(resolve_user_path(config))
    _validate_candidate_config(cfg)
    cid = shared_costume_id(cfg)
    variants = resolve_variants(cfg)
    pre_snapshot = ProjectSnapshot(project)
    drift = _assert_clean_drift(project, snapshot=pre_snapshot)
    pre_state = _shared_state_digest(project)
    if work_dir is None:
        work_dir = (ensure_workspace(ws) / 'cache' / cid / (run_id or 'shared')) if managed else project.parent / (project.name + '_work') / cid
    else:
        work_dir = resolve_user_path(work_dir)
    work_info = prepare_work(cfg, work_dir, reuse=reuse_work_dir)
    with _candidate_staging_dir(ws, cid) as staging_dir:
        built = _build_costume_candidate(cfg, work_dir, cid, variants, shared_manifest,
                                         use_m15_runtime_clips=use_m15_runtime_clips,
                                         staging_dir=staging_dir)
        candidate = built['candidate']
        candidate_files = built['files']
        # Manifest candidate files sha from actual staged content.
        old_manifest = _read_manifests(project, snapshot=pre_snapshot).get(cid)
        old_files = (old_manifest or {}).get('files', {})
        diffs = _diff_file_sets(old_files, candidate['files'])
        problems = _preflight_collisions(project, candidate, snapshot=pre_snapshot)
        if problems:
            raise SharedProjectError(_collision_error(problems), differences=problems,
                                     details={'collisions': problems})
        if plan:
            return {
                'status': 'PLAN',
                'operation': 'shared-plan',
                'costume_id': cid,
                'variant_profile': variants['variant_profile'],
                'variant_profile_label': variants['variant_profile_label'],
                'base_variant_status': variants['base_variant_status'],
                'active_variants': variants['active_variants'],
                'variant_states': variants['variant_states'],
                'skipped_variant_checks': (
                    [{'variant': 'base', 'status': 'BASE_DISABLED' if variants['base_variant_status'] == 'BASE_DISABLED' else 'HQ_ONLY',
                      'reason': 'BASE_DISABLED: Base source present but not enabled' if variants['base_variant_status'] == 'BASE_DISABLED'
                                else 'HQ_ONLY: Base source absent from package'}]
                    if variants['base_variant_status'] != 'ENABLED' else []),
                'config': cfg.get('_path'),
                'config_hash': candidate['config_hash'],
                'file_changes': diffs,
                'collisions': [],
                'allowed_unity_changes': drift['allowed_unity_changes'],
                'validation_required': True,
                'work_dir': str(work_dir),
                'cache_hit': work_info.get('cache_hit', False),
            }
        with _project_mutation_lock(project, 'shared-sync', workspace=workspace):
            assert_not_locked(project, 'shared-sync')
            locked_snapshot = ProjectSnapshot(project)
            _assert_clean_drift(project, snapshot=locked_snapshot)
            current_state = _shared_state_digest(project)
            if current_state != pre_state:
                raise SharedProjectError(
                    'TARGET_CHANGED_DURING_PRECOMPUTE: target shared project changed while candidate was being prepared; rerun the operation',
                    details={'code': 'TARGET_CHANGED_DURING_PRECOMPUTE', 'before': pre_state, 'after': current_state})
            # Preserve re-saved debug scenes for same costume when path still present.
            preserved = []
            if old_manifest:
                for rel in list(candidate_files):
                    if candidate_files[rel].get('kind') == 'debug_scene':
                        old_f = old_files.get(rel)
                        cur = project / rel
                        if old_f and path_for_io(cur).is_file():
                            cur_sha = sha256_file(cur)
                            if cur_sha != old_f.get('sha256'):
                                # allowed re-saved scene -> preserve current bytes in staged output
                                _copy_stream(cur, Path(staging_dir) / rel, with_hash=False)
                                candidate_files[rel]['sha256'] = cur_sha
                                candidate['files'][rel]['sha256'] = cur_sha
                                preserved.append({'path': rel, 'category': 'debug_scene', 'detail': 'preserved Unity re-saved debug scene'})
            # Transactional backup
            backup_dir = project / STAGING_DIR / f'backup_sync_{cid}'
            if backup_dir.exists():
                remove_tree(backup_dir)
            _backup_costume_state(project, cid, backup_dir)
            try:
                target_root = project / 'Assets/Characters' / cid
                # Write candidate files from the staged candidate without retaining payload bytes.
                for rel, rec in sorted(candidate_files.items()):
                    staged = Path(staging_dir) / rel
                    if not path_for_io(staged).is_file():
                        raise RuntimeError(f'staged candidate file missing during commit: {rel}')
                    _atomic_copy_file(project / rel, staged)
                # Remove stale previously owned files (e.g. Base files when Base disabled).
                removed_paths = []
                for rel in sorted(old_files):
                    if rel not in candidate['files']:
                        p = project / rel
                        if path_for_io(p).is_file():
                            os.unlink(extended_path(p))
                            removed_paths.append(rel)
                # Clean empty dirs under costume folder
                if target_root.is_dir():
                    for d in sorted([p for p in target_root.rglob('*') if p.is_dir()], key=lambda x: len(x.parts), reverse=True):
                        try:
                            d.rmdir()
                        except OSError:
                            pass
                # Write manifest + migration
                manifest_path = project / COSTUME_MANIFEST_DIR / f'{cid}.json'
                write_json_out(manifest_path, candidate)
                migration = build_migration(cfg, cid, candidate, shared_manifest)
                migration_path = project / MIGRATION_DIR / f'{cid}.json'
                write_json_out(migration_path, migration)
                if use_validation_cache or validation_cache_path is not None:
                    validation = validate_project(
                        project, write_report=True,
                        use_validation_cache=use_validation_cache,
                        validation_cache_path=validation_cache_path)
                else:
                    validation = validate_project(project, write_report=True)
                if validation['status'] != 'PASSED':
                    raise SharedProjectError('shared sync validation failed: ' + json.dumps(validation.get('forbidden_changes') or validation.get('failed_checks') or [], ensure_ascii=False))
                shutil.rmtree(backup_dir, ignore_errors=True)
            except Exception:
                _restore_costume_state(project, cid, backup_dir)
                shutil.rmtree(backup_dir, ignore_errors=True)
                raise
            # Saved status report for work dir stage 08 style
            stage8 = work_dir / 'stages/08_shared_validation'
            write_json_out(stage8 / 'shared_validation.json', validation)
            report = {
                'status': 'PASSED',
                'operation': 'shared-sync',
                'costume_id': cid,
                'variant_profile': variants['variant_profile'],
                'variant_profile_label': variants['variant_profile_label'],
                'base_variant_status': variants['base_variant_status'],
                'active_variants': variants['active_variants'],
                'variant_states': variants['variant_states'],
                'skipped_variant_checks': (
                    [{'variant': 'base', 'status': 'BASE_DISABLED' if variants['base_variant_status'] == 'BASE_DISABLED' else 'HQ_ONLY',
                      'reason': 'BASE_DISABLED: Base source present but not enabled' if variants['base_variant_status'] == 'BASE_DISABLED'
                                else 'HQ_ONLY: Base source absent from package'}]
                    if variants['base_variant_status'] != 'ENABLED' else []),
                'config': cfg.get('_path'),
                'config_hash': candidate['config_hash'],
                'file_changes': diffs,
                'removed_files': removed_paths,
                'preserved_allowed_changes': preserved + drift['allowed_unity_changes'],
                'migration': migration_path.relative_to(project).as_posix(),
                'manifest': manifest_path.relative_to(project).as_posix(),
                'validation': {'status': validation['status'], 'report': validation.get('report_path')},
                'files_count': len(candidate['files']),
                'work_dir': str(work_dir),
                'cache_hit': work_info.get('cache_hit', False),
            }
            if managed and not plan:
                run_dir = ensure_workspace(ws) / 'runs' / cid / (run_id or 'shared')
                run_dir.mkdir(parents=True, exist_ok=True)
                write_json_out(run_dir / 'sync_report.json', report)
                write_json_out(run_dir / 'validation.json', validation)
                report['workspace_run_dir'] = run_dir.relative_to(ROOT).as_posix() if run_dir.is_relative_to(ROOT) else str(run_dir)
            write_json_out(project / STAGING_DIR / f'sync_report_{cid}.json', report)
            return report


def shared_remove(project=None, costume_id: str = None, *, workspace=None,
                  validate_shared_project_fn=None, write_json_fn=None) -> dict:
    project_path = _project_path(project, workspace=workspace)
    with _project_mutation_lock(project_path, 'shared-remove', workspace=workspace):
        return _shared_remove_impl(project_path, costume_id, workspace=workspace,
                                   validate_shared_project_fn=validate_shared_project_fn,
                                   write_json_fn=write_json_fn)


def _shared_remove_impl(project=None, costume_id: str = None, *, workspace=None,
                        validate_shared_project_fn=None, write_json_fn=None) -> dict:
    validate_project = validate_shared_project_fn or validate_shared_project
    write_json_out = write_json_fn or write_json
    project = _project_path(project, workspace=workspace)
    assert_not_locked(project, 'shared-remove')
    _require_initialized(project)
    snap = ProjectSnapshot(project)
    drift = _assert_clean_drift(project, snapshot=snap)
    manifests = _read_manifests(project, snapshot=snap)
    if costume_id not in manifests:
        _fail(f'costume not installed in shared project: {costume_id}')
    backup_dir = project / STAGING_DIR / f'backup_remove_{costume_id}'
    if backup_dir.exists():
        remove_tree(backup_dir)
    _backup_costume_state(project, costume_id, backup_dir)
    removed_files = sorted(manifests[costume_id].get('files', {}))
    try:
        target = project / 'Assets/Characters' / costume_id
        if path_for_io(target).exists():
            remove_tree(target)
        root_meta = project / 'Assets/Characters' / (costume_id + '.meta')
        if path_for_io(root_meta).is_file():
            root_meta.unlink()
        mpath = project / COSTUME_MANIFEST_DIR / f'{costume_id}.json'
        if path_for_io(mpath).exists():
            mpath.unlink()
        mig = project / MIGRATION_DIR / f'{costume_id}.json'
        if path_for_io(mig).exists():
            mig.unlink()
        validation = validate_project(project, write_report=True)
        if validation['status'] != 'PASSED':
            raise SharedProjectError('shared remove validation failed: ' + json.dumps(validation.get('failed_checks') or [], ensure_ascii=False))
        shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        _restore_costume_state(project, costume_id, backup_dir)
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise
    report = {
        'status': 'PASSED',
        'operation': 'shared-remove',
        'costume_id': costume_id,
        'removed_files': removed_files,
        'removed_file_count': len(removed_files),
        'allowed_unity_changes': drift['allowed_unity_changes'],
        'validation': {'status': validation['status'], 'report': validation.get('report_path')},
    }
    write_json_out(project / STAGING_DIR / f'remove_report_{costume_id}.json', report)
    return report

def _backup_dirs(project: Path) -> list[Path]:
    d = project / UPGRADE_BACKUP_DIR
    return sorted([p for p in d.iterdir() if p.is_dir()]) if d.is_dir() else []


def _next_backup_id(project: Path) -> str:
    existing = {p.name for p in _backup_dirs(project)}
    n = 1
    while f'upgrade-{n:04d}' in existing:
        n += 1
    return f'upgrade-{n:04d}'


def _plan_payload_diff(shared_manifest: dict, desired_manifest: dict, project: Path) -> list[dict]:
    old = shared_manifest.get('shared_payload', {})
    changes = []
    for rel in sorted(set(old) | set(desired_manifest)):
        if rel not in old:
            changes.append({'path': rel, 'action': 'add', 'old_sha256': None,
                            'new_sha256': desired_manifest[rel]['sha256']})
        elif rel not in desired_manifest:
            changes.append({'path': rel, 'action': 'remove', 'old_sha256': old[rel]['sha256'],
                            'new_sha256': None})
        elif old[rel]['sha256'] != desired_manifest[rel]['sha256']:
            changes.append({'path': rel, 'action': 'update', 'old_sha256': old[rel]['sha256'],
                            'new_sha256': desired_manifest[rel]['sha256']})
    return changes

def shared_upgrade(project=None, *, action: str = 'plan', templates_root=None, backup_id: str | None = None,
                   workspace=None, validate_shared_project_fn=None, write_json_fn=None) -> dict:
    if action not in ('plan', 'apply', 'rollback'):
        _fail(f'unknown shared-upgrade action: {action!r}')
    project_path = _project_path(project, workspace=workspace)
    if action == 'plan':
        return _shared_upgrade_impl(project_path, action=action, templates_root=templates_root,
                                    backup_id=backup_id, workspace=workspace,
                                    validate_shared_project_fn=validate_shared_project_fn,
                                    write_json_fn=write_json_fn)
    with _project_mutation_lock(project_path, f'shared-upgrade ({action})', workspace=workspace):
        return _shared_upgrade_impl(project_path, action=action, templates_root=templates_root,
                                    backup_id=backup_id, workspace=workspace,
                                    validate_shared_project_fn=validate_shared_project_fn,
                                    write_json_fn=write_json_fn)


def _shared_upgrade_impl(project=None, *, action: str = 'plan', templates_root=None, backup_id: str | None = None,
                         workspace=None, validate_shared_project_fn=None, write_json_fn=None) -> dict:
    validate_project = validate_shared_project_fn or validate_shared_project
    write_json_out = write_json_fn or write_json
    project = _project_path(project, workspace=workspace)
    if action not in ('plan', 'apply', 'rollback'):
        _fail(f'unknown shared-upgrade action: {action!r}')
    assert_not_locked(project, f'shared-upgrade ({action})')
    shared_manifest = _require_initialized(project)
    snap = ProjectSnapshot(project)
    drift = _assert_clean_drift(project, snapshot=snap)
    installed = sorted(_read_manifests(project, snapshot=snap))
    if action == 'rollback':
        if not backup_id:
            dirs = _backup_dirs(project)
            if not dirs:
                _fail('no shared-upgrade backup available for rollback')
            backup_id = dirs[-1].name
        if not re.fullmatch(r'upgrade-\d{4}', backup_id):
            _fail(f'invalid backup id: {backup_id}')
        bdir = project / UPGRADE_BACKUP_DIR / backup_id
        meta_p = bdir / 'backup.json'
        if not path_for_io(meta_p).is_file():
            _fail(f'shared-upgrade backup not found: {backup_id}')
        meta = read_json(meta_p)
        current_payload = shared_manifest.get('shared_payload', {})
        backup_files = bdir / 'files'
        # Restore old payload files; delete files added after backup.
        for rel in sorted(set(current_payload) - set(meta.get('old_payload', {}))):
            p = project / rel
            if path_for_io(p).is_file():
                p.unlink()
        for rel in sorted(meta.get('old_payload', {})):
            src = backup_files / rel
            if path_for_io(src).is_file():
                _atomic_write_bytes(project / rel, path_for_io(src).read_bytes())
        old_manifest = read_json(bdir / 'shared_project.json')
        write_json_out(project / SHARED_MANIFEST, old_manifest)
        validation = validate_project(project, write_report=True)
        report = {
            'status': 'PASSED' if validation['status'] == 'PASSED' else 'FAILED',
            'operation': 'shared-upgrade-rollback',
            'backup_id': backup_id,
            'installed_costumes': installed,
            'validation': {'status': validation['status'], 'report': validation.get('report_path'),
                           'validated_costumes': validation.get('validated_costumes')},
        }
        return report
    # plan/apply: compute desired payload from templates
    payload_files, desired_manifest = build_shared_payload(templates_root)
    changes = _plan_payload_diff(shared_manifest, desired_manifest, project)
    from_digest = shared_manifest.get('shared_payload_digest')
    to_digest = _shared_payload_digest(desired_manifest)
    plan = {
        'status': 'PLAN',
        'operation': 'shared-upgrade-plan',
        'project': project.relative_to(ROOT).as_posix() if project.is_relative_to(ROOT) else str(project),
        'from_payload_digest': from_digest,
        'to_payload_digest': to_digest,
        'from_payload_version': shared_manifest.get('shared_payload_version'),
        'to_payload_version': SHARED_PAYLOAD_VERSION,
        'changes': changes,
        'change_count': len(changes),
        'installed_costumes': installed,
        'allowed_unity_changes': drift.get('allowed_unity_changes', []),
        'backup_required': bool(changes),
        'backup_dir': UPGRADE_BACKUP_DIR if changes else None,
        'validation_required': True,
        'validation_scope': 'all_installed_costumes',
        'locked': False,
    }
    if action == 'plan':
        return plan
    # apply
    if not changes:
        validation = validate_project(project, write_report=True)
        return {
            'status': 'PASSED' if validation['status'] == 'PASSED' else 'FAILED',
            'operation': 'shared-upgrade-apply',
            'changes': [],
            'change_count': 0,
            'backup_id': None,
            'installed_costumes': installed,
            'validation': {'status': validation['status'], 'report': validation.get('report_path'),
                           'validated_costumes': validation.get('validated_costumes')},
        }
    bid = _next_backup_id(project)
    bdir = project / UPGRADE_BACKUP_DIR / bid
    bdir.mkdir(parents=True, exist_ok=False)
    old_payload = copy.deepcopy(shared_manifest.get('shared_payload', {}))
    for rel in sorted(old_payload):
        src = project / rel
        if path_for_io(src).is_file():
            dst = bdir / 'files' / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(extended_path(src), extended_path(dst))
    write_json_out(bdir / 'shared_project.json', shared_manifest)
    write_json_out(bdir / 'backup.json', {
        'schema_version': 1, 'backup_id': bid, 'operation': 'shared-upgrade',
        'old_payload': old_payload, 'old_payload_digest': from_digest,
        'new_payload_digest': to_digest, 'changes': changes,
        'installed_costumes': installed,
    })
    # Apply payload changes atomically enough with rollback on validation failure.
    try:
        for ch in changes:
            if ch['action'] == 'remove':
                p = project / ch['path']
                if path_for_io(p).is_file():
                    p.unlink()
        for rel, rec in sorted(payload_files.items()):
            p = project / rel
            _atomic_write_bytes(p, rec['content'])
        _write_folder_metas(project, project / SHARED_CODE_ROOT, only_missing=True)
        new_manifest = copy.deepcopy(shared_manifest)
        new_manifest['shared_payload_version'] = SHARED_PAYLOAD_VERSION
        new_manifest['shared_payload_digest'] = to_digest
        new_manifest['shared_payload'] = desired_manifest
        new_manifest['unity_avatar_setup_version'] = UNITY_AVATAR_SETUP_VERSION
        features = set(new_manifest.get('shared_features') or [])
        features.update(SHARED_FEATURES)
        new_manifest['shared_features'] = sorted(features)
        write_json_out(project / SHARED_MANIFEST, new_manifest)
        validation = validate_project(project, write_report=True)
        if validation['status'] != 'PASSED':
            # rollback to backup
            for rel in sorted(set(desired_manifest) - set(old_payload)):
                p = project / rel
                if path_for_io(p).is_file():
                    p.unlink()
            for rel in sorted(old_payload):
                src = bdir / 'files' / rel
                if path_for_io(src).is_file():
                    _atomic_write_bytes(project / rel, path_for_io(src).read_bytes())
            write_json_out(project / SHARED_MANIFEST, shared_manifest)
            rollback_validation = validate_project(project, write_report=True)
            return {
                'status': 'FAILED_ROLLED_BACK',
                'operation': 'shared-upgrade-apply',
                'backup_id': bid,
                'backup_dir': (bdir.relative_to(project)).as_posix(),
                'changes': changes,
                'change_count': len(changes),
                'installed_costumes': installed,
                'rolled_back': True,
                'failed_validation': {'status': validation['status'],
                                      'failed_checks': [c for c in validation.get('checks', []) if c['status'] == 'FAILED'],
                                      'forbidden_changes': validation.get('forbidden_changes', [])},
                'rollback_validation': {'status': rollback_validation['status'],
                                        'report': rollback_validation.get('report_path')},
            }
    except Exception:
        # restore old payload/manifest on unexpected exception
        for rel in sorted(set(payload_files) - set(old_payload)):
            p = project / rel
            if path_for_io(p).is_file():
                p.unlink()
        for rel in sorted(old_payload):
            src = bdir / 'files' / rel
            if path_for_io(src).is_file():
                _atomic_write_bytes(project / rel, path_for_io(src).read_bytes())
        write_json_out(project / SHARED_MANIFEST, shared_manifest)
        raise
    return {
        'status': 'PASSED',
        'operation': 'shared-upgrade-apply',
        'from_payload_digest': from_digest,
        'to_payload_digest': to_digest,
        'changes': changes,
        'change_count': len(changes),
        'backup_id': bid,
        'backup_dir': (bdir.relative_to(project)).as_posix(),
        'installed_costumes': installed,
        'validation': {'status': validation['status'], 'report': validation.get('report_path'),
                       'validated_costumes': validation.get('validated_costumes'),
                       'passed': validation.get('passed'), 'total': validation.get('total'),
                       'skipped_checks': validation.get('skipped_checks', [])},
        'allowed_unity_changes': validation.get('allowed_unity_changes', []),
    }


def _resolve_unity_executable(unity):
    """Return the explicit CLI/API Unity override, else the configured default."""
    if unity is not None and str(unity).strip():
        return str(unity)
    defaults = load_defaults()
    raw = (defaults.get('tools') or {}).get('unity_executable')
    if not isinstance(raw, str) or not raw.strip():
        return None
    return str(resolve_config_path(raw, legacy_root=ROOT))


def shared_prefab_migrate(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                          workspace=None, run_command_fn=None, validate_shared_project_fn=None,
                          write_json_fn=None) -> dict:
    project_path = _project_path(project, workspace=workspace)
    if action == 'apply':
        with _project_mutation_lock(project_path, 'shared-prefab-migrate', workspace=workspace):
            return _shared_prefab_migrate_impl(
                project_path, action=action, unity=unity, timeout=timeout,
                run_command_fn=run_command_fn, validate_shared_project_fn=validate_shared_project_fn,
                write_json_fn=write_json_fn)
    return _shared_prefab_migrate_impl(
        project_path, action=action, unity=unity, timeout=timeout,
        run_command_fn=run_command_fn, validate_shared_project_fn=validate_shared_project_fn,
        write_json_fn=write_json_fn)


def _prefab_layout_state(project: Path, manifests: dict) -> list[dict]:
    states = []
    for cid, manifest in sorted(manifests.items()):
        prov_path = project / f'Assets/Characters/{cid}/PROVENANCE.json'
        layout = manifest.get('prefab_layout_version')
        if layout is None and prov_path.is_file():
            try:
                layout = read_json(prov_path).get('prefab_layout_version')
            except Exception:
                layout = None
        if layout is None:
            layout = 1
        prefab_paths = sorted(
            rel for rel, rec in (manifest.get('files') or {}).items()
            if rel.endswith('.prefab') and rec.get('kind') == 'prefab'
        )
        states.append({
            'costume_id': cid,
            'current_prefab_layout_version': layout,
            'target_prefab_layout_version': PREFAB_LAYOUT_VERSION,
            'needs_rebuild': layout < PREFAB_LAYOUT_VERSION,
            'prefab_paths': prefab_paths,
        })
    return states


def _shared_prefab_migrate_impl(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                                run_command_fn=None, validate_shared_project_fn=None,
                                write_json_fn=None) -> dict:
    validate_project = validate_shared_project_fn or validate_shared_project
    write_json_out = write_json_fn or write_json
    run_command_out = run_command_fn or run_command
    project = _project_path(project)
    if action not in ('plan', 'apply'):
        _fail(f'unknown shared-prefab-migrate action: {action!r}')
    assert_not_locked(project, f'shared-prefab-migrate ({action})')
    shared_manifest = _require_initialized(project)
    _assert_clean_drift(project)
    manifests = _read_manifests(project)
    states = _prefab_layout_state(project, manifests)
    needs = [s['costume_id'] for s in states if s['needs_rebuild']]
    base_report = {
        'schema_version': 1,
        'operation': f'shared-prefab-migrate-{action}',
        'status': 'PLAN',
        'project': project.relative_to(ROOT).as_posix() if project.is_relative_to(ROOT) else str(project),
        'prefab_layout_version': PREFAB_LAYOUT_VERSION,
        'prefab_build_authority': 'unity_editor',
        'installed_costumes': sorted(manifests),
        'costumes': states,
        'needs_rebuild': needs,
        'unity_required': bool(needs),
        'prefabs_modified': False,
    }
    if action == 'plan':
        return base_report
    if not needs:
        base_report['status'] = 'PASSED'
        base_report['already_current'] = True
        return base_report
    unity = _resolve_unity_executable(unity)
    if not unity:
        raise SharedProjectError(
            'shared-prefab-migrate --apply requires --unity <Unity executable> or '
            'tools.unity_executable in the defaults config; '
            'prefab creation is Unity-owned and existing user prefabs are never rewritten silently.',
            details={'code': 'UNITY_REQUIRED', 'operation': 'shared-prefab-migrate'})

    backup_rels = set([SHARED_MANIFEST])
    for cid, manifest in sorted(manifests.items()):
        backup_rels.add(f'{COSTUME_MANIFEST_DIR}/{cid}.json')
        for rel in (manifest.get('files') or {}):
            if rel.endswith('.prefab') or rel.endswith('.prefab.meta') or rel == f'Assets/Characters/{cid}/PROVENANCE.json':
                backup_rels.add(rel)
        prov_meta = f'Assets/Characters/{cid}/PROVENANCE.json.meta'
        if (project / prov_meta).is_file():
            backup_rels.add(prov_meta)
    backups = {}
    for rel in sorted(backup_rels):
        p = project / rel
        if p.is_file():
            backups[rel] = p.read_bytes()

    def restore_backups():
        for rel, data in backups.items():
            _atomic_write_bytes(project / rel, data)

    log_rel = f'{STAGING_DIR}/prefab_migrate/unity_prefab_rebuild.log'
    report_rel = f'{STAGING_DIR}/prefab_migrate/prefab_rebuild_report.json'
    log_path = project / log_rel
    report_path = project / report_rel
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(unity), '-batchmode', '-quit',
        '-projectPath', str(project),
        '-executeMethod', 'CharacterPipeline.EditorTools.CharacterPrefabBuilder.RebuildAllBatch',
        '-logFile', str(log_path),
    ]
    env = {'CHARACTER_PIPELINE_PREFAB_REBUILD_REPORT': str(report_path)}
    try:
        res = run_command_out(cmd, cwd=project, env=env, timeout=timeout)
    except Exception as exc:
        restore_backups()
        raise SharedProjectError(
            f'Unity prefab rebuild failed to run: {exc}',
            details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                     'unity': str(unity), 'error': str(exc)})
    if res.get('exit_code') != 0:
        restore_backups()
        raise SharedProjectError(
            f'Unity prefab rebuild failed with exit code {res.get("exit_code")}; project prefab/manifest backups were restored.',
            details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                     'unity': str(unity), 'exit_code': res.get('exit_code'),
                     'log': log_rel, 'stdout_tail': res.get('stdout', ''), 'stderr_tail': res.get('stderr', '')})
    if report_path.is_file():
        try:
            rebuild_report = read_json(report_path)
            if rebuild_report.get('status') not in (None, 'PASSED'):
                restore_backups()
                raise SharedProjectError(
                    'Unity prefab rebuild report status is not PASSED: ' + str(rebuild_report.get('status')),
                    details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                             'report': report_rel})
        except SharedProjectError:
            raise
        except Exception as exc:
            restore_backups()
            raise SharedProjectError(
                f'Unity prefab rebuild report is unreadable: {exc}',
                details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                         'report': report_rel})

    updated_prefabs = []
    updated_costumes = []
    try:
        for cid, manifest in sorted(manifests.items()):
            m2 = copy.deepcopy(manifest)
            changed = False
            for rel, rec in list((m2.get('files') or {}).items()):
                if rel.endswith('.prefab'):
                    p = project / rel
                    if not p.is_file():
                        raise SharedProjectError(
                            f'Prefab missing after Unity rebuild: {rel}',
                            details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                                     'path': rel})
                    new_sha = sha256_file(p)
                    if new_sha != rec.get('sha256'):
                        updated_prefabs.append(rel)
                        rec['sha256'] = new_sha
                        changed = True
                elif rel.endswith('.prefab.meta'):
                    p = project / rel
                    if p.is_file():
                        new_sha = sha256_file(p)
                        if new_sha != rec.get('sha256'):
                            guid = _extract_guid(p.read_text(encoding='utf-8', errors='replace'))
                            if rec.get('guid') and guid != rec.get('guid'):
                                raise SharedProjectError(
                                    f'Prefab meta GUID changed during Unity rebuild: {rel}',
                                    details={'code': 'PREFAB_REBUILD_FAILED', 'operation': 'shared-prefab-migrate',
                                             'path': rel})
                            rec['sha256'] = new_sha
                            changed = True
            prov_rel = f'Assets/Characters/{cid}/PROVENANCE.json'
            prov_path = project / prov_rel
            if prov_path.is_file() and prov_rel in (m2.get('files') or {}):
                prov = read_json(prov_path)
                prov['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
                prov['prefab_build_authority'] = 'unity_editor'
                prov_bytes = (json.dumps(prov, indent=2, sort_keys=True) + '\n').encode('utf-8')
                if prov_path.read_bytes() != prov_bytes:
                    _atomic_write_bytes(prov_path, prov_bytes)
                    changed = True
                prov_sha = sha256_file(prov_path)
                if prov_sha != m2['files'][prov_rel].get('sha256'):
                    m2['files'][prov_rel]['sha256'] = prov_sha
                    changed = True
            if m2.get('prefab_layout_version') != PREFAB_LAYOUT_VERSION:
                m2['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
                changed = True
            if m2.get('prefab_build_authority') != 'unity_editor':
                m2['prefab_build_authority'] = 'unity_editor'
                changed = True
            if changed:
                write_json_out(project / f'{COSTUME_MANIFEST_DIR}/{cid}.json', m2)
                updated_costumes.append(cid)
        shared_manifest['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
        shared_manifest['prefab_build_authority'] = 'unity_editor'
        write_json_out(project / SHARED_MANIFEST, shared_manifest)
        validation = validate_project(project, write_report=True)
        if validation.get('status') != 'PASSED':
            restore_backups()
            base_report.update({
                'status': 'FAILED_ROLLED_BACK',
                'rolled_back': True,
                'validation': {
                    'status': validation.get('status'),
                    'failed_checks': [c for c in validation.get('checks', []) if c.get('status') == 'FAILED'],
                    'forbidden_changes': validation.get('forbidden_changes', []),
                },
            })
            return base_report
    except SharedProjectError:
        restore_backups()
        raise
    except Exception:
        restore_backups()
        raise
    base_report.update({
        'status': 'PASSED',
        'prefabs_modified': bool(updated_prefabs),
        'updated_prefabs': sorted(set(updated_prefabs)),
        'updated_costumes': sorted(set(updated_costumes)),
        'unity_command': cmd,
        'unity_exit_code': res.get('exit_code'),
        'unity_log': log_rel,
        'validation': {'status': validation.get('status')},
    })
    return base_report


def _missing_unity_dependencies(project: Path) -> list[str]:
    manifest_path = project / 'Packages/manifest.json'
    try:
        manifest = read_json(manifest_path) if manifest_path.is_file() else None
    except Exception:
        manifest = None
    return missing_vrchat_unity_dependencies(manifest)


def _ensure_vrchat_unity_dependencies(project: Path, shared_manifest: dict, write_json_fn) -> list[str]:
    manifest_path = project / 'Packages/manifest.json'
    try:
        existing = read_json(manifest_path) if manifest_path.is_file() else {}
    except Exception:
        existing = {}
    if not isinstance(existing, dict):
        existing = {}
    missing = missing_vrchat_unity_dependencies(existing)
    if not missing:
        return []
    deps = dict(existing.get('dependencies') or {})
    for name in missing:
        deps[name] = VRCHAT_UNITY_DEPENDENCIES[name]
    existing['dependencies'] = dict(sorted(deps.items()))
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    write_json_fn(manifest_path, existing)
    project_files = shared_manifest.setdefault('project_files', {})
    entry = project_files.setdefault('Packages/manifest.json', {})
    entry['sha256'] = sha256_file(manifest_path)
    return missing


def _avatar_setup_payload_state(shared_manifest: dict) -> tuple[bool, list[str]]:
    payload = shared_manifest.get('shared_payload') or {}
    required = [
        f'{UNITY_AVATAR_SETUP_CODE_DIR}/{name}'
        for name in ('AvatarSetupConfig.cs', 'AvatarSetupReport.cs', 'HumanoidBoneMapper.cs',
                     'HumanoidAvatarConfigurator.cs', 'VRChatSdkAdapter.cs',
                     'VRChatAvatarDescriptorConfigurator.cs', 'AvatarSetupAutomation.cs',
                     'AvatarSetupContextMenus.cs', 'AvatarSetupSelfTests.cs')
    ] + [f'{SHARED_CODE_ROOT}/Editor/CharacterAvatarSetupBridge.cs']
    missing = [rel for rel in required if rel not in payload]
    version_ok = shared_manifest.get('unity_avatar_setup_version') == UNITY_AVATAR_SETUP_VERSION
    return (not missing and version_ok), missing


def _avatar_setup_config_state(project: Path, manifests: dict) -> list[dict]:
    states = []
    for cid, manifest in sorted(manifests.items()):
        mapping_rel = f'Assets/Characters/{cid}/Resources/{cid}/MaterialSlotMapping.json'
        mapping = None
        mapping_error = ''
        try:
            mapping = read_json(project / mapping_rel)
        except Exception as exc:
            mapping_error = str(exc)
        missing = []
        invalid = []
        expected = {}
        if mapping is not None:
            for vm in mapping.get('variants') or []:
                label = vm.get('variant') or ''
                variant_key = 'hq' if label == 'HQ' else 'base'
                cfg_rel = avatar_setup_config_rel(cid, label)
                fbx_rel = vm.get('fbxAssetPath') or ''
                prefab_rel = vm.get('prefabAssetPath') or ''
                expected[variant_key] = cfg_rel
                rec = (manifest.get('files') or {}).get(cfg_rel)
                cpath = project / cfg_rel
                if not rec or not cpath.is_file():
                    missing.append({'variant': variant_key, 'label': label, 'path': cfg_rel,
                                    'fbx_asset_path': fbx_rel, 'prefab_asset_path': prefab_rel})
                    continue
                try:
                    cfg = read_json(cpath)
                    target = cfg.get('target') or {}
                    if cfg.get('source_fbx_path') != fbx_rel:
                        invalid.append({'variant': variant_key, 'path': cfg_rel, 'reason': 'source_fbx_path mismatch'})
                    elif target.get('prefab_path') != prefab_rel:
                        invalid.append({'variant': variant_key, 'path': cfg_rel, 'reason': 'target.prefab_path mismatch'})
                except Exception as exc:
                    invalid.append({'variant': variant_key, 'path': cfg_rel, 'reason': f'invalid JSON: {exc}'})
        states.append({
            'costume_id': cid,
            'mapping_path': mapping_rel,
            'mapping_error': mapping_error,
            'expected_configs': expected,
            'manifest_configs': manifest.get('avatar_setup_configs') or {},
            'missing_configs': missing,
            'invalid_configs': invalid,
            'configured': bool(manifest.get('avatar_setup_configured')),
            'manifest_avatar_setup_version': manifest.get('unity_avatar_setup_version'),
        })
    return states


def shared_avatar_setup(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                        force: bool = False, workspace=None, run_command_fn=None,
                        validate_shared_project_fn=None, write_json_fn=None) -> dict:
    project_path = _project_path(project, workspace=workspace)
    if action == 'apply':
        with _project_mutation_lock(project_path, 'shared-avatar-setup', workspace=workspace):
            return _shared_avatar_setup_impl(
                project_path, action=action, unity=unity, timeout=timeout, force=force,
                run_command_fn=run_command_fn, validate_shared_project_fn=validate_shared_project_fn,
                write_json_fn=write_json_fn)
    return _shared_avatar_setup_impl(
        project_path, action=action, unity=unity, timeout=timeout, force=force,
        run_command_fn=run_command_fn, validate_shared_project_fn=validate_shared_project_fn,
        write_json_fn=write_json_fn)


def _shared_avatar_setup_impl(project=None, *, action: str = 'plan', unity=None, timeout: int = 1800,
                              force: bool = False, run_command_fn=None, validate_shared_project_fn=None,
                              write_json_fn=None) -> dict:
    validate_project = validate_shared_project_fn or validate_shared_project
    write_json_out = write_json_fn or write_json
    run_command_out = run_command_fn or run_command
    project = _project_path(project)
    if action not in ('plan', 'apply'):
        _fail(f'unknown shared-avatar-setup action: {action!r}')
    assert_not_locked(project, f'shared-avatar-setup ({action})')
    shared_manifest = _require_initialized(project)
    _assert_clean_drift(project)
    manifests = _read_manifests(project)
    payload_ok, missing_payload = _avatar_setup_payload_state(shared_manifest)
    states = _avatar_setup_config_state(project, manifests)
    missing_configs = [dict(item, costume_id=s['costume_id']) for s in states for item in s['missing_configs']]
    invalid_configs = [dict(item, costume_id=s['costume_id']) for s in states for item in s['invalid_configs']]
    mapping_errors = [{'costume_id': s['costume_id'], 'path': s['mapping_path'], 'error': s['mapping_error']}
                      for s in states if s['mapping_error']]
    unconfigured = [s['costume_id'] for s in states if not s['configured']]
    missing_unity_dependencies = _missing_unity_dependencies(project)
    needs_setup = (bool(force) or not payload_ok or bool(missing_configs) or bool(invalid_configs)
                   or bool(mapping_errors) or bool(unconfigured) or bool(missing_unity_dependencies))
    base_report = {
        'schema_version': 1,
        'operation': f'shared-avatar-setup-{action}',
        'status': 'PLAN',
        'project': project.relative_to(ROOT).as_posix() if project.is_relative_to(ROOT) else str(project),
        'unity_avatar_setup_version': UNITY_AVATAR_SETUP_VERSION,
        'shared_payload_has_avatar_setup': payload_ok,
        'shared_payload_install_required': not payload_ok,
        'missing_payload_files': missing_payload,
        'missing_unity_dependencies': missing_unity_dependencies,
        'installed_costumes': sorted(manifests),
        'costumes': states,
        'missing_configs': missing_configs,
        'invalid_configs': invalid_configs,
        'mapping_errors': mapping_errors,
        'unconfigured_costumes': unconfigured,
        'needs_setup': needs_setup,
        'force': bool(force),
        'unity_required': bool((force or needs_setup) and payload_ok and not invalid_configs and not mapping_errors),
        'prefabs_modified': False,
    }
    if action == 'plan':
        return base_report
    if not payload_ok:
        raise SharedProjectError(
            'shared-avatar-setup --apply requires the Unity Avatar Setup shared payload; run '
            'shared-upgrade --apply first to install/update the tracked shared scripts.',
            details={'code': 'SHARED_UPGRADE_REQUIRED', 'operation': 'shared-avatar-setup',
                     'missing_payload_files': missing_payload})
    if invalid_configs:
        raise SharedProjectError(
            'existing Avatar Setup configs do not match the installed costume mapping; refusing to overwrite: ' +
            json.dumps(invalid_configs, sort_keys=True),
            details={'code': 'AVATAR_SETUP_CONFIG_MISMATCH', 'operation': 'shared-avatar-setup',
                     'invalid_configs': invalid_configs})
    if mapping_errors:
        raise SharedProjectError(
            'cannot derive Avatar Setup configs because MaterialSlotMapping.json is missing/invalid: ' +
            json.dumps(mapping_errors, sort_keys=True),
            details={'code': 'AVATAR_SETUP_MAPPING_INVALID', 'operation': 'shared-avatar-setup',
                     'mapping_errors': mapping_errors})
    if not needs_setup:
        base_report.update({'status': 'PASSED', 'already_current': True})
        return base_report
    unity = _resolve_unity_executable(unity)
    if not unity:
        raise SharedProjectError(
            'shared-avatar-setup --apply requires --unity <Unity executable> or '
            'tools.unity_executable in the defaults config; Unity Avatar Setup is executed in Unity Editor.',
            details={'code': 'UNITY_REQUIRED', 'operation': 'shared-avatar-setup'})

    # Build snapshot of files this operation may modify or create.
    backup_rels = {SHARED_MANIFEST, 'Packages/manifest.json'}
    for state in states:
        cid = state['costume_id']
        manifest = manifests[cid]
        backup_rels.add(f'{COSTUME_MANIFEST_DIR}/{cid}.json')
        backup_rels.add(f'Assets/Characters/{cid}/PROVENANCE.json')
        for rel in (manifest.get('files') or {}):
            if (rel.endswith('.prefab') or rel.endswith('.prefab.meta') or rel.endswith('.fbx.meta')
                    or rel == f'Assets/Characters/{cid}/PROVENANCE.json'):
                backup_rels.add(rel)
        for cfg_rel in list(state['expected_configs'].values()) + list((manifest.get('avatar_setup_configs') or {}).values()):
            backup_rels.add(cfg_rel)
            backup_rels.add(cfg_rel + '.meta')
    backups = {}
    for rel in sorted(backup_rels):
        p = project / rel
        backups[rel] = p.read_bytes() if p.is_file() else None
    avatar_out_dir = project / 'Pipeline/avatar_setup'
    avatar_out_backups = {}
    if avatar_out_dir.is_dir():
        for p in sorted(avatar_out_dir.rglob('*')):
            if p.is_file():
                avatar_out_backups[p.relative_to(project).as_posix()] = p.read_bytes()

    def restore_backups():
        for rel, data in backups.items():
            p = project / rel
            if data is None:
                if p.is_file():
                    p.unlink()
            else:
                _atomic_write_bytes(p, data)
        if avatar_out_dir.exists():
            remove_tree(avatar_out_dir)
        for rel, data in avatar_out_backups.items():
            _atomic_write_bytes(project / rel, data)

    # Materialize missing configs explicitly; manifests are written only after Unity succeeds.
    working_manifests = {cid: copy.deepcopy(m) for cid, m in manifests.items()}
    unity_dependencies_added = []
    try:
        unity_dependencies_added = _ensure_vrchat_unity_dependencies(project, shared_manifest, write_json_out)
        for state in states:
            cid = state['costume_id']
            m2 = working_manifests[cid]
            m2.setdefault('avatar_setup_configs', {})
            m2.setdefault('files', {})
            for item in state['missing_configs']:
                cfg_rel = item['path']
                cfg = build_avatar_setup_config(cid, item['label'], item['fbx_asset_path'], item['prefab_asset_path'])
                cfg_bytes = (json.dumps(cfg, indent=2, sort_keys=True) + '\n').encode('utf-8')
                cfg_path = project / cfg_rel
                cfg_path.parent.mkdir(parents=True, exist_ok=True)
                _atomic_write_bytes(cfg_path, cfg_bytes)
                guid = costume_guid(cid, cfg_rel)
                meta_rel = cfg_rel + '.meta'
                _atomic_write_bytes(project / meta_rel, render_meta('text', guid).encode('utf-8'))
                m2['files'][cfg_rel] = {
                    'sha256': sha256_file(cfg_path),
                    'kind': AVATAR_SETUP_CONFIG_KIND,
                    'variant': item['variant'],
                }
                m2['files'][meta_rel] = {
                    'sha256': sha256_file(project / meta_rel),
                    'kind': 'meta',
                    'variant': item['variant'],
                    'asset_kind': AVATAR_SETUP_CONFIG_KIND,
                    'guid': guid,
                }
                m2['avatar_setup_configs'][item['variant']] = cfg_rel
            # Ensure existing configs are declared in manifest map.
            for variant_key, cfg_rel in state['expected_configs'].items():
                m2['avatar_setup_configs'][variant_key] = cfg_rel

        log_rel = f'{STAGING_DIR}/avatar_setup/unity_avatar_setup.log'
        report_rel = 'Pipeline/avatar_setup/avatar_setup_bridge_report.json'
        log_path = project / log_rel
        bridge_report_path = project / report_rel
        log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            str(unity), '-batchmode', '-quit',
            '-projectPath', str(project),
            '-executeMethod', 'CharacterPipeline.EditorTools.CharacterAvatarSetupBridge.RunAllBatch',
            '-logFile', str(log_path),
        ]
        env = {'CHARACTER_PIPELINE_AVATAR_SETUP_REPORT': str(bridge_report_path)}
        try:
            res = run_command_out(cmd, cwd=project, env=env, timeout=timeout)
        except Exception as exc:
            restore_backups()
            raise SharedProjectError(
                f'Unity Avatar Setup failed to run: {exc}',
                details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                         'unity': str(unity), 'error': str(exc)})
        if res.get('exit_code') != 0:
            restore_backups()
            raise SharedProjectError(
                f'Unity Avatar Setup failed with exit code {res.get("exit_code")}; project backups were restored.',
                details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                         'unity': str(unity), 'exit_code': res.get('exit_code'),
                         'log': log_rel, 'stdout_tail': res.get('stdout', ''),
                         'stderr_tail': res.get('stderr', '')})
        bridge_report = None
        if bridge_report_path.is_file():
            try:
                bridge_report = read_json(bridge_report_path)
            except Exception as exc:
                restore_backups()
                raise SharedProjectError(
                    f'Unity Avatar Setup bridge report is unreadable: {exc}',
                    details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                             'report': report_rel})
        if not bridge_report or bridge_report.get('status') not in ('PASSED', 'PARTIAL'):
            restore_backups()
            raise SharedProjectError(
                'Unity Avatar Setup bridge did not pass: ' +
                str((bridge_report or {}).get('status', 'missing report')),
                details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                         'report': report_rel, 'bridge_report': bridge_report or {}})
        bridge_status = bridge_report.get('status')

        updated_prefabs = []
        updated_costumes = []
        for cid, m2 in sorted(working_manifests.items()):
            changed = False
            files_map = m2.setdefault('files', {})
            for rel, rec in list(files_map.items()):
                p = project / rel
                if (rel.endswith('.prefab') or rel.endswith('.prefab.meta') or rel.endswith('.fbx.meta')
                        or rel.endswith('.mat')):
                    if not p.is_file():
                        raise SharedProjectError(
                            f'Tracked file missing after Unity Avatar Setup: {rel}',
                            details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                                     'path': rel})
                    new_sha = sha256_file(p)
                    if new_sha != rec.get('sha256'):
                        if rel.endswith('.meta'):
                            guid = _extract_guid(p.read_text(encoding='utf-8', errors='replace'))
                            if rec.get('guid') and guid != rec.get('guid'):
                                raise SharedProjectError(
                                    f'GUID changed during Unity Avatar Setup: {rel}',
                                    details={'code': 'AVATAR_SETUP_FAILED', 'operation': 'shared-avatar-setup',
                                             'path': rel})
                        rec['sha256'] = new_sha
                        if rel.endswith('.prefab'):
                            updated_prefabs.append(rel)
                        changed = True
            prov_rel = f'Assets/Characters/{cid}/PROVENANCE.json'
            prov_path = project / prov_rel
            if prov_path.is_file() and prov_rel in files_map:
                prov = read_json(prov_path)
                prov['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
                prov['prefab_build_authority'] = 'unity_editor'
                prov['unity_avatar_setup_version'] = UNITY_AVATAR_SETUP_VERSION
                prov['avatar_setup_configured'] = True
                prov['avatar_setup_status'] = bridge_status
                prov['avatar_setup_configs'] = dict(sorted((m2.get('avatar_setup_configs') or {}).items()))
                prov_bytes = (json.dumps(prov, indent=2, sort_keys=True) + '\n').encode('utf-8')
                if prov_path.read_bytes() != prov_bytes:
                    _atomic_write_bytes(prov_path, prov_bytes)
                    changed = True
                prov_sha = sha256_file(prov_path)
                if prov_sha != files_map[prov_rel].get('sha256'):
                    files_map[prov_rel]['sha256'] = prov_sha
                    changed = True
            if m2.get('prefab_layout_version') != PREFAB_LAYOUT_VERSION:
                m2['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
                changed = True
            if m2.get('prefab_build_authority') != 'unity_editor':
                m2['prefab_build_authority'] = 'unity_editor'
                changed = True
            if m2.get('unity_avatar_setup_version') != UNITY_AVATAR_SETUP_VERSION:
                m2['unity_avatar_setup_version'] = UNITY_AVATAR_SETUP_VERSION
                changed = True
            if not m2.get('avatar_setup_configured'):
                m2['avatar_setup_configured'] = True
                changed = True
            if changed:
                write_json_out(project / f'{COSTUME_MANIFEST_DIR}/{cid}.json', m2)
                updated_costumes.append(cid)
        shared_manifest['prefab_layout_version'] = PREFAB_LAYOUT_VERSION
        shared_manifest['prefab_build_authority'] = 'unity_editor'
        shared_manifest['unity_avatar_setup_version'] = UNITY_AVATAR_SETUP_VERSION
        features = set(shared_manifest.get('shared_features') or [])
        features.update(SHARED_FEATURES)
        shared_manifest['shared_features'] = sorted(features)
        write_json_out(project / SHARED_MANIFEST, shared_manifest)
        validation = validate_project(project, write_report=True)
        if validation.get('status') != 'PASSED':
            restore_backups()
            base_report.update({
                'status': 'FAILED_ROLLED_BACK',
                'rolled_back': True,
                'validation': {
                    'status': validation.get('status'),
                    'failed_checks': [c for c in validation.get('checks', []) if c.get('status') == 'FAILED'],
                    'forbidden_changes': validation.get('forbidden_changes', []),
                },
            })
            return base_report
    except SharedProjectError:
        restore_backups()
        raise
    except Exception:
        restore_backups()
        raise
    base_report.update({
        'status': 'PASSED',
        'bridge_status': bridge_status,
        'bridge_report': bridge_report,
        'bridge_report_path': report_rel,
        'unity_dependencies_added': unity_dependencies_added,
        'prefabs_modified': bool(updated_prefabs),
        'updated_prefabs': sorted(set(updated_prefabs)),
        'updated_costumes': sorted(set(updated_costumes)),
        'unity_command': cmd,
        'unity_exit_code': res.get('exit_code'),
        'unity_log': log_rel,
        'validation': {'status': validation.get('status')},
    })
    return base_report


def shared_validate(project=None, *, costume_id=None, workspace=None, use_validation_cache=False,
                    validation_cache_path=None, validate_shared_project_fn=None) -> dict:
    validate_project = validate_shared_project_fn or validate_shared_project
    project = _project_path(project, workspace=workspace)
    if use_validation_cache or validation_cache_path is not None:
        return validate_project(project, costume_id=costume_id, write_report=True,
                                       use_validation_cache=use_validation_cache,
                                       validation_cache_path=validation_cache_path)
    return validate_project(project, costume_id=costume_id, write_report=True)