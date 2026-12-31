"""One-step `add` command: draft/approve config then sync shared project or export Unity assets."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

from character_pipeline.core.util import ROOT, read_json, write_json, sha256_file, stable_guid, json_hash, resolve_user_path, cleanup_tempdir, resolve_config_source_root, workspace_root, ensure_workspace, source_ignored_files
from character_pipeline.configuration.config import find_unresolved_human_review, load_config, normalize_config, validate_config, load_defaults, LEGACY_UNITY_TEMPLATE_PROJECT
from character_pipeline.configuration.config_generator import InitConfigError, WORK_LAYOUT_STAGE_CACHE, _parse_head_identity, init_config, plan_source_bundle_set
from character_pipeline.source import shader_registry
from character_pipeline.shared.shared_project import SharedProjectError, SOURCE_SNAPSHOT_FILENAME, _prepare_work, check_project_drift, init_shared_project, promote_source_snapshot, resolve_variants, shared_costume_id, shared_sync, assert_not_locked, _read_manifests
from character_pipeline.core.locking import ProjectLockError, project_lock, target_state_digest, UNITY_IGNORED_STATE_DIRS
from character_pipeline.add import assets as E
from character_pipeline.core.errors import PipelineError


class M15Error(PipelineError):
    def __init__(self, message: str, *, blockers=None, details=None):
        super().__init__(message)
        self.blockers = list(blockers or [])
        self.details = details or {}


def _fail(message: str, **details):
    raise M15Error(message, details=details)


def _blocker(code: str, **info):
    return {'code': code, **info}


def _resolve_path(p) -> Path:
    return resolve_user_path(p)


def _rel_path(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return str(p)


def detect_profile(source: Path) -> dict:
    source = resolve_user_path(source)
    if not source.is_dir():
        _fail(f'source directory does not exist or is not a directory: {source}')
    nested = [p for p in source.rglob('*.unity3d') if p.parent != source]
    if nested:
        _fail('nested source bundle directories are ambiguous for one costume', nested=[_rel_path(p) for p in nested])
    files = sorted(p.name for p in source.glob('*.unity3d'))
    if not files:
        _fail(f'no .unity3d source bundles found in {source}')
    try:
        char_id, costume_id = _parse_head_identity(files)
    except InitConfigError as exc:
        raise M15Error(str(exc)) from exc
    matches = {}
    errors = {}
    for candidate in ('standard', 'hq-only'):
        try:
            expected_names, ignored = plan_source_bundle_set(files, char_id, costume_id, candidate)
            matches[candidate] = (expected_names, ignored)
        except InitConfigError as exc:
            errors[candidate] = str(exc)
    if 'standard' in matches:
        profile = 'standard'
    elif 'hq-only' in matches:
        profile = 'hq-only'
    else:
        _fail('source bundle set matches neither the complete 11-bundle standard nor complete 9-bundle HQ_ONLY template',
              files=files, errors=errors)
    expected_names, ignored = matches[profile]
    ignored_files = source_ignored_files(source)
    return {'source': source, 'character_id': char_id, 'costume_id': costume_id,
            'profile': profile, 'bundle_count': len(expected_names), 'bundles': expected_names,
            'ignored_bundles': dict(sorted(ignored.items())),
            'ignored_bundle_count': len(ignored),
            'ignored_files': ignored_files, 'ignored_file_count': len(ignored_files)}


def detect_render_pipeline(target: Path) -> dict:
    target = Path(target)
    if not target.exists():
        return {'pipeline': 'built-in', 'evidence': ['target does not exist yet (new project)']}
    if not target.is_dir():
        _fail(f'target is not a directory: {target}')
    if not any(target.iterdir()):
        return {'pipeline': 'built-in', 'evidence': ['empty target directory']}
    manifest_path = target / 'Packages/manifest.json'
    evidence = []
    manifest = None
    if manifest_path.is_file():
        try:
            manifest = read_json(manifest_path)
        except Exception as exc:
            return {'pipeline': 'unknown', 'evidence': [f'unparseable Packages/manifest.json: {exc}']}
        deps = (manifest or {}).get('dependencies') or {}
        if 'com.unity.render-pipelines.universal' in deps:
            return {'pipeline': 'urp', 'evidence': ['Packages/manifest.json depends on com.unity.render-pipelines.universal']}
        if 'com.unity.render-pipelines.high-definition' in deps:
            return {'pipeline': 'hdrp', 'evidence': ['Packages/manifest.json depends on com.unity.render-pipelines.high-definition']}
        evidence.append('manifest has no URP/HDRP dependency')
    # detect custom render pipeline references
    for rel in ('ProjectSettings/GraphicsSettings.asset', 'ProjectSettings/QualitySettings.asset'):
        p = target / rel
        if not p.is_file():
            continue
        txt = p.read_text(encoding='utf-8', errors='replace')
        for m in re.finditer(r'm_CustomRenderPipeline:\s*\{fileID:\s*(\d+)(?:,\s*guid:\s*([0-9a-f]{32}))?', txt):
            fid = int(m.group(1)); guid = m.group(2)
            if fid == 0:
                evidence.append(f'{rel}: m_CustomRenderPipeline fileID 0')
                continue
            if guid:
                # locate asset by meta guid
                asset = None
                metas = target / 'Assets'
                if metas.is_dir():
                    for mp in metas.rglob('*.meta'):
                        try:
                            mt = mp.read_text(encoding='utf-8', errors='replace')
                        except Exception:
                            continue
                        if re.search(r'^guid: ' + re.escape(guid) + r'$', mt, re.M):
                            asset = mp.with_suffix('')
                            break
                if asset and asset.is_file():
                    at = asset.read_text(encoding='utf-8', errors='replace')
                    if 'UniversalRenderPipelineAsset' in at or 'universal' in asset.name.lower():
                        return {'pipeline': 'urp', 'evidence': [f'{rel} references URP asset {asset.relative_to(target)}']}
                    if 'HDRenderPipelineAsset' in at or 'hdrp' in asset.name.lower():
                        return {'pipeline': 'hdrp', 'evidence': [f'{rel} references HDRP asset {asset.relative_to(target)}']}
                return {'pipeline': 'unknown', 'evidence': [f'{rel} references custom render pipeline GUID {guid} (not proven Built-in)']}
            return {'pipeline': 'unknown', 'evidence': [f'{rel} references custom render pipeline fileID {fid} without resolvable asset']}
        evidence.append(f'{rel}: no custom SRP reference')
    if not (target / 'Assets').is_dir():
        return {'pipeline': 'unknown', 'evidence': ['non-empty target is not a recognizable Unity project (missing Assets/)']}
    return {'pipeline': 'built-in', 'evidence': evidence or ['no SRP indicators; Built-in assumed']}


def default_config_path(target: Path, shared_id: str, workspace=None) -> Path:
    ws = workspace_root(workspace)
    return ws / 'configs' / shared_id / 'approved.json'


def _save_json_atomic(path: Path, data):
    write_json(Path(path), data)


def _read_draft_decisions(report: dict, draft: dict, profile: str, enable_base: bool, variants: dict) -> dict:
    overrides = []
    for i, ov in enumerate(draft.get('materials', {}).get('texture_overrides', []) or []):
        reason = ov.get('reason', '')
        requires = '__REQUIRES_HUMAN_REVIEW' in reason
        overrides.append({
            'index': i, 'variant': ov.get('variant'), 'material': ov.get('material'),
            'property': ov.get('property'), 'texture': ov.get('texture_name'),
            'binding_state': ov.get('binding_state'), 'source_binding_state': ov.get('source_binding_state'),
            'requires_human_review': requires, 'reason': reason,
        })
    out = {
        'detected_profile': profile,
        'variant_profile_label': variants['variant_profile_label'],
        'base_variant_status': variants['base_variant_status'],
        'active_variants': variants['active_variants'],
        'variant_states': variants['variant_states'],
        'ignored_bundles': dict(sorted(((draft.get('source') or {}).get('ignored_bundles') or {}).items())),
        'enable_base_requested': enable_base,
        'human_choices': report.get('human_choices', []),
        'human_decisions': report.get('human_decisions', []),
        'inferred_texture_bindings': overrides,
        'forbidden_tokens_review': report.get('forbidden_tokens_review', {}),
        'unresolved_human_review_fields': find_unresolved_human_review(draft),
    }
    if report.get('animation_clip_naming') is not None:
        out['clip_naming'] = report['animation_clip_naming']
    return out


def _clip_names_from_report(report: dict) -> list[str]:
    sources = (report or {}).get('provenance_sources') or {}
    names = {
        rec['asset_name']
        for key, rec in sources.items()
        if isinstance(key, str) and key.startswith('clip:')
        and isinstance(rec, dict) and rec.get('asset_name')
    }
    return sorted(names)


def _load_saved_config(path: Path, source: Path, profile: str, enable_base: bool, shared_id: str) -> dict:
    try:
        cfg = load_config(path)
    except Exception as exc:
        raise M15Error(f'saved approved config is invalid: {path}: {exc}') from exc
    unresolved = find_unresolved_human_review(cfg)
    if unresolved:
        _fail(f'saved approved config still has unresolved human-review placeholders: {[u["path"] for u in unresolved]}')
    if resolve_config_source_root(cfg, 'source_root').resolve() != source.resolve():
        _fail(f'saved approved config source mismatch: {path} points to {cfg["source"]["source_root"]}, requested {_rel_path(source)}')
    cfg_profile = (cfg['source'].get('variant_profile') or 'standard')
    if cfg_profile != profile:
        _fail(f'saved approved config profile {cfg_profile} conflicts with detected source profile {profile}')
    if shared_costume_id(cfg) != shared_id:
        _fail(f'saved approved config shared id {shared_costume_id(cfg)} conflicts with {shared_id}')
    saved_base = 'base' in (cfg['source'].get('enabled_variants') or [])
    if enable_base and not saved_base:
        _fail('saved approved config does not have Base enabled; use a new --config-out path to create a different approved config')
    return cfg


def _needed_shader_names_unique(files: dict[str, bytes]):
    names = []
    for fn, data in files.items():
        if not fn.endswith('.shader'):
            continue
        txt = data.decode('utf-8', errors='replace')
        m = re.search(r'Shader\s+"([^"]+)"', txt)
        if not m:
            raise M15Error(f'shader template missing Shader name: {fn}')
        names.append((m.group(1), fn))
    seen = {}
    for name, fn in names:
        if name in seen:
            raise M15Error(f'duplicate shader name in exported shader set: {name} ({seen[name]}, {fn})')
        seen[name] = fn
    return seen


def _scan_target(target: Path):
    files = {}
    guid_map = {}
    shader_names = {}
    if not target.is_dir():
        return files, guid_map, shader_names
    for p in sorted(target.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(target).as_posix()
        # ignore Unity local/generated dirs
        if rel.split('/')[0] in {'Library', 'Temp', 'Logs', 'UserSettings', 'obj', '.git'}:
            continue
        files[rel.casefold()] = rel
        if p.suffix == '.meta':
            try:
                m = re.search(r'^guid: ([0-9a-f]{32})$', p.read_text(encoding='utf-8', errors='replace'), re.M)
            except Exception:
                m = None
            if m:
                guid_map[m.group(1)] = rel[:-5]
        elif p.suffix == '.shader':
            try:
                txt = p.read_text(encoding='utf-8', errors='replace')
            except Exception:
                txt = ''
            m = re.search(r'Shader\s+"([^"]+)"', txt)
            if m:
                shader_names.setdefault(m.group(1), []).append(rel)
    return files, guid_map, shader_names


def _preflight_export(target: Path, cfg: dict, shared_id: str, variants: dict, shared_files: dict[str, bytes],
                      clip_names: list[str], *, overwrite: bool, approve_shader_upgrade: bool,
                      allow_urp_hdrp: bool = False) -> dict:
    target = Path(target)
    blockers = []
    warnings = []
    # target must be dir; if not exists fail
    if not target.is_dir():
        blockers.append(_blocker('TARGET_NOT_FOUND', target=str(target)))
        return {'blockers': blockers, 'warnings': warnings, 'shared_info': {}, 'candidate': {},
                'export_folder': f'{E.EXPORT_ROOT}/{shared_id}', 'pipeline': {}}
    pipeline = detect_render_pipeline(target)
    if pipeline['pipeline'] in ('urp', 'hdrp', 'unknown'):
        if allow_urp_hdrp:
            warnings.append({'code': 'RENDER_PIPELINE_OVERRIDE', 'detected': pipeline['pipeline'],
                             'evidence': pipeline.get('evidence', [])})
        else:
            blockers.append(_blocker('URP_HDRP_PROJECT' if pipeline['pipeline'] in ('urp', 'hdrp') else 'UNKNOWN_RENDER_PIPELINE',
                                     detected=pipeline['pipeline'], evidence=pipeline.get('evidence', [])))
    shared_info = E.inspect_shared_shader_folder(target, shared_files)
    for c in shared_info['conflicts']:
        if approve_shader_upgrade:
            warnings.append({'code': 'SHARED_SHADER_UPGRADE_APPROVED',
                             'path': c['path'], 'reason': c['reason'], 'filename': c['filename']})
        else:
            blockers.append(_blocker('SHARED_SHADER_UPGRADE_APPROVAL_REQUIRED',
                                     path=c['path'], reason=c['reason'],
                                     detail='existing shared export shader differs from current template; pass --approve-shared-shader-upgrade to upgrade and validate all exported costumes'))
    files, guid_map, existing_shader_names = _scan_target(target)
    allowed_costume_prefix = f'{E.EXPORT_ROOT}/{shared_id}/'
    folder_exists = (target / E.EXPORT_ROOT / shared_id).exists()
    if folder_exists and not overwrite:
        blockers.append(_blocker('OVERWRITE_REQUIRED', path=f'{E.EXPORT_ROOT}/{shared_id}',
                                 detail='export folder already exists; pass --overwrite to replace this costume only'))
    # candidate paths/guids
    cand = E.candidate_paths_for_config(cfg, shared_id, variants, clip_names)
    candidate_paths = cand['paths']
    candidate_guids = cand['guids']
    # parent path conflicts
    for rel in (E.EXPORT_ROOT, f'{E.EXPORT_ROOT}/_Shared', E.SHARED_SHADER_DIR_REL):
        full = target / rel
        if full.exists() and full.is_file():
            blockers.append(_blocker('PATH_COLLISION', path=rel, detail='expected directory but found file'))
    # path/guid collisions of costume candidate against existing target
    for rel in candidate_paths:
        cf = rel.casefold()
        if cf in files:
            existing_rel = files[cf]
            if overwrite and existing_rel.startswith(allowed_costume_prefix):
                continue
            blockers.append(_blocker('PATH_COLLISION', path=rel, existing=existing_rel))
        # parent path collision (a parent component exists as a file)
        parts = rel.split('/')
        for i in range(1, len(parts)):
            parent = '/'.join(parts[:i])
            if parent in ('Assets', E.EXPORT_ROOT, f'{E.EXPORT_ROOT}/{shared_id}'):
                continue
            full = target / parent
            if full.exists() and full.is_file():
                blockers.append(_blocker('PATH_COLLISION', path=rel, existing=parent, detail='parent path is a file'))
                break
    for g, rel in candidate_guids.items():
        if g in guid_map:
            existing_rel = guid_map[g]
            if overwrite and existing_rel.startswith(allowed_costume_prefix):
                continue
            blockers.append(_blocker('GUID_COLLISION', path=rel, guid=g, existing=existing_rel))
    # shared shader fixed GUID collisions (new/updated metas)
    for act in shared_info.get('actions', []):
        if act['action'] == 'reuse':
            continue
        g = E.shared_shader_guid(act['filename'])
        rel = act['path']
        if g in guid_map and guid_map[g] != act['path']:
            blockers.append(_blocker('GUID_COLLISION', path=act['meta_path'], guid=g, existing=guid_map[g]))
        cf = act['meta_path'].casefold()
        if cf in files and files[cf] != act['meta_path'] and act['action'] != 'add_meta':
            blockers.append(_blocker('PATH_COLLISION', path=act['meta_path'], existing=files[cf]))
        cf2 = act['path'].casefold()
        if cf2 in files and files[cf2] != act['path'] and act['action'] == 'add':
            blockers.append(_blocker('PATH_COLLISION', path=act['path'], existing=files[cf2]))
    # shader name collisions with existing shaders outside allowed shared paths
    needed_shader_names = _needed_shader_names_unique(shared_files)
    allowed_existing_shader_prefixes = (E.SHARED_SHADER_DIR_REL + '/',)
    if overwrite:
        allowed_existing_shader_prefixes = allowed_existing_shader_prefixes + (allowed_costume_prefix,)
    for name, fn in needed_shader_names.items():
        for rel in existing_shader_names.get(name, []):
            if any(rel.startswith(pref) for pref in allowed_existing_shader_prefixes):
                if rel.startswith(E.SHARED_SHADER_DIR_REL + '/'):
                    # same shared folder reuse/upgrade path allowed if filename matches
                    if Path(rel).name == fn:
                        continue
                if overwrite and rel.startswith(allowed_costume_prefix):
                    continue
            blockers.append(_blocker('SHADER_NAME_COLLISION', shader_name=name, path=rel,
                                     proposed=f'{E.SHARED_SHADER_DIR_REL}/{fn}'))
    # pipeline blockers dedup
    return {
        'blockers': blockers,
        'warnings': warnings,
        'shared_info': shared_info,
        'candidate': cand,
        'export_folder': f'{E.EXPORT_ROOT}/{shared_id}',
        'pipeline': pipeline,
        'render_pipeline_override_required': pipeline['pipeline'] in ('urp', 'hdrp', 'unknown'),
    }


def _preflight_shared(target: Path, cfg: dict, shared_id: str, variants: dict, *, overwrite: bool,
                      pipeline_info: dict | None = None, allow_urp_hdrp: bool = False) -> dict:
    blockers = []
    warnings = []
    initialized = (target / 'Pipeline/shared_project.json').is_file()
    if target.exists() and any(target.iterdir()) and not initialized:
        blockers.append(_blocker('TARGET_NOT_SHARED_PROJECT', target=str(target),
                                 detail='non-empty target is not an initialized shared project'))
        return {'blockers': blockers, 'warnings': warnings, 'initialized': False}
    if initialized:
        drift = check_project_drift(target)
        if drift['forbidden_changes']:
            sample = ', '.join(f"[{f.get('category')}] {f.get('path')}" for f in drift['forbidden_changes'][:8])
            if len(drift['forbidden_changes']) > 8:
                sample += f" (+{len(drift['forbidden_changes']) - 8} more)"
            blockers.append(_blocker('PROJECT_DRIFT', path=str(target), detail=sample,
                                     forbidden_changes=drift['forbidden_changes']))
        manifests = _read_manifests(target)
        if shared_id in manifests and not overwrite:
            blockers.append(_blocker('OVERWRITE_REQUIRED', path=f'Assets/Characters/{shared_id}',
                                     detail='costume already installed in shared project; pass --overwrite to update it'))
        # verify active material shaders available in shared payload
        active = set(variants['active_variants'])
        needed = E.needed_shared_shader_files(cfg, active)
        shared_payload = json.loads((target / 'Pipeline/shared_project.json').read_text())['shared_payload']
        shared_files_avail = {Path(rel).name for rel in shared_payload if rel.startswith('Assets/CharacterPipeline/Shaders/') and rel.endswith(('.shader', '.cginc'))}
        missing = sorted(set(needed) - shared_files_avail)
        if missing:
            blockers.append(_blocker('SHADER_NAME_COLLISION', detail=f'required shaders not present in shared project: {missing}'))
    return {'blockers': blockers, 'warnings': warnings, 'initialized': initialized}


def _prompt_yes(question: str) -> bool:
    sys.stderr.write(question + ' [y/N]: ')
    sys.stderr.flush()
    try:
        line = sys.stdin.readline()
    except Exception:
        return False
    return line.strip().lower() in ('y', 'yes')


def _parse_inferred_approvals(values: list[str] | None) -> dict:
    out = {}
    for raw in values or []:
        if '=' not in raw:
            raise M15Error(f'invalid --approve-inferred-binding value (expected <material>.<property>=<texture>): {raw}')
        lhs, tex = raw.split('=', 1)
        if '.' not in lhs:
            raise M15Error(f'invalid --approve-inferred-binding value (expected <material>.<property>=<texture>): {raw}')
        mat, prop = lhs.rsplit('.', 1)
        if not mat or not prop or not tex:
            raise M15Error(f'invalid --approve-inferred-binding value: {raw}')
        out[f'{mat}.{prop}'] = tex
    return out


def _save_approved_config(path: Path, draft: dict):
    # validate normalized effective before persisting
    eff = normalize_config(copy.deepcopy(draft), load_defaults())
    validate_config(eff)
    if find_unresolved_human_review(draft):
        _fail('approved config still has unresolved human-review placeholders')
    _save_json_atomic(path, draft)


def _decisions_summary(decisions: dict) -> str:
    lines = [f"Detected profile: {decisions['detected_profile']}",
             f"Variant policy: {decisions['variant_profile_label']} / Base={decisions['base_variant_status']}",
             f"Active variants: {decisions['active_variants']}"]
    if decisions.get('human_choices'):
        lines.append(f"Human choices ({len(decisions['human_choices'])}): " + ', '.join(h['path'] for h in decisions['human_choices']))
    if decisions.get('ignored_bundles'):
        lines.append('Ignored bundles (recognized, not imported): ' + ', '.join(
            f'{name} ({role})' for name, role in decisions['ignored_bundles'].items()))
    if decisions.get('inferred_texture_bindings'):
        lines.append('Inferred texture bindings requiring separate approval:')
        for ov in decisions['inferred_texture_bindings']:
            if ov['requires_human_review']:
                lines.append(f"  - {ov['material']}.{ov['property']} -> {ov['texture']} ({ov['binding_state']}/{ov['source_binding_state']})")
    return '\n'.join(lines)


def add_costume(source, *, project=None, export_to=None, enable_base=False, dry_run=False, overwrite=False,
                yes=False, approve_inferred_bindings=None, allow_urp_hdrp=False, approve_shader_upgrade=False,
                work_dir=None, config_out=None, report_out=None, workspace=None, run_id=None,
                forbidden_tokens=None) -> dict:
    ws = workspace_root(workspace)
    if project is not None and export_to is not None:
        raise M15Error('add requires only one of --project or --export-to')
    if project is None and export_to is None:
        project = ws / 'projects' / 'shared_unity_project'
    profile_info = detect_profile(source)
    source_path = profile_info['source']
    profile = profile_info['profile']
    ignored_files = profile_info.get('ignored_files', [])
    target = _resolve_path(project if project else export_to)
    mode = 'shared' if project is not None else 'export'
    run_id = run_id or f'add_{mode}'
    # lock check before anything
    if target.is_dir():
        try:
            assert_not_locked(target, 'add')
        except SharedProjectError as exc:
            lock_blocker = _blocker('UNITY_LOCKFILE_PRESENT', path='Temp/UnityLockfile', target=str(target))
            if dry_run:
                return {'status': 'BLOCKED', 'operation': 'add', 'mode': mode, 'dry_run': True,
                        'source': _rel_path(source_path), 'profile': profile,
                        'ignored_bundles': profile_info.get('ignored_bundles', {}),
                        'ignored_files': ignored_files,
                        'blockers': [lock_blocker], 'warnings': [], 'no_writes_performed': True,
                        'error': str(exc), 'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED'}
            raise M15Error(str(exc), blockers=[lock_blocker]) from exc
    if not target.exists() and mode == 'export':
        _fail(f'export target directory does not exist: {target}')
    # target shape validation
    if mode == 'export':
        if not target.is_dir():
            _fail(f'export target is not a directory: {target}')
        if target.exists() and any(target.iterdir()) and not (target / 'Assets').is_dir():
            _fail(f'non-empty export target is not a recognizable Unity project (missing Assets/): {target}')
    else:
        if target.exists() and any(target.iterdir()) and not (target / 'Pipeline/shared_project.json').is_file():
            existing = sorted(p.name for p in target.iterdir())[:8]
            _fail(f'non-empty --project target is not an initialized shared project: {target} '
                  f'(existing entries: {existing}; if this is a leftover partial shared-init from a previous failed run, '
                  'remove that directory and retry)')
    pipeline_info = detect_render_pipeline(target) if target.exists() else {'pipeline': 'built-in', 'evidence': ['new target']}
    blockers = []
    warnings = []
    # config path & reuse (workspace-managed by default)
    from character_pipeline.configuration.config_generator import _slug, _asset_prefix
    provisional_id = f"{_slug(source_path.parent.name)}_{_slug(source_path.name)}".replace('-', '_')
    config_path = _resolve_path(config_out) if config_out else default_config_path(target, provisional_id, workspace=ws)
    reused = False
    report_decisions = {}
    draft = None
    effective_cfg = None
    clip_names = []
    pending_init_tmp = None
    pending_init_work = None
    pending_init_parent = None
    pending_init_parent_preexisting = True
    if config_path.is_file():
        effective_cfg = _load_saved_config(config_path, source_path, profile, enable_base, provisional_id)
        reused = True
        # validate enable_base conflict done; hq-only disable base fine
        variants = resolve_variants(effective_cfg)
        # derive clip names from existing target export folder if available
        if mode == 'export':
            adir = target / E.EXPORT_ROOT / provisional_id / 'Animations'
            if adir.is_dir():
                clip_names = sorted(p.stem for p in adir.glob('*.anim'))
        else:
            mpath = target / 'Pipeline/costumes' / f'{provisional_id}.json'
            if mpath.is_file():
                m = json.loads(mpath.read_text())
                clip_names = sorted(Path(rel).stem for rel in m.get('files', {}) if rel.endswith('.anim'))
        overrides = [{'index': i, 'variant': ov.get('variant'), 'material': ov.get('material'),
                      'property': ov.get('property'), 'texture': ov.get('texture_name'),
                      'binding_state': ov.get('binding_state'), 'source_binding_state': ov.get('source_binding_state'),
                      'requires_human_review': False, 'reason': ov.get('reason')}
                     for i, ov in enumerate(effective_cfg['materials'].get('texture_overrides', []) or [])]
        decisions = {
            'detected_profile': profile, 'variant_profile_label': variants['variant_profile_label'],
            'base_variant_status': variants['base_variant_status'], 'active_variants': variants['active_variants'],
            'variant_states': variants['variant_states'],
            'ignored_bundles': dict(sorted(((effective_cfg.get('source') or {}).get('ignored_bundles') or {}).items())),
            'enable_base_requested': enable_base,
            'human_choices': [], 'human_decisions': [],
            'inferred_texture_bindings': overrides, 'forbidden_tokens_review': {},
            'unresolved_human_review_fields': [],
            'reused_approved_config': True,
        }
        shared_id = shared_costume_id(effective_cfg)
    else:
        # Initial draft via init_config into a cache/work-filesystem staging dir (not /tmp
        # tmpfs). The init pass writes one canonical source snapshot (stage 01/02 layout)
        # which is promoted into the final work cache only after blockers/approvals pass.
        tmp_parent = _resolve_path(work_dir) if work_dir else (ws / 'cache')
        tmp_parent_preexisting = tmp_parent.exists()
        tmp_parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix='m15_add_init_', dir=tmp_parent, ignore_cleanup_errors=True)
        try:
            tdir = Path(tmp.name)
            draft_path = tdir / 'draft.json'; report_path = tdir / 'report.json'; init_work = tdir / 'init_work'
            if profile == 'hq-only' and enable_base:
                _fail('Base source is absent (HQ_ONLY); --enable-base is not allowed')
            init_enabled = (['hq', 'base'] if enable_base else ['hq']) if profile == 'standard' else None
            try:
                report = init_config(str(source_path), str(draft_path), report=str(report_path),
                                     work_dir=str(init_work), variant_profile=profile,
                                     enabled_variants=init_enabled, work_layout=WORK_LAYOUT_STAGE_CACHE,
                                     forbidden_tokens=forbidden_tokens)
            except InitConfigError as exc:
                raise M15Error(f'init-config failed: {exc}', details={'ambiguities': exc.ambiguities}) from exc
            draft = read_json(draft_path)
            clip_names = _clip_names_from_report(report)
            draft.setdefault('source', {})
            if profile == 'standard':
                draft['source']['enabled_variants'] = ['hq', 'base'] if enable_base else ['hq']
            # validate draft after variant change
            tmp2 = tdir / 'validated_draft.json'
            write_json(tmp2, draft)
            try:
                effective_cfg = load_config(tmp2)
            except Exception as exc:
                raise M15Error(f'draft config validation failed: {exc}') from exc
            variants = resolve_variants(effective_cfg)
            shared_id = shared_costume_id(effective_cfg)
            decisions = _read_draft_decisions(report, draft, profile, enable_base, variants)
            decisions['reused_approved_config'] = False
            # separate unresolved inferred override reasons from other placeholders
            unresolved = find_unresolved_human_review(draft)
            inferred_paths = {f'materials.texture_overrides[{i}].reason'
                              for i, ov in enumerate(draft.get('materials', {}).get('texture_overrides', []) or [])
                              if '__REQUIRES_HUMAN_REVIEW' in ov.get('reason', '')}
            other_unresolved = [u for u in unresolved if u['path'] not in inferred_paths]
            if other_unresolved:
                blockers.append(_blocker('UNRESOLVED_HUMAN_REVIEW',
                                         paths=[u['path'] for u in other_unresolved],
                                         detail='unresolved non-inferred human-review placeholders must be resolved before add'))
        except BaseException:
            cleanup_tempdir(tmp)
            if not tmp_parent_preexisting:
                try:
                    tmp_parent.rmdir()
                except OSError:
                    pass
            raise
        pending_init_tmp = tmp
        pending_init_work = init_work
        pending_init_parent = tmp_parent
        pending_init_parent_preexisting = tmp_parent_preexisting
    try:
        # config path may differ from provisional if explicit config already loaded? shared_id known
        shared_id = shared_costume_id(effective_cfg)
        if not config_out:
            config_path = default_config_path(target, shared_id, workspace=ws)
        variants = resolve_variants(effective_cfg)
        ignored_bundles = dict(sorted(((effective_cfg.get('source') or {}).get('ignored_bundles') or {}).items()))
        approvals = _parse_inferred_approvals(approve_inferred_bindings)
        # unresolved inferred bindings
        unresolved_inferred = []
        if draft is not None:
            for i, ov in enumerate(draft.get('materials', {}).get('texture_overrides', []) or []):
                if '__REQUIRES_HUMAN_REVIEW' in ov.get('reason', ''):
                    key = f"{ov['material']}.{ov['property']}"
                    unresolved_inferred.append({'index': i, 'key': key, 'material': ov['material'],
                                                'property': ov['property'], 'texture': ov['texture_name'], 'ov': ov})
                    if key in approvals and approvals[key] != ov['texture_name']:
                        blockers.append(_blocker('INFERRED_BINDING_APPROVAL_MISMATCH', binding=key,
                                                 approved=approvals[key], proposed=ov['texture_name']))
        # dry-run inferred missing blocker (if not supplied approvals)
        if dry_run and unresolved_inferred:
            missing_appr = [x for x in unresolved_inferred if x['key'] not in approvals]
            if missing_appr:
                blockers.append(_blocker('INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED',
                                         bindings=[{'binding': x['key'], 'texture': x['texture']} for x in missing_appr],
                                         detail='inferred texture bindings need separate explicit approval (--approve-inferred-binding)'))
        # target preflight
        active = set(variants['active_variants'])
        if mode == 'export':
            try:
                shared_files = E.needed_shared_shader_files(effective_cfg, active)
            except Exception as exc:
                raise M15Error(str(exc)) from exc
            preflight = _preflight_export(target, effective_cfg, shared_id, variants, shared_files, clip_names,
                                          overwrite=overwrite, approve_shader_upgrade=approve_shader_upgrade,
                                          allow_urp_hdrp=allow_urp_hdrp)
            blockers.extend(preflight['blockers']); warnings.extend(preflight['warnings'])
        else:
            if pipeline_info['pipeline'] in ('urp', 'hdrp', 'unknown'):
                if allow_urp_hdrp:
                    warnings.append({'code': 'RENDER_PIPELINE_OVERRIDE', 'detected': pipeline_info['pipeline'],
                                     'evidence': pipeline_info.get('evidence', [])})
                else:
                    blockers.append(_blocker('URP_HDRP_PROJECT' if pipeline_info['pipeline'] in ('urp', 'hdrp') else 'UNKNOWN_RENDER_PIPELINE',
                                             detected=pipeline_info['pipeline'], evidence=pipeline_info.get('evidence', [])))
            preflight = _preflight_shared(target, effective_cfg, shared_id, variants, overwrite=overwrite)
            blockers.extend(preflight['blockers']); warnings.extend(preflight['warnings'])
        # dry-run / normal blocker handling
        if blockers:
            if dry_run:
                return {'status': 'BLOCKED', 'operation': 'add', 'mode': mode, 'dry_run': True,
                        'source': _rel_path(source_path), 'profile': profile, 'costume_id': shared_id,
                        'ignored_bundles': ignored_bundles, 'ignored_files': ignored_files,
                        'decisions': decisions, 'blockers': blockers, 'warnings': warnings,
                        'pipeline': pipeline_info, 'no_writes_performed': True,
                        'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED'}
            parts = []
            for b in blockers:
                primary = str(b.get('path') or b.get('key') or b.get('detail') or '')
                detail = str(b.get('detail') or '')
                text = b.get('code', '') + ':' + primary
                if detail and detail != primary:
                    text += ' (' + detail + ')'
                parts.append(text)
            raise M15Error('add blocked: ' + '; '.join(parts),
                           blockers=blockers, details={'decisions': decisions})
        if dry_run:
            return {'status': 'PLAN', 'operation': 'add', 'mode': mode, 'dry_run': True,
                    'source': _rel_path(source_path), 'profile': profile, 'costume_id': shared_id,
                    'ignored_bundles': ignored_bundles, 'ignored_files': ignored_files,
                    'decisions': decisions, 'blockers': [], 'warnings': warnings,
                    'pipeline': pipeline_info, 'export_folder': preflight.get('export_folder'),
                    'would_write': preflight.get('candidate', {}).get('paths', []) if mode == 'export' else [f'Assets/Characters/{shared_id}/**'],
                    'shared_shader_actions': [
                        {k: v for k, v in a.items() if k not in ('data', 'meta')}
                        for a in (preflight.get('shared_info', {}).get('actions', []) if mode == 'export' else [])
                    ],
                    'approved_config_path': _rel_path(config_path) if config_path.exists() else None,
                    'config_out_path': _rel_path(config_path), 'no_writes_performed': True,
                    'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED'}
        # show decisions to stderr; general confirmation
        sys.stderr.write(f"add costume: {effective_cfg['character']['name']} / {effective_cfg['costume']['name']} ({shared_id})\n")
        sys.stderr.write(_decisions_summary(decisions) + '\n')
        if not reused:
            if not yes and not _prompt_yes('Proceed with add?'):
                raise M15Error('add cancelled: general confirmation not given', blockers=[_blocker('CONFIRMATION_REQUIRED')])
        # inferred approvals separate (only when unresolved)
        approved_bindings = []
        if draft is not None and unresolved_inferred:
            for item in unresolved_inferred:
                key = item['key']; tex = item['texture']
                if key in approvals:
                    if approvals[key] != tex:
                        _fail(f'approved texture mismatch for {key}: {approvals[key]} != proposed {tex}')
                else:
                    if not _prompt_yes(f"Approve inferred texture binding {key} -> {tex}?"):
                        raise M15Error(f'add cancelled: inferred texture binding not approved: {key} -> {tex}',
                                       blockers=[_blocker('INFERRED_TEXTURE_BINDING_APPROVAL_REQUIRED', binding=key, texture=tex)])
                item['ov']['reason'] = (
                    f"Human-approved inferred texture binding: {key} -> {tex} "
                    f"(binding_state INFERRED; source_binding_state SOURCE_UNSET; approved by user)")
                approved_bindings.append({'binding': key, 'texture': tex})
            # revalidate draft after reason updates
            tmp_validate = config_path.parent / (
                f'.{config_path.name}.{os.getpid()}.{uuid.uuid4().hex}.validate.tmp')
            try:
                tmp_validate.parent.mkdir(parents=True, exist_ok=True)
                tmp_validate.write_text(json.dumps(draft, indent=2, sort_keys=True) + '\n')
                effective_cfg = load_config(tmp_validate)
            except Exception as exc:
                raise M15Error(f'approved config validation failed: {exc}') from exc
            finally:
                try:
                    if tmp_validate.exists():
                        tmp_validate.unlink()
                except OSError:
                    pass
            variants = resolve_variants(effective_cfg)
        if find_unresolved_human_review(effective_cfg):
            _fail('unresolved human-review placeholders remain after approvals')
        # persist approved config outside target project (unless reusing existing same file)
        if draft is None:
            # reused config: preserve existing file unchanged
            pass
        else:
            _save_approved_config(config_path, draft)
        if not config_path.is_file():
            raise M15Error(f'approved config was not saved: {config_path}')
        if pending_init_tmp is not None and pending_init_work.is_dir():
            final_work_dir = (_resolve_path(work_dir) if work_dir
                              else ensure_workspace(ws) / 'cache' / shared_id / run_id)
            if (pending_init_work / SOURCE_SNAPSHOT_FILENAME).is_file():
                promote_source_snapshot(pending_init_work, final_work_dir)
    finally:
        if pending_init_tmp is not None:
            cleanup_tempdir(pending_init_tmp)
            pending_init_tmp = None
            pending_init_work = None
            if pending_init_parent is not None and not pending_init_parent_preexisting:
                try:
                    pending_init_parent.rmdir()
                except OSError:
                    pass
    # execution
    if mode == 'shared':
        ensure_workspace(ws)
        if not (target / 'Pipeline/shared_project.json').is_file():
            init_shared_project(target, workspace=ws)
        try:
            result = shared_sync(target, str(config_path), work_dir=_resolve_path(work_dir) if work_dir else None,
                                 plan=False, reuse_work_dir=True, use_m15_runtime_clips=True,
                                 workspace=ws, run_id=run_id)
        except SharedProjectError as exc:
            raise M15Error(str(exc), details={'blockers': getattr(exc, 'differences', [])}) from exc
        out = {
            'status': result.get('status'), 'operation': 'add', 'mode': 'shared', 'dry_run': False,
            'source': _rel_path(source_path), 'profile': profile, 'costume_id': shared_id,
            'ignored_bundles': ignored_bundles, 'ignored_files': ignored_files,
            'approved_config_path': _rel_path(config_path), 'reused_approved_config': reused,
            'decisions': decisions, 'approvals': approved_bindings, 'warnings': warnings,
            'pipeline': pipeline_info, 'shared_sync': result,
            'validation': result.get('validation'),
            'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED',
            'local_use_only_notice': 'Extracted assets are for local use only. Do not publish or redistribute them.',
        }
    else:
        # full export transaction
        out = _execute_export(target, effective_cfg, shared_id, variants, profile, source_path, config_path,
                              reused, decisions, approved_bindings, warnings, pipeline_info, preflight,
                              overwrite=overwrite, approve_shader_upgrade=approve_shader_upgrade,
                              work_dir=work_dir, workspace=ws, run_id=run_id)
    run_default = ensure_workspace(ws) / 'runs' / shared_id / run_id
    if report_out:
        out['report_path'] = _rel_path(_resolve_path(report_out))
        _save_json_atomic(_resolve_path(report_out), out)
        if out.get('validation'):
            vpath = _resolve_path(report_out).with_name('validation.json')
            _save_json_atomic(vpath, out['validation'])
    else:
        run_default.mkdir(parents=True, exist_ok=True)
        _save_json_atomic(run_default / 'report.json', out)
        if out.get('validation'):
            _save_json_atomic(run_default / 'validation.json', out['validation'])
        out['report_path'] = _rel_path(run_default / 'report.json')
    return out


def _backup_file(target: Path, rel: str, backup_root: Path):
    src = target / rel
    if src.is_file():
        dst = backup_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def _restore_backup_file(target: Path, rel: str, backup_root: Path):
    src = backup_root / rel
    dst = target / rel
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    elif dst.is_file():
        dst.unlink()


@contextmanager
def _export_candidate_staging_dir(ws: Path, shared_id: str):
    parent = ensure_workspace(ws) / 'cache' / shared_id
    parent.mkdir(parents=True, exist_ok=True)
    staging = parent / f'.export_candidate_{os.getpid()}_{uuid.uuid4().hex}'
    staging.mkdir(parents=True)
    try:
        yield staging
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _materialize_export_candidate(candidate: dict, staging_dir: Path) -> None:
    """Ensure every candidate record is present in staging, even for mocked/legacy candidates."""
    for rel, rec in sorted((candidate.get('files') or {}).items()):
        dst = Path(staging_dir) / rel
        if rec.get('content') is not None:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(rec['content'])
        elif not dst.is_file():
            raise M15Error(f'candidate export file missing from staging: {rel}',
                           blockers=[_blocker('CANDIDATE_STAGING_MISSING', path=rel)])


def _scan_staged_export_candidate(staging_dir: Path) -> dict:
    paths = []
    guids = {}
    duplicate_guids = []
    for p in sorted(Path(staging_dir).rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(staging_dir).as_posix()
        paths.append(rel)
        if p.suffix == '.meta':
            g = E._extract_guid(p.read_text(encoding='utf-8', errors='replace'))
            if g:
                if g in guids:
                    duplicate_guids.append({'guid': g, 'paths': [guids[g], rel]})
                else:
                    guids[g] = rel
    return {'paths': paths, 'guids': guids, 'duplicate_guids': duplicate_guids}


def _preflight_staged_export(target: Path, shared_id: str, staged: dict, *, overwrite: bool) -> list[dict]:
    target = Path(target)
    blockers = []
    files, guid_map, shader_names = _scan_target(target)
    allowed_prefix = f'{E.EXPORT_ROOT}/{shared_id}/'
    for rel in (E.EXPORT_ROOT, f'{E.EXPORT_ROOT}/_Shared', E.SHARED_SHADER_DIR_REL):
        full = target / rel
        if full.exists() and full.is_file():
            blockers.append(_blocker('PATH_COLLISION', path=rel, detail='expected directory but found file'))
    for rel in staged['paths']:
        cf = rel.casefold()
        if cf in files:
            existing_rel = files[cf]
            if overwrite and existing_rel.startswith(allowed_prefix):
                pass
            else:
                blockers.append(_blocker('PATH_COLLISION', path=rel, existing=existing_rel))
        parts = rel.split('/')
        for i in range(1, len(parts)):
            parent = '/'.join(parts[:i])
            if parent in ('Assets', E.EXPORT_ROOT, f'{E.EXPORT_ROOT}/{shared_id}'):
                continue
            full = target / parent
            if full.exists() and full.is_file():
                blockers.append(_blocker('PATH_COLLISION', path=rel, existing=parent,
                                         detail='parent path is a file'))
                break
    for g, rel in sorted(staged['guids'].items()):
        if g in guid_map:
            existing_rel = guid_map[g]
            if overwrite and existing_rel.startswith(allowed_prefix):
                continue
            blockers.append(_blocker('GUID_COLLISION', path=rel, guid=g, existing=existing_rel))
    for dup in staged.get('duplicate_guids', []):
        blockers.append(_blocker('DUPLICATE_CANDIDATE_GUID', path=dup['paths'][1], guid=dup['guid'],
                                 existing=dup['paths'][0]))
    return blockers


def _atomic_copy_staged(path: Path, src: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    try:
        with Path(src).open('rb') as fsrc, tmp.open('wb') as fdst:
            while True:
                chunk = fsrc.read(1 << 20)
                if not chunk:
                    break
                fdst.write(chunk)
        tmp.replace(path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _execute_export(target: Path, cfg: dict, shared_id: str, variants: dict, profile: str, source_path: Path,
                    config_path: Path, reused: bool, decisions: dict, approvals: list, warnings: list,
                    pipeline_info: dict, preflight: dict, *, overwrite: bool, approve_shader_upgrade: bool,
                    work_dir=None, workspace=None, run_id='add_export') -> dict:
    target = Path(target).resolve()
    ws = workspace_root(workspace)
    pre_state = target_state_digest(target, ignore_top_dirs=UNITY_IGNORED_STATE_DIRS)
    if work_dir is None:
        work_dir = ensure_workspace(ws) / 'cache' / shared_id / run_id
    else:
        work_dir = _resolve_path(work_dir)
    work_info = _prepare_work(cfg, work_dir, reuse=True)
    shared_files = E.needed_shared_shader_files(cfg, set(variants['active_variants']))
    shared_info = E.inspect_shared_shader_folder(target, shared_files)
    if shared_info['conflicts'] and not approve_shader_upgrade:
        _fail('shared shader content differs and upgrade not approved: ' + json.dumps(shared_info['conflicts'], ensure_ascii=False))
    with _export_candidate_staging_dir(ws, shared_id) as staging_dir:
        candidate = E.build_export_candidate(cfg, work_dir, shared_id, variants, shared_files,
                                             runtime_clips=True, staging_dir=staging_dir)
        _materialize_export_candidate(candidate, staging_dir)
        staged = _scan_staged_export_candidate(staging_dir)
        candidate_paths = sorted(staged['paths'])
        try:
            with project_lock(target, 'add-export', workspace=workspace) as _lock_meta:
                try:
                    assert_not_locked(target, 'add export')
                except SharedProjectError as exc:
                    raise M15Error(str(exc), blockers=[_blocker('UNITY_LOCKFILE_PRESENT', path='Temp/UnityLockfile', target=str(target))]) from exc
                current_state = target_state_digest(target, ignore_top_dirs=UNITY_IGNORED_STATE_DIRS)
                if current_state != pre_state:
                    raise M15Error(
                        'TARGET_CHANGED_DURING_PRECOMPUTE: export target changed while candidate was being prepared; rerun add',
                        blockers=[_blocker('TARGET_CHANGED_DURING_PRECOMPUTE', target=str(target))])
                shared_info = E.inspect_shared_shader_folder(target, shared_files)
                if shared_info['conflicts'] and not approve_shader_upgrade:
                    _fail('shared shader content differs and upgrade not approved: ' + json.dumps(shared_info['conflicts'], ensure_ascii=False))
                # Full preflight against the actual staged candidate manifest before deleting anything.
                preflight_blockers = _preflight_staged_export(target, shared_id, staged, overwrite=overwrite)
                if preflight_blockers:
                    raise M15Error(
                        'add export candidate preflight failed: ' + json.dumps(preflight_blockers, ensure_ascii=False),
                        blockers=preflight_blockers, details={'preflight': preflight_blockers, 'candidate_paths': candidate_paths})
                # Backup area outside target, on the same filesystem as target (never /tmp tmpfs).
                backup_root = Path(tempfile.mkdtemp(prefix='.m15_export_backup_', dir=target.parent))
                existing_folder = target / E.EXPORT_ROOT / shared_id
                had_existing_folder = existing_folder.exists()
                try:
                    # Complete all backup copies before touching target state.
                    if had_existing_folder:
                        shutil.copytree(existing_folder, backup_root / 'costume')
                    shared_actions = list(shared_info['actions'])
                    for c in shared_info.get('conflicts', []):
                        if approve_shader_upgrade:
                            shared_actions.append({'path': c['path'], 'meta_path': c['meta_path'], 'filename': c['filename'],
                                                   'reason': c['reason'], 'data': c['data'], 'meta': c['meta'],
                                                   'action': 'update'})
                    shared_existing = {}
                    for act in shared_actions:
                        for rel in (act['path'], act['meta_path']):
                            existed = (target / rel).is_file()
                            shared_existing[rel] = existed
                            if existed:
                                _backup_file(target, rel, backup_root)
                except BaseException:
                    shutil.rmtree(backup_root, ignore_errors=True)
                    raise
                try:
                    # apply shared shader files
                    shared_added = []; shared_upgraded = []; shared_reused = []
                    for act in shared_actions:
                        rel = act['path']; mrel = act['meta_path']; action = act['action']
                        if action == 'reuse':
                            shared_reused.append(rel); continue
                        p = target / rel; mp = target / mrel
                        existed = p.is_file()
                        p.parent.mkdir(parents=True, exist_ok=True)
                        if not existed:
                            p.write_bytes(act['data']); shared_added.append(rel)
                        else:
                            if p.read_bytes() != act['data']:
                                p.write_bytes(act['data']); shared_upgraded.append(rel)
                            else:
                                shared_reused.append(rel)
                        mp.parent.mkdir(parents=True, exist_ok=True)
                        mp.write_text(act['meta'], encoding='utf-8')
                    # shared upgrade validation of all existing exported costumes before new costume if upgraded
                    if shared_upgraded:
                        pre_val = E.validate_exported_project(target)
                        if pre_val['status'] != 'PASSED':
                            raise M15Error('shared shader upgrade validation failed for existing exported costumes', details=pre_val)
                    # write costume folder only inside target export folder from the staged candidate
                    if existing_folder.exists():
                        shutil.rmtree(existing_folder)
                    for rel in candidate_paths:
                        _atomic_copy_staged(target / rel, staging_dir / rel)
                    validation = E.validate_exported_project(target)
                    if validation['status'] != 'PASSED':
                        raise M15Error('export validation failed', details={'validation': validation})
                    # ensure all files are inside allowed export paths
                    # (our writer only targets costume folder and _Shared/Shaders; snapshot tests assert external untouched)
                except Exception:
                    # rollback target costume folder
                    if existing_folder.exists():
                        shutil.rmtree(existing_folder, ignore_errors=True)
                    if had_existing_folder and (backup_root / 'costume').exists():
                        shutil.copytree(backup_root / 'costume', existing_folder)
                    # rollback shared files (restore pre-existing, remove newly added)
                    for act in shared_actions:
                        if act['action'] == 'reuse':
                            continue
                        for rel in (act['path'], act['meta_path']):
                            if shared_existing.get(rel):
                                _restore_backup_file(target, rel, backup_root)
                            elif (target / rel).is_file():
                                (target / rel).unlink()
                    raise
                finally:
                    shutil.rmtree(backup_root, ignore_errors=True)
                return {
                    'status': 'PASSED', 'operation': 'add', 'mode': 'export', 'dry_run': False,
                    'source': _rel_path(source_path), 'profile': profile, 'costume_id': shared_id,
                    'variant_profile_label': variants['variant_profile_label'],
                    'base_variant_status': variants['base_variant_status'],
                    'active_variants': variants['active_variants'], 'variant_states': variants['variant_states'],
                    'approved_config_path': _rel_path(config_path), 'reused_approved_config': reused,
                    'decisions': decisions, 'approvals': approvals, 'warnings': warnings,
                    'ignored_bundles': dict(sorted(((cfg.get('source') or {}).get('ignored_bundles') or {}).items())),
                    'ignored_files': source_ignored_files(source_path),
                    'pipeline': pipeline_info, 'render_pipeline_override': any(w.get('code') == 'RENDER_PIPELINE_OVERRIDE' for w in warnings),
                    'target': _rel_path(target), 'export_folder': f'{E.EXPORT_ROOT}/{shared_id}',
                    'exported_files': candidate_paths,
                    'exported_file_count': len(candidate_paths),
                    'models': sorted(candidate['models']), 'material_count': len(candidate['materials']),
                    'texture_count': len(candidate['textures']), 'animation_count': len(candidate['animations']),
                    'shared_shaders': {
                        'folder': E.SHARED_SHADER_DIR_REL,
                        'files': sorted(shared_files),
                        'added': shared_added, 'upgraded': shared_upgraded, 'reused': shared_reused,
                        'upgrade_approved': bool(shared_upgraded and approve_shader_upgrade),
                    },
                    'fbx_materials': {
                        'mode': 'externalObjects remap only; no embedded textures; no postprocessor/C# copied',
                        'external_remap_only': True,
                        'embedded_textures': False,
                        'postprocessor_copied': False,
                        'models': {rel: {'material_slots': m['material_slots'],
                                         'body_material_names': m.get('body_material_names', []),
                                         'guid': m['guid'], 'variant': m['variant'],
                                         'source_fbx_sha256': m.get('source_fbx_sha256')}
                                   for rel, m in sorted(candidate['models'].items())},
                    },
                    'animations': {
                        'runtime_curves': True,
                        'clip_count': len(candidate['animations']),
                        'writer': 'M15 runtime m_FloatCurves + editor mirror + canonical generic bindings',
                    },
                    'validation': validation,
                    'allow_urp_hdrp_override': bool(pipeline_info['pipeline'] in ('urp', 'hdrp', 'unknown') and warnings),
                    'unity_checks': 'NOT_TESTED', 'visual_checks': 'NOT_TESTED',
                    'local_use_only_notice': 'Extracted assets are for local use only. Do not publish or redistribute them.',
                }
        except ProjectLockError as exc:
            raise M15Error(str(exc), blockers=[_blocker('PROJECT_BUSY', target=str(target), lock_path=exc.lock_path,
                                            detail='another character_pipeline process holds the target lock')]) from exc
