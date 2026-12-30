"""Public init-config workflow implementation."""
from __future__ import annotations

import copy
import re
import tempfile
from pathlib import Path

from character_pipeline.configuration.cg_common import InitConfigError, _fail, _rel, _sha, _slug
from character_pipeline.configuration.config import load_defaults, validate_config
from character_pipeline.source.derive_draft import derive_draft_from_dumps
from character_pipeline.source.prepare_source import WORK_LAYOUT_INIT, WORK_LAYOUT_STAGE_CACHE, _prepare_extraction_and_dumps
from character_pipeline.source.source_profiles import _parse_head_identity, plan_source_bundle_set
from character_pipeline.core.util import ROOT, ensure_workspace, resolve_config_path, resolve_user_path, workspace_root, write_json, cleanup_tempdir
from character_pipeline.source.verify_draft import verify_draft_independent
from character_pipeline.source import clip_naming
from character_pipeline.source import source_geom as G


def _prepare_working_costume_clip_reference(source_abs: Path, char_id: str, work_dir: Path,
                                            shared_root: Path, tools: dict, preparer):
    """Find and dump one uniquely-named working sibling costume for value matching.

    Returns (reference, temp_dir_obj) or (None, None); never fails config generation
    when no usable working sibling exists.
    """
    parent = source_abs.parent
    try:
        siblings = sorted((p for p in parent.iterdir() if p.is_dir() and p.resolve() != source_abs.resolve()),
                          key=lambda p: p.name)
    except OSError:
        return None, None
    for sibling in siblings:
        heads = []
        for p in sorted(sibling.glob('3d_chara_head_*.unity3d')):
            if re.fullmatch(rf'3d_chara_head_{re.escape(str(char_id))}_[0-9]+\.unity3d', p.name):
                heads.append(p)
        if not heads:
            for p in sorted(sibling.glob(f'3d_chara_head_{char_id}_*_hq.unity3d')):
                if re.fullmatch(rf'3d_chara_head_{re.escape(str(char_id))}_[0-9]+_hq\.unity3d', p.name):
                    heads.append(p)
        if not heads:
            continue
        ref_tmp = tempfile.TemporaryDirectory(prefix='clip_naming_ref_', dir=work_dir, ignore_cleanup_errors=True)
        try:
            ref_wd = Path(ref_tmp.name)
            head = heads[0]
            preparer(sibling, ref_wd, shared_root, tools,
                     bundle_names=[head.name], layout=WORK_LAYOUT_INIT)
            ref_extracted = ref_wd / 'extracted_character'
            ref_dumps = ref_wd / 'dumps_character'
            ctx = G.SourceContext(ref_dumps, ref_extracted)
            bundle = G.load_bundle(head.stem, context=ctx)
            reference = clip_naming.reference_from_bundle(bundle, _rel(sibling))
            return reference, ref_tmp
        except Exception:
            cleanup_tempdir(ref_tmp)
            continue
    return None, None

def init_config(source, output=None, *, report=None, work_dir=None, shared_shader_root=None, variant_profile='standard',
                enabled_variants=None, workspace=None, run_id='init_config', work_layout=WORK_LAYOUT_INIT,
                prepare_fn=None, forbidden_tokens=None) -> dict:
    preparer = prepare_fn or _prepare_extraction_and_dumps
    if variant_profile not in ('standard', 'hq-only'):
        raise InitConfigError(f'unknown variant_profile {variant_profile!r}')
    if work_layout not in (WORK_LAYOUT_INIT, WORK_LAYOUT_STAGE_CACHE):
        raise InitConfigError(f'unknown init work layout: {work_layout!r}')
    source_abs = resolve_user_path(source)
    if not source_abs.exists():
        _fail(f'source path does not exist: {source_abs}')
    if source_abs.is_file() or not source_abs.is_dir():
        _fail(f'source path is not a costume directory: {source_abs}')
    ws = workspace_root(workspace)
    costume_key = f"{_slug(source_abs.parent.name)}_{_slug(source_abs.name)}".replace('-', '_')
    default_output_used = output is None
    if output is None:
        ensure_workspace(ws)
        output_path = ws / 'configs' / costume_key / 'draft.json'
    else:
        output_path = resolve_user_path(output)
    if output_path.exists():
        raise InitConfigError(f'refusing to overwrite existing output config/path: {_rel(output_path)}')
    if report is None:
        report_path = output_path.with_name(output_path.stem + '.report.json')
    else:
        report_path = resolve_user_path(report)
    if report_path.exists():
        raise InitConfigError(f'refusing to overwrite existing report path: {_rel(report_path)}')
    if report_path == output_path:
        raise InitConfigError('report path must differ from output config path')
    protected_source = ['models', 'shaders', 'nao-knight', 'AssetStudioModCli']
    for p in (output_path, report_path):
        try:
            rel = p.relative_to(ROOT).as_posix()
        except Exception:
            rel = ''
        if rel and any(rel == root or rel.startswith(root + '/') for root in protected_source):
            raise InitConfigError(f'refusing to write inside protected source directory: {_rel(p)}')
    defaults = load_defaults()
    # The default shared shader library comes from defaults.source.shared_shader_root
    # (overridable via --defaults / CHARACTER_PIPELINE_DEFAULTS / user defaults) and
    # resolves relative to the active repo/cwd root. An explicit --shared-shader-root
    # is resolved against the caller's cwd.
    if shared_shader_root is None:
        default_shared = (defaults.get('source') or {}).get('shared_shader_root', 'shaders')
        shared_root = resolve_config_path(default_shared, legacy_root=ROOT).resolve()
    else:
        shared_root = resolve_user_path(shared_shader_root)
    if not shared_root.is_dir():
        _fail(f'shared shader root does not exist or is not a directory: {shared_root}')
    # Shared shader .unity3d bundles are optional legacy/research inputs: the
    # neutral shader templates come from packaged resources, while shared shader
    # roots are only inventoried/dumped when present. Zero bundles is valid.
    shared_bundles = sorted(shared_root.rglob('*.unity3d'))
    tools = copy.deepcopy(defaults['tools'])
    work_info = None
    tmp_obj = None
    ref_tmp = None
    if work_dir is None:
        if default_output_used or workspace is not None:
            ensure_workspace(ws)
            wd = ws / 'cache' / costume_key / (run_id or 'init_config')
            if wd.exists() and any(wd.iterdir()):
                raise InitConfigError(f'refusing to overwrite non-empty work directory: {_rel(wd)}')
            wd.mkdir(parents=True, exist_ok=True)
            work_info = _rel(wd)
            tmp_obj = None
        else:
            # Place transient extraction/dump work on the destination config filesystem,
            # never on default RAM-backed /tmp tmpfs.
            output_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_obj = tempfile.TemporaryDirectory(prefix='character_pipeline_init_config_', dir=output_path.parent, ignore_cleanup_errors=True)
            wd = Path(tmp_obj.name)
            work_info = 'transient temporary directory (removed after init-config)'
    else:
        wd = resolve_user_path(work_dir)
        if wd.exists() and any(wd.iterdir()):
            raise InitConfigError(f'refusing to overwrite non-empty work directory: {_rel(wd)}')
        wd.mkdir(parents=True, exist_ok=True)
        work_info = _rel(wd)
        tmp_obj = None
    try:
        source_files = sorted(source_abs.glob('*.unity3d'), key=lambda p: p.name)
        if not source_files:
            _fail(f'no .unity3d source bundles found directly in {source_abs}')
        bundle_hashes = {}
        for p in source_files:
            bundle_hashes[p.name] = {'size_bytes': p.stat().st_size, 'sha256': _sha(p), 'relative_path': _rel(p)}
        char_id_pre, costume_id_pre = _parse_head_identity([p.name for p in source_files])
        import_names, ignored_roles = plan_source_bundle_set(
            [p.name for p in source_files], char_id_pre, costume_id_pre, variant_profile)
        # Extra texture-only and body-variant candidates need dumps so derive/verify can
        # enforce the approved content/reference ignore rules; other ignored bundles are
        # never dumped.
        validation_names = sorted(
            name for name, role in ignored_roles.items()
            if role in ('ignored_texture_bundle', 'ignored_body_variant_bundle'))
        prepare_names = sorted(set(import_names) | set(validation_names))
        extracted, dumps = preparer(source_abs, wd, shared_root, tools,
                                   bundle_names=prepare_names, layout=work_layout)
        clip_reference = None
        if clip_naming.dumps_have_duplicate_clip_names(dumps):
            clip_reference, ref_tmp = _prepare_working_costume_clip_reference(
                source_abs, char_id_pre, wd, shared_root, tools, preparer)
        draft, report_data = derive_draft_from_dumps(
            source_abs=source_abs, extracted_root=extracted, dumps_root=dumps,
            shared_shader_dir=shared_root, shared_shader_count=len(shared_bundles),
            bundle_hashes=bundle_hashes, work_dir_note=work_info,
            variant_profile=variant_profile, enabled_variants=enabled_variants,
            clip_reference=clip_reference, forbidden_tokens=forbidden_tokens)
        effective = report_data['effective_config']
        # Independent verification of raw source facts before any output is written.
        ver = verify_draft_independent(effective, source_abs=source_abs, extracted_root=extracted,
                                       dumps_root=dumps, shared_shader_dir=shared_root,
                                       clip_reference=clip_reference)
        report_data['independent_verification'] = ver
        # Config schema/registry validation is independent of source analysis.
        try:
            validate_config(effective)
        except Exception as exc:
            raise InitConfigError(f'generated draft failed config schema/registry validation: {exc}') from exc
        report_data['config_schema_validation'] = 'PASSED'
        report_data['output_config'] = _rel(output_path)
        report_data['report_path'] = _rel(report_path)
        report_data['work_dir'] = work_info
        report_data['status'] = 'PASSED'
        if work_layout == WORK_LAYOUT_STAGE_CACHE:
            from character_pipeline.shared.shared_project import SOURCE_SNAPSHOT_FILENAME, source_snapshot_manifest
            snapshot_manifest = source_snapshot_manifest(
                source_abs, import_names, variant_profile=variant_profile, file_hashes=bundle_hashes)
            write_json(wd / SOURCE_SNAPSHOT_FILENAME, snapshot_manifest)
        # Write config and report only after all checks succeed.
        output_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        if output_path.exists() or report_path.exists():
            raise InitConfigError('output/report path appeared during generation; refusing overwrite')
        write_json(output_path, draft)
        write_json(report_path, report_data)
        return report_data
    except InitConfigError as exc:
        # Persist a failure report for diagnosis when a fresh report path is available.
        if not report_path.exists() and not output_path.exists():
            try:
                report_path.parent.mkdir(parents=True, exist_ok=True)
                write_json(report_path, {
                    'schema_version': 1, 'milestone': 'M11 init-config', 'status': 'FAILED',
                    'error': str(exc), 'ambiguities': exc.ambiguities,
                    'source_input': _rel(source_abs), 'output_config': _rel(output_path),
                })
            except Exception:
                pass
        raise
    finally:
        if ref_tmp is not None:
            ref_tmp.cleanup()
        if tmp_obj is not None:
            tmp_obj.cleanup()