"""Candidate stage work cache, source snapshot markers and cache keys."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

from character_pipeline.core import fingerprint as FP
from character_pipeline.configuration.config import configured_variants
from character_pipeline.core.util import ROOT, resolve_config_source_root, json_hash, read_json, sha256_file, write_json, pipeline_source_dir, read_text_path, write_text_path, remove_tree
from character_pipeline.shared.shared_common import CANDIDATE_WORK_PROFILE, CANDIDATE_WORK_STAGES, SOURCE_SNAPSHOT_FILENAME, SOURCE_SNAPSHOT_SCHEMA_VERSION, SharedProjectError, WORK_CACHE_SCHEMA_VERSION

def _pipeline_code_digest() -> str:
    return FP.pipeline_code_digest(pipeline_source_dir())


def source_snapshot_manifest(source_abs: Path, expected_bundles, *, variant_profile: str = 'standard',
                             file_hashes: dict | None = None) -> dict:
    """Deterministic identity of an extracted/jsonDump source snapshot.

    Layout: stages/01_discovery/extracted/character + stages/02_analysis/dumps/character.
    """
    source_abs = Path(source_abs).resolve()
    if file_hashes is None:
        hashes = {}
        for p in sorted(source_abs.glob('*.unity3d'), key=lambda item: item.name):
            hashes[p.name] = {'size_bytes': p.stat().st_size, 'sha256': sha256_file(p)}
    else:
        hashes = {
            name: {'size_bytes': rec['size_bytes'], 'sha256': rec['sha256']}
            for name, rec in sorted(file_hashes.items())
        }
    try:
        source_rel = source_abs.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        source_rel = str(source_abs)
    return {
        'schema_version': SOURCE_SNAPSHOT_SCHEMA_VERSION,
        'work_profile': CANDIDATE_WORK_PROFILE,
        'variant_profile': variant_profile,
        'source_root': source_rel,
        'expected_bundles': sorted(expected_bundles),
        'source_files': hashes,
    }


def _source_snapshot_ready(cfg: dict, work_dir: Path) -> bool:
    marker = work_dir / SOURCE_SNAPSHOT_FILENAME
    if not marker.is_file():
        return False
    try:
        actual = read_json(marker)
        source_abs = resolve_config_source_root(cfg, 'source_root').resolve()
        expected_bundles = sorted(cfg['source']['expected_bundles'])
        expected = source_snapshot_manifest(
            source_abs, expected_bundles,
            variant_profile=cfg['source'].get('variant_profile') or 'standard')
    except Exception:
        return False
    if actual != expected:
        return False
    stage01 = work_dir / 'stages/01_discovery'
    dumps_root = work_dir / 'stages/02_analysis/dumps/character'
    extracted_root = stage01 / 'extracted/character'
    if not (stage01 / 'inspect_character.json').is_file() or not (stage01 / 'extract_character.json').is_file():
        return False
    for name in expected_bundles:
        if not (extracted_root / name).is_file():
            return False
        if not (dumps_root / Path(name).stem).is_dir():
            return False
    return True


def _clear_seeded_candidate_outputs(work_dir: Path):
    """Clear stale stage outputs while preserving the seeded source snapshot artifacts."""
    for rel in ('stages/03_geometry', 'stages/04_materials', 'stages/05_animation'):
        p = work_dir / rel
        if p.exists():
            remove_tree(p)
    for rel in ('stages/01_discovery/discovery.json', 'stages/01_discovery/status.json',
                'stages/02_analysis/analysis.json', 'stages/02_analysis/status.json',
                'stages_cache.json'):
        p = work_dir / rel
        if p.is_file():
            p.unlink()


def _rewrite_embedded_paths(text: str, old_prefix: str, new_prefix: str) -> str:
    """Rewrite raw and JSON-escaped occurrences of a moved path prefix."""
    updated = text
    for old_form, new_form in (
            (old_prefix, new_prefix),
            (json.dumps(old_prefix)[1:-1], json.dumps(new_prefix)[1:-1])):
        if old_form:
            updated = updated.replace(old_form, new_form)
    return updated


def promote_source_snapshot(staging_work_dir: Path, final_work_dir: Path):
    """Move a staged source snapshot into the final candidate work directory.

    Existing final work contents are replaced (cache-miss semantics). Any absolute
    staging paths embedded in stage-01 report/log files are rewritten to the final path.
    """
    staging = Path(staging_work_dir).resolve()
    final = Path(final_work_dir).resolve()
    if staging == final:
        return
    if not staging.is_dir():
        raise SharedProjectError(f'source snapshot staging directory is missing: {staging}')
    final.mkdir(parents=True, exist_ok=True)
    staging_parents = set(staging.parents)
    for child in list(final.iterdir()):
        if child == staging or child in staging_parents:
            continue
        if child.is_dir() and not child.is_symlink():
            remove_tree(child)
        else:
            child.unlink()
    for child in list(staging.iterdir()):
        dest = final / child.name
        if dest.exists():
            if dest.is_dir() and not dest.is_symlink():
                remove_tree(dest)
            else:
                dest.unlink()
        shutil.move(str(child), str(dest))
    staging.rmdir()
    old_prefix = str(staging)
    new_prefix = str(final)
    for rel_root in ('stages/01_discovery', 'logs/01_discovery', 'logs/02_analysis'):
        root = final / rel_root
        if not root.is_dir():
            continue
        for p in sorted(root.rglob('*')):
            if not p.is_file() or p.suffix.lower() not in ('.json', '.log', '.txt'):
                continue
            try:
                text = read_text_path(p, encoding='utf-8')
            except (UnicodeDecodeError, OSError):
                continue
            updated = _rewrite_embedded_paths(text, old_prefix, new_prefix)
            if updated != text:
                write_text_path(p, updated, encoding='utf-8')


def _stage_code_hash(*rel_paths: str) -> str:
    base = pipeline_source_dir()
    paths = []
    for rel in rel_paths:
        candidate = base / rel
        if not candidate.is_file() and rel.startswith('src/character_pipeline/'):
            candidate = Path(__file__).resolve().parents[1] / rel[len('src/character_pipeline/'):]
        paths.append(candidate)
    return FP.file_group_hash(paths)


def _payload_hash(work_dir: Path, rel: str, *, suffix: str | None = None,
                  cache: dict | None = None) -> str | None:
    cache_key = (rel, suffix)
    if cache is not None and cache_key in cache:
        return cache[cache_key]
    root = work_dir / rel
    entries = []
    if root.is_dir():
        for p in sorted(root.rglob('*')):
            if not p.is_file():
                continue
            if suffix is not None and p.suffix.lower() != suffix:
                continue
            entries.append({'path': p.relative_to(root).as_posix(),
                            'size': p.stat().st_size, 'sha256': sha256_file(p)})
    value = json_hash(entries) if entries else None
    if cache is not None:
        cache[cache_key] = value
    return value


def _stage_required_artifacts(cfg: dict, sid: str) -> list[str]:
    expected = sorted((cfg.get('source') or {}).get('expected_bundles') or [])
    if sid == '01_discovery':
        return ['stages/01_discovery/discovery.json'] + [
            f'stages/01_discovery/extracted/character/{name}' for name in expected]
    if sid == '02_analysis':
        return ['stages/02_analysis/analysis.json'] + [
            f'stages/02_analysis/dumps/character/{Path(name).stem}' for name in expected]
    if sid == '03_geometry':
        out = [
            'stages/03_geometry/geometry.json',
            'stages/03_geometry/armature.json',
            'stages/03_geometry/skinning.json',
            'stages/03_geometry/fbx_exports.json',
        ]
        prefixes = (cfg.get('geometry') or {}).get('variant_prefixes') or {}
        for variant in configured_variants(cfg):
            prefix = prefixes.get(variant)
            if prefix:
                out.append(f'stages/03_geometry/fbx/{prefix}_Integrated_{variant.upper()}.fbx')
                out.append(f'stages/03_geometry/combined_blend/{prefix}.blend')
        return out
    if sid == '04_materials':
        return [
            'stages/04_materials/materials.json',
            'stages/04_materials/material_slot_mapping.json',
            'stages/04_materials/texture_mapping.json',
            'stages/04_materials/shader_analysis.json',
            'stages/04_materials/proposed_unity',
        ]
    if sid == '05_animation':
        return [
            'stages/05_animation/ANIMATION_INVENTORY.json',
            'stages/05_animation/ANIMATION_MAPPING.json',
            'stages/05_animation/animation_validation.json',
            'stages/05_animation/unity_animations/manifest.json',
            'stages/05_animation/unity_animations/facial_pose_data.json',
        ]
    return []


def _stage_cache_key(cfg: dict, work_dir: Path, sid: str, *, manifest: FP.SourceManifest,
                     identities: dict, payload_cache: dict | None = None) -> str:
    base = {'schema_version': WORK_CACHE_SCHEMA_VERSION,
            'work_profile': CANDIDATE_WORK_PROFILE, 'stage': sid}
    if sid == '01_discovery':
        inputs = {
            'source_manifest': manifest.digest(),
            'unity_bundle_inspector': identities['unity_bundle_inspector'],
            'config': {'run_name': cfg.get('run_name'), 'source': cfg.get('source')},
            'code': _stage_code_hash('src/character_pipeline/stages/discovery.py',
                                     'src/character_pipeline/core/util.py'),
        }
    elif sid == '02_analysis':
        p1 = _payload_hash(work_dir, 'stages/01_discovery/extracted/character', cache=payload_cache)
        inputs = {
            'stage01_payload': p1,
            'assetstudio': identities['assetstudio'],
            'dotnet': identities['dotnet'],
            'config': {'source': cfg.get('source')},
            'source_manifest': manifest.digest(),
            'code': _stage_code_hash('src/character_pipeline/stages/analysis.py',
                                     'src/character_pipeline/core/util.py'),
        }
    elif sid == '03_geometry':
        p1 = _payload_hash(work_dir, 'stages/01_discovery/extracted/character', cache=payload_cache)
        inputs = {
            'stage01_payload': p1,
            'assetstudio': identities['assetstudio'],
            'blender_primary': identities['blender_primary'],
            'blender_geometry_templates': identities['blender_geometry_templates'],
            'config': {k: cfg.get(k) for k in ('run_name', 'source', 'geometry', 'armature')},
            'code': _stage_code_hash('src/character_pipeline/stages/geometry.py',
                                     'src/character_pipeline/configuration/config.py',
                                     'src/character_pipeline/core/util.py'),
        }
    elif sid == '04_materials':
        p1 = _payload_hash(work_dir, 'stages/01_discovery/extracted/character', cache=payload_cache)
        p2 = _payload_hash(work_dir, 'stages/02_analysis/dumps/character', suffix='.json',
                           cache=payload_cache)
        inputs = {
            'stage01_payload': p1,
            'stage02_dumps': p2,
            'assetstudio': identities['assetstudio'],
            'dotnet': identities['dotnet'],
            'shader_templates': identities['shader_templates'],
            'config': {k: cfg.get(k) for k in ('run_name', 'character', 'costume', 'names',
                                               'source', 'geometry', 'materials', 'unity')},
            'code': _stage_code_hash('src/character_pipeline/stages/materials.py',
                                     'src/character_pipeline/source/shader_registry.py',
                                     'src/character_pipeline/configuration/config.py',
                                     'src/character_pipeline/core/util.py'),
        }
    elif sid == '05_animation':
        p2 = _payload_hash(work_dir, 'stages/02_analysis/dumps/character', suffix='.json',
                           cache=payload_cache)
        inputs = {
            'stage02_dumps': p2,
            'config': {k: cfg.get(k) for k in ('run_name', 'character', 'costume', 'names',
                                               'source', 'geometry', 'animation')},
            'code': _stage_code_hash('src/character_pipeline/stages/animation.py',
                                     'src/character_pipeline/source/source_anim.py',
                                     'src/character_pipeline/source/source_geom.py',
                                     'src/character_pipeline/configuration/config.py',
                                     'src/character_pipeline/core/util.py'),
        }
    else:
        raise SharedProjectError(f'unknown candidate stage for cache key: {sid}')
    return json_hash({**base, 'inputs': inputs})


def _artifact_present(work_dir: Path, rel: str) -> bool:
    if not isinstance(rel, str) or not rel:
        return False
    p = work_dir / rel
    if p.is_file():
        return True
    if p.is_dir():
        return any(child.is_file() for child in p.rglob('*'))
    return False


def _stage_status_passed(work_dir: Path, sid: str) -> bool:
    p = work_dir / 'stages' / sid / 'status.json'
    if not p.is_file():
        return False
    try:
        data = read_json(p)
    except Exception:
        return False
    return isinstance(data, dict) and data.get('status') == 'PASSED'


def _stage_artifacts_ok(work_dir: Path, cfg: dict, sid: str, marker: dict) -> bool:
    artifacts = marker.get('artifacts') if isinstance(marker, dict) else None
    if isinstance(artifacts, dict) and isinstance(artifacts.get(sid), list):
        rels = artifacts[sid]
    else:
        rels = _stage_required_artifacts(cfg, sid)
    return all(_artifact_present(work_dir, rel) for rel in rels)


def _overall_cache_hit(marker_data: dict, work_dir: Path, cfg: dict, key: str, stage_ids: list[str]) -> bool:
    if marker_data.get('schema_version') != WORK_CACHE_SCHEMA_VERSION:
        return False
    if marker_data.get('work_profile') != CANDIDATE_WORK_PROFILE:
        return False
    if marker_data.get('cache_key') != key:
        return False
    for sid in stage_ids:
        if not _stage_status_passed(work_dir, sid):
            return False
        if not _stage_artifacts_ok(work_dir, cfg, sid, marker_data):
            return False
    return True


def _work_cache_key(cfg: dict, *, source_manifest: FP.SourceManifest | None = None,
                    tool_identities: dict | None = None, tool_cache: FP.ToolHashCache | None = None,
                    schema_version: int | None = None, work_profile: str | None = None,
                    candidate_stages: tuple[str, ...] | None = None) -> str:
    clean = copy.deepcopy({k: v for k, v in cfg.items() if not k.startswith('_')})
    clean.get('source', {}).pop('enabled_variants', None)
    manifest = source_manifest if source_manifest is not None else FP.build_source_manifest(cfg)
    identities = tool_identities if tool_identities is not None else FP.tool_identities(
        cfg, cache=tool_cache, include_pipeline_code=True)
    schema_version = WORK_CACHE_SCHEMA_VERSION if schema_version is None else schema_version
    work_profile = CANDIDATE_WORK_PROFILE if work_profile is None else work_profile
    stages = CANDIDATE_WORK_STAGES if candidate_stages is None else candidate_stages
    return json_hash({
        'schema_version': schema_version,
        'work_profile': work_profile,
        'stages': list(stages),
        'config': clean,
        'source_manifest': manifest.to_dict(),
        'tools': identities,
    })


def _prepare_work(cfg: dict, work_dir: Path, *, reuse: bool = True) -> dict:
    from character_pipeline.runner import StageContext, _stage_module, STAGE_ORDER, _write_stage_traceback
    work_dir = Path(work_dir)
    stage_ids = list(CANDIDATE_WORK_STAGES)
    tool_cache = FP.ToolHashCache()
    manifest = FP.build_source_manifest(cfg)
    identities = FP.tool_identities(cfg, cache=tool_cache, include_pipeline_code=True)
    key = _work_cache_key(cfg, source_manifest=manifest, tool_identities=identities)
    marker = work_dir / 'stages_cache.json'
    old = {}
    if marker.is_file():
        try:
            old = read_json(marker)
        except Exception:
            old = {}
    if reuse and isinstance(old, dict) and _overall_cache_hit(old, work_dir, cfg, key, stage_ids):
        tool_cache.save()
        return {'cache_hit': True, 'work_dir': work_dir, 'cache_key': key}
    from character_pipeline.configuration.config import preflight_tool_paths
    preflight_tool_paths(cfg, require_assetstudio=True, require_dotnet=True,
                         require_blender=True)
    marker_reusable = bool(
        reuse and isinstance(old, dict)
        and old.get('schema_version') == WORK_CACHE_SCHEMA_VERSION
        and old.get('work_profile') == CANDIDATE_WORK_PROFILE
    )
    seeded = bool(reuse and work_dir.exists() and _source_snapshot_ready(cfg, work_dir))
    if work_dir.exists():
        if marker_reusable:
            pass
        elif seeded:
            _clear_seeded_candidate_outputs(work_dir)
        else:
            remove_tree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    ctx = StageContext(cfg, work_dir, work_profile=CANDIDATE_WORK_PROFILE,
                       source_snapshot_seeded=seeded)
    old_stage_keys = old.get('stage_keys') if marker_reusable and isinstance(old.get('stage_keys'), dict) else {}
    payload_cache = {}
    statuses = {}
    stage_keys = {}
    for sid in stage_ids:
        skey = _stage_cache_key(cfg, work_dir, sid, manifest=manifest, identities=identities,
                                payload_cache=payload_cache)
        stage_keys[sid] = skey
        reusable = bool(
            marker_reusable
            and old_stage_keys.get(sid) == skey
            and _stage_status_passed(work_dir, sid)
            and _stage_artifacts_ok(work_dir, cfg, sid, old)
        )
        if reusable:
            statuses[sid] = 'PASSED'
            continue
        if seeded and sid == '01_discovery':
            for rel in ('discovery.json', 'status.json'):
                p = ctx.stage_dir(sid) / rel
                if p.is_file():
                    p.unlink()
        elif seeded and sid == '02_analysis':
            for rel in ('analysis.json', 'status.json'):
                p = ctx.stage_dir(sid) / rel
                if p.is_file():
                    p.unlink()
        else:
            sdir = ctx.stage_dir(sid)
            if sdir.exists():
                remove_tree(sdir)
            sdir.mkdir(parents=True, exist_ok=True)
        _write_stage_traceback(ctx, sid, clear=True)
        mod = _stage_module(sid)
        try:
            mod.run(ctx)
        except Exception:
            try:
                _write_stage_traceback(ctx, sid)
            except OSError:
                pass
            raise
        sdir = ctx.stage_dir(sid)
        sdir.mkdir(parents=True, exist_ok=True)
        write_json(sdir / 'status.json', {'stage': sid, 'status': 'PASSED'})
        statuses[sid] = 'PASSED'
        # Any stage rerun may change upstream payloads; invalidate cached payloads for later stages.
        payload_cache.clear()
    write_json(marker, {
        'schema_version': WORK_CACHE_SCHEMA_VERSION,
        'work_profile': CANDIDATE_WORK_PROFILE,
        'cache_key': key,
        'stages': statuses,
        'stage_keys': stage_keys,
        'artifacts': {sid: _stage_required_artifacts(cfg, sid) for sid in stage_ids},
    })
    tool_cache.save()
    return {'cache_hit': False, 'work_dir': work_dir, 'cache_key': key, 'stages': statuses}