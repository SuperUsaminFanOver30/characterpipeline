"""Configuration generator: public facade over internal derivation modules.

The generator derives source evidence directly from fresh AssetStudio JSON dumps
and raw mesh buffers.  It records provenance for every generated value, lists
policy choices that require a person, and fails on ambiguous source facts.
"""
from __future__ import annotations

from character_pipeline.configuration.cg_common import InitConfigError, _asset_prefix, _fail, _rel, _sha, _slug
from character_pipeline.configuration.provenance import _OMIT, _Provenance, _flatten_paths, _get_pointer, _json_pointer, _pointer_present, _strip_equal_to_defaults
from character_pipeline.configuration.policy_defaults import STOPWORDS, derive_forbidden_tokens_for_target
from character_pipeline.source.source_profiles import _assert_no_ignored_dependency, _bundle_role, _expected_bundle_names, _ignored_bundle_role, _parse_head_identity, _record_ignored_bundles, _role_variant, _validate_ignored_body_variant_bundles, _validate_ignored_texture_bundles, _validate_roles_against_content, plan_source_bundle_set
from character_pipeline.source.derive_geometry import _mesh_index_stats, _mesh_stats
from character_pipeline.source.derive_materials import _material_texture_bindings, _select_template_set
from character_pipeline.source.derive_animation import _animator_name, _common_path_prefix
from character_pipeline.source.derive_draft import derive_draft_from_dumps
from character_pipeline.source.prepare_source import WORK_LAYOUT_INIT, WORK_LAYOUT_STAGE_CACHE, _prepare_extraction_and_dumps as _prepare_extraction_and_dumps_impl
from character_pipeline.source.verify_draft import verify_draft_independent
from character_pipeline.configuration.init_config import init_config as _init_config_impl
from character_pipeline.core.util import run_command
from character_pipeline.configuration.config import preflight_tool_paths

__all__ = [
    'InitConfigError', 'STOPWORDS', '_OMIT',
    'derive_forbidden_tokens_for_target', '_slug', '_asset_prefix', '_rel', '_sha',
    '_pointer_present', '_strip_equal_to_defaults', '_json_pointer', '_flatten_paths',
    '_get_pointer', '_Provenance', '_parse_head_identity', '_expected_bundle_names',
    '_ignored_bundle_role', 'plan_source_bundle_set', '_bundle_role', '_role_variant',
    '_record_ignored_bundles', '_assert_no_ignored_dependency', '_validate_roles_against_content',
    '_validate_ignored_texture_bundles', '_validate_ignored_body_variant_bundles',
    '_mesh_index_stats', '_mesh_stats', '_animator_name', '_material_texture_bindings',
    '_select_template_set', '_common_path_prefix', 'derive_draft_from_dumps',
    'WORK_LAYOUT_INIT', 'WORK_LAYOUT_STAGE_CACHE', '_prepare_extraction_and_dumps',
    'verify_draft_independent', 'init_config',
]


def _prepare_extraction_and_dumps(source_abs, work_dir, shared_shader_dir, tools,
                                  bundle_names=None, *, layout=WORK_LAYOUT_INIT):
    preflight_tool_paths({'tools': tools, '_path': None},
                         require_assetstudio=True, require_dotnet=True,
                         require_blender=False)
    # Route through the facade attribute so callers/tests can patch run_command.
    return _prepare_extraction_and_dumps_impl(
        source_abs, work_dir, shared_shader_dir, tools,
        bundle_names=bundle_names, layout=layout, run_command=run_command)


def init_config(source, output=None, *, report=None, work_dir=None, shared_shader_root=None,
                variant_profile='standard', enabled_variants=None, workspace=None,
                run_id='init_config', work_layout=WORK_LAYOUT_INIT, forbidden_tokens=None):
    # Route through the facade attribute so callers/tests can patch the preparer.
    return _init_config_impl(
        source, output, report=report, work_dir=work_dir,
        shared_shader_root=shared_shader_root, variant_profile=variant_profile,
        enabled_variants=enabled_variants, workspace=workspace,
        run_id=run_id, work_layout=work_layout, forbidden_tokens=forbidden_tokens,
        prepare_fn=_prepare_extraction_and_dumps)
