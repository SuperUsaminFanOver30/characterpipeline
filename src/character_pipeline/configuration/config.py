from __future__ import annotations
import copy
import json
import os
import re
from pathlib import Path
from character_pipeline.core.util import ROOT, read_json, stable_guid, resolve_user_path, resolve_config_path, resource_text, resource_path, sha256_file
from character_pipeline.core.errors import ConfigValidationError

IS_WINDOWS = os.name == 'nt'

KEYS = {
 'schema_version','pipeline_version','run_name','character','costume','names','source','tools',
 'geometry','armature','materials','animation','blender','unity','validation'
}
REQUIRED = KEYS
CHAR_KEYS = {'name','slug','character_id'}
COSTUME_KEYS = {'name','slug','costume_id'}
NAMES_KEYS = {'assets_root','namespace','asset_prefix','controller_class','builder_class','scene_asset_path','scene_root_name','prefab_paths','model_resource_hq','model_resource_base','model_fbx_hq','model_fbx_base','controller_guid_prefix','animation_guid_prefix','pose_guid_prefix','shader_template_set'}
NAMES_BASE_ONLY_KEYS = {'model_resource_base','model_fbx_base'}
# Names layout keys emitted into legacy generated drafts/configs.
# Used only to preserve the old inherited namespace for legacy drafts that omitted
# namespace because it was then equal to the shared default.
LEGACY_NAMES_LAYOUT_KEYS = NAMES_KEYS - {'asset_prefix', 'controller_guid_prefix', 'pose_guid_prefix'}
SOURCE_KEYS = {'source_root','shared_shader_root','expected_bundles','expected_shared_shader_bundles','expected_total_bundles','bundle_roles','variants'}
SOURCE_OPTIONAL_KEYS = {'variant_profile', 'enabled_variants', 'ignored_bundles'}
VARIANT_PROFILES = {'standard', 'hq-only'}
TOOLS_KEYS = {'python','assetstudio_executable','dotnet_root','fbx_zlib_preload','unity_executable','blender_primary','blender_secondary','unity_project_template','shader_template_dir','cs_template_dir'}
GEOM_KEYS = {'expected_mesh_names','expected_source_mesh_occurrences','expected_total_vertices','expected_raw_triangles','expected_unique_triangles','max_influences','expected_shape_keys','variant_prefixes','armature_names','bundle_stems'}
ARM_KEYS = {'root_bone','attachment_bone','expected_body_bones','expected_head_bones','expected_union_bones','expected_shared_bones','alignment_note'}
MAT_KEYS = {'shader_names_used','shader_names_embedded_extra','expected_material_occurrences','expected_unique_material_names','expected_texture_occurrences','expected_unique_texture_names','material_plan','renderer_plan','texture_plan','texture_bundles','texture_export_asset_count_expected','neutral_include_name','shader_template_set','material_import_mode'}
MAT_OPTIONAL_KEYS = {'texture_overrides'}
TEX_OVERRIDE_KEYS = {'variant','material','property','texture_name','binding_state','source_binding_state','reason'}
MAT_PLAN_KEYS = {'bundle','variant','name','shader_name','shader_path_id','source_path_id','shader_keywords','texture_bindings'}
TEX_BIND_KEYS = {'property','binding_state','texture_name','required'}
TEX_BIND_OPTIONAL_KEYS = {'source_binding_state'}
RENDERER_PLAN_KEYS = {'variant','source_renderer','suffix','slots'}
SLOT_KEYS = {'slot_index','material_name'}
TEX_PLAN_KEYS = {'name','source_bundle','source_path_id','source_format_raw','width','height'}
ANIM_KEYS = {'head_bundles','source_path_prefix','canonical_combined_path_prefix','expected_occurrences','expected_unique_clips','expected_target_paths','representative_clips','rest_equivalent_clips_expected','guid_prefix'}
ANIM_OPTIONAL_KEYS = {'clip_name_resolution'}
CLIP_NAME_SOURCES = ('source_name', 'animator_controller', 'bundle_container',
                     'working_costume_value_match', 'path_id_fallback')
CLIP_RESOLUTION_KEYS = {'path_id', 'source_name', 'logical_name', 'name_source', 'inferred'}
CLIP_RESOLUTION_OPTIONAL_KEYS = {'working_costume', 'working_clip'}
BLENDER_KEYS = {'primary_executable','secondary_executable','preview_poses','render_previews','preview_resolution'}
UNITY_KEYS = {'target_version','render_pipeline','input_handler','assets_root','resources_root','scene_path','prefab_folder','controller_script','controller_class','controller_namespace','scene_builder','template_project','camera','ground_material','forbidden_tokens'}
CAMERA_KEYS = {'margin','height_offset','position','target','fov'}
VALID_KEYS = {'forbidden_tokens'}

LEGACY_NAMESPACE = 'M8Prototype'
LEGACY_UNITY_TEMPLATE_PROJECT = 'M7_UNITY_INTEGRATION/unity_project'
BUNDLED_UNITY_TEMPLATE_PROJECT = 'tools/character_pipeline/src/character_pipeline/resources/templates/unity_project'
DEFAULTS_ENV = 'CHARACTER_PIPELINE_DEFAULTS'
_DEFAULTS_TOOL_TEMPLATE_KEYS = ('unity_project_template', 'shader_template_dir', 'cs_template_dir')
_DEFAULTS_TOOL_EXTERNAL_KEYS = ('assetstudio_executable', 'dotnet_root', 'fbx_zlib_preload', 'unity_executable')
_DEFAULTS_BLENDER_PATH_KEYS = ('primary_executable', 'secondary_executable')
_DEFAULTS_SOURCE_PATH_KEYS = ('shared_shader_root',)

def _fail(msg): raise ConfigValidationError(msg)

def variant_profile(cfg: dict) -> str:
    return (cfg.get('source') or {}).get('variant_profile') or 'standard'

def is_hq_only(cfg: dict) -> bool:
    return variant_profile(cfg) == 'hq-only'

def configured_variants(cfg: dict) -> list[str]:
    """Return variant keys actually represented by this config's derived data.

    Legacy configs may carry source.variants for Base+HQ even when an older
    enabled_variants=['hq'] policy was applied only at export time; their plans
    and expected counts still cover both variants. New BASE_DISABLED drafts are
    generated with only the enabled variant's geometry/material plans, so the
    planned data is the authoritative scope for stage processing.
    """
    variants = list((cfg.get('source') or {}).get('variants', {}).keys())
    if not variants:
        return []
    if is_hq_only(cfg):
        return ['hq']
    planned = set()
    geometry = cfg.get('geometry') or {}
    armature_names = geometry.get('armature_names')
    if isinstance(armature_names, dict):
        planned.update(armature_names.keys())
    bundle_stems = geometry.get('bundle_stems')
    if isinstance(bundle_stems, dict):
        for key in bundle_stems:
            if key.endswith('_hq'):
                planned.add('hq')
            elif key.endswith('_base'):
                planned.add('base')
    materials = cfg.get('materials') or {}
    for entry in materials.get('renderer_plan') or []:
        if isinstance(entry, dict) and entry.get('variant'):
            planned.add(entry['variant'])
    for entry in materials.get('material_plan') or []:
        if isinstance(entry, dict) and entry.get('variant'):
            planned.add(entry['variant'])
    if planned:
        filtered = [v for v in variants if v in planned]
        if filtered:
            return filtered
    return variants

ALLOW_EMPTY = {'shader_keywords', 'texture_name', 'shader_names_embedded_extra', 'rest_equivalent_clips_expected', 'fbx_zlib_preload', 'forbidden_tokens'}

def _check_obj(obj, required, allowed, where):
    if not isinstance(obj, dict): _fail(f"{where}: expected object")
    missing = sorted(set(required) - set(obj))
    unknown = sorted(set(obj) - set(allowed))
    if missing: _fail(f"{where}: missing keys: {', '.join(missing)}")
    if unknown: _fail(f"{where}: unknown keys: {', '.join(unknown)}")
    for k, v in obj.items():
        if v == "" and k in ALLOW_EMPTY: continue
        if v is None and k == 'texture_name': continue
        if v is None or v == "" or (isinstance(v, (list, dict)) and len(v) == 0 and k not in ALLOW_EMPTY):
            _fail(f"{where}.{k}: empty/None value not allowed")

DEFAULTS_PATH = resource_path('defaults.json')
HUMAN_REVIEW_PREFIX = '__REQUIRES_HUMAN_REVIEW'


def _deep_merge(base, override):
    if isinstance(base, dict) and isinstance(override, dict):
        out = copy.deepcopy(base)
        for k, v in override.items():
            if k in out and isinstance(out[k], dict) and isinstance(v, dict):
                out[k] = _deep_merge(out[k], v)
            else:
                out[k] = copy.deepcopy(v)
        return out
    return copy.deepcopy(override)


def bundled_unity_template_project() -> Path:
    return resource_path('templates/unity_project')


def _user_defaults_candidates() -> list[Path]:
    if IS_WINDOWS:
        appdata = os.environ.get('APPDATA')
        base = Path(appdata).expanduser() if appdata else (Path.home() / 'AppData' / 'Roaming')
        candidates = [base / 'character_pipeline' / 'defaults.json']
        # Keep XDG lookup as a compatibility fallback when explicitly configured.
        xdg = os.environ.get('XDG_CONFIG_HOME')
        if xdg:
            candidates.append(Path(xdg).expanduser() / 'character_pipeline' / 'defaults.json')
        return candidates
    xdg = os.environ.get('XDG_CONFIG_HOME')
    base = Path(xdg).expanduser() if xdg else (Path.home() / '.config')
    return [base / 'character_pipeline' / 'defaults.json']


def defaults_override_path(path: str | Path | None = None) -> Path | None:
    """Return the user defaults override file path, if one is configured.

    Precedence: explicit path > CHARACTER_PIPELINE_DEFAULTS > platform user config
    (%APPDATA%\\character_pipeline\\defaults.json on Windows, otherwise
    ${XDG_CONFIG_HOME:-~/.config}/character_pipeline/defaults.json). Explicit/env
    paths must exist.
    """
    if path is not None:
        p = resolve_user_path(path)
        if not p.is_file():
            raise ConfigValidationError(f'shared defaults file not found: {p}')
        return p
    env = os.environ.get(DEFAULTS_ENV)
    if env:
        p = resolve_user_path(env)
        if not p.is_file():
            raise ConfigValidationError(f'shared defaults override file not found: {p}')
        return p
    for candidate in _user_defaults_candidates():
        if candidate.is_file():
            return candidate
    return None


def _validate_defaults_object(data, label: str) -> dict:
    if not isinstance(data, dict):
        raise ConfigValidationError(f'{label} must be a JSON object')
    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise ConfigValidationError(
            f'{label} has unknown top-level keys: {unknown}; valid keys: {sorted(KEYS)}')
    return data


def _read_defaults_override(p: Path) -> dict:
    try:
        data = json.loads(p.read_text(encoding='utf-8-sig'))
    except Exception as exc:
        raise ConfigValidationError(f'shared defaults file is not valid JSON: {p}: {exc}') from exc
    return _validate_defaults_object(data, f'shared defaults file {p}')


def _windows_blender_default(root: Path) -> str:
    tools_dir = Path(root) / 'tools'
    if tools_dir.is_dir():
        for candidate in sorted(tools_dir.glob('blender*/blender.exe')):
            try:
                return candidate.relative_to(root).as_posix()
            except ValueError:
                return str(candidate)
    return 'tools/blender-5.3.1-windows-x64/blender.exe'


def _apply_platform_defaults(base: dict, *, windows: bool, env: dict | None = None,
                             root: Path = ROOT) -> None:
    """Apply platform-specific built-in tool defaults in place (Windows only)."""
    if not windows:
        return
    environ = os.environ if env is None else env
    tools = base.setdefault('tools', {})
    tools['python'] = 'python'
    program_files = environ.get('ProgramFiles') or environ.get('ProgramW6432') or r'C:\Program Files'
    tools['dotnet_root'] = str(Path(program_files) / 'dotnet')
    tools['assetstudio_executable'] = 'tools/AssetStudioModCli/AssetStudioModCLI.exe'
    tools['fbx_zlib_preload'] = ''
    unity_target = (base.get('unity') or {}).get('target_version') or '2022.3.22f1'
    tools['unity_executable'] = str(Path(program_files) / 'Unity' / 'Hub' / 'Editor' / unity_target / 'Editor' / 'Unity.exe')
    blender = base.setdefault('blender', {})
    default_blender = _windows_blender_default(root)
    blender['primary_executable'] = default_blender
    blender['secondary_executable'] = default_blender


def _resolve_defaults_paths(data: dict, base_dir: Path, *, legacy_root: Path = ROOT,
                            template_base_dir: Path | None = None,
                            resolve_source: bool = False) -> None:
    tools = data.get('tools')
    if isinstance(tools, dict):
        template_base = template_base_dir if template_base_dir is not None else base_dir
        for key in _DEFAULTS_TOOL_TEMPLATE_KEYS:
            if key in tools and isinstance(tools[key], str) and tools[key]:
                tools[key] = str(resolve_config_path(tools[key], base_dir=template_base, legacy_root=legacy_root))
        for key in _DEFAULTS_TOOL_EXTERNAL_KEYS:
            if key in tools and isinstance(tools[key], str) and tools[key]:
                tools[key] = str(resolve_config_path(tools[key], base_dir=base_dir, legacy_root=legacy_root))
    blender = data.get('blender')
    if isinstance(blender, dict):
        for key in _DEFAULTS_BLENDER_PATH_KEYS:
            if key in blender and isinstance(blender[key], str) and blender[key]:
                blender[key] = str(resolve_config_path(blender[key], base_dir=base_dir, legacy_root=legacy_root))
    source = data.get('source')
    if resolve_source and isinstance(source, dict):
        for key in _DEFAULTS_SOURCE_PATH_KEYS:
            if key in source and isinstance(source[key], str) and source[key]:
                source[key] = str(resolve_config_path(source[key], base_dir=base_dir, legacy_root=legacy_root))


def load_defaults(path: str | Path | None = None) -> dict:
    """Load packaged defaults and deep-merge an optional user override file.

    Built-in defaults are read from the installed package resources via
    importlib.resources. User overrides may be partial JSON objects (for example
    just tools.assetstudio_executable or blender.primary_executable); relative
    paths in an override file resolve against that file's directory.
    """
    try:
        builtin = json.loads(resource_text('defaults.json', encoding='utf-8-sig'))
    except Exception as exc:
        raise ConfigValidationError(f'shared defaults resource is not valid JSON: {DEFAULTS_PATH}: {exc}') from exc
    _validate_defaults_object(builtin, 'shared defaults resource')
    base = copy.deepcopy(builtin)
    _apply_platform_defaults(base, windows=IS_WINDOWS)
    # Bundled templates resolve from packaged resources; external tool paths and
    # runtime data roots resolve from the active repo/cwd root, never from the
    # installed package directory.
    _resolve_defaults_paths(base, base_dir=ROOT, template_base_dir=resource_path(),
                            resolve_source=False)
    override_path = defaults_override_path(path)
    if override_path is not None:
        overlay = _read_defaults_override(override_path)
        _resolve_defaults_paths(overlay, base_dir=override_path.parent, resolve_source=True)
        data = _deep_merge(base, overlay)
        _validate_defaults_object(data, 'shared defaults file')
        return data
    return base


def _uses_legacy_names_layout(raw_names) -> bool:
    return isinstance(raw_names, dict) and any(k in raw_names for k in LEGACY_NAMES_LAYOUT_KEYS)


def _conflict(path_a, value_a, path_b, value_b):
    _fail(f'conflicting duplicate config values: {path_a}={value_a!r} != {path_b}={value_b!r}')


def _pair(d1, k1, p1, d2, k2, p2, derive=None):
    """Resolve a duplicated scalar value from two places; reject disagreement."""
    has1 = k1 in d1
    has2 = k2 in d2
    v1 = d1.get(k1); v2 = d2.get(k2)
    if has1 and has2 and v1 != v2:
        _conflict(p1, v1, p2, v2)
    if has1:
        return v1
    if has2:
        return v2
    if derive is not None:
        return derive()
    return None


def _override_or_derive(d, key, derived):
    if key not in d:
        d[key] = derived


def normalize_config(raw: dict, defaults: dict | None = None) -> dict:
    """Merge defaults and derive duplicated/alias fields from their single sources.

    Existing full configs keep every explicit value (including legacy GUID seeds,
    namespace and variant prefixes). New minimal configs may omit derived names,
    paths, classes, counts and aliases; they are filled here. If two duplicated
    fields are both present and disagree, normalization fails.
    """
    if not isinstance(raw, dict):
        _fail('config must be a JSON object')
    if defaults is None:
        defaults = load_defaults()
    merged = _deep_merge(defaults, raw)
    for sec in ('character','costume','names','source','tools','geometry','armature','materials','animation','blender','unity','validation'):
        if sec in merged and not isinstance(merged[sec], dict):
            _fail(f'{sec}: expected object')
    names = merged.get('names')
    source = merged.get('source')
    tools = merged.get('tools')
    geometry = merged.get('geometry')
    materials = merged.get('materials')
    animation = merged.get('animation')
    blender = merged.get('blender')
    unity = merged.get('unity')
    validation = merged.get('validation')
    if not isinstance(names, dict) or not isinstance(source, dict) or not isinstance(tools, dict):
        _fail('names, source and tools objects are required')
    if not isinstance(materials, dict) or not isinstance(animation, dict) or not isinstance(blender, dict) or not isinstance(unity, dict):
        _fail('materials, animation, blender and unity objects are required')
    if not isinstance(validation, dict):
        validation = {}
        merged['validation'] = validation
    if not isinstance(geometry, dict):
        geometry = {}
        merged['geometry'] = geometry

    profile = source.get('variant_profile') or 'standard'
    if profile not in VARIANT_PROFILES:
        _fail(f"source.variant_profile must be one of {sorted(VARIANT_PROFILES)}")
    hq_only = profile == 'hq-only'

    # Namespace has one project-wide source (names.namespace); unity alias follows it.
    raw_names = raw.get('names') if isinstance(raw.get('names'), dict) else {}
    raw_unity = raw.get('unity') if isinstance(raw.get('unity'), dict) else {}
    if ('namespace' not in raw_names and 'controller_namespace' not in raw_unity
            and _uses_legacy_names_layout(raw_names)):
        # Legacy generated drafts omitted namespace because it equalled the old
        # shared default. Preserve that legacy inherited value for old drafts.
        namespace = LEGACY_NAMESPACE
    else:
        namespace = _pair(names, 'namespace', 'names.namespace', unity, 'controller_namespace', 'unity.controller_namespace')
    if namespace is None:
        namespace = defaults.get('names', {}).get('namespace')
    if not namespace:
        _fail('names.namespace (single source for unity.controller_namespace) is required')
    names['namespace'] = namespace
    unity['controller_namespace'] = namespace

    asset_prefix = names.get('asset_prefix')
    if not isinstance(asset_prefix, str) or not asset_prefix:
        _fail('names.asset_prefix is required to derive names/paths/classes')
    if not re.fullmatch(r'[A-Za-z0-9]+', asset_prefix):
        _fail('names.asset_prefix must contain only alphanumeric characters')

    # Names, paths and classes derive from asset_prefix; explicit values override.
    assets_root = _pair(names, 'assets_root', 'names.assets_root', unity, 'assets_root', 'unity.assets_root',
                        lambda: f'Assets/{asset_prefix}')
    names['assets_root'] = assets_root
    unity['assets_root'] = assets_root
    controller_class = _pair(names, 'controller_class', 'names.controller_class', unity, 'controller_class', 'unity.controller_class',
                             lambda: f'{asset_prefix}PrototypeController')
    names['controller_class'] = controller_class
    unity['controller_class'] = controller_class
    _override_or_derive(names, 'builder_class', f'{asset_prefix}SceneBuilder')
    scene_asset_path = _pair(names, 'scene_asset_path', 'names.scene_asset_path', unity, 'scene_path', 'unity.scene_path',
                             lambda: f'{assets_root}/Scenes/{asset_prefix}Prototype.unity')
    names['scene_asset_path'] = scene_asset_path
    unity['scene_path'] = scene_asset_path
    _override_or_derive(names, 'scene_root_name', f'{asset_prefix}_PrototypeRoot')

    labels = ['HQ'] if hq_only else ['Base', 'HQ']
    prefab_paths = names.get('prefab_paths')
    if not isinstance(prefab_paths, dict):
        prefab_paths = {}
    for label in sorted(labels):
        if label not in prefab_paths:
            prefab_paths[label] = f'{assets_root}/Prefabs/{asset_prefix}_{label}.prefab'
    names['prefab_paths'] = prefab_paths
    model_pairs = [('hq', 'HQ')] + ([] if hq_only else [('base', 'Base')])
    for vkey, label in model_pairs:
        rkey = f'model_resource_{vkey}'
        fkey = f'model_fbx_{vkey}'
        _override_or_derive(names, rkey, f'Models/{asset_prefix}_Integrated_{label}')
        _override_or_derive(names, fkey, f'{assets_root}/Resources/{names[rkey]}.fbx')

    # unity paths derived from the resolved names/classes; explicit overrides kept.
    _override_or_derive(unity, 'resources_root', f'{assets_root}/Resources')
    _override_or_derive(unity, 'prefab_folder', f'{assets_root}/Prefabs')
    _override_or_derive(unity, 'controller_script', f'{assets_root}/Scripts/{controller_class}.cs')
    _override_or_derive(unity, 'scene_builder', f'{assets_root}/Editor/{names["builder_class"]}.cs')

    # animation.guid_prefix is the single source for names.animation_guid_prefix.
    anim_guid = _pair(names, 'animation_guid_prefix', 'names.animation_guid_prefix',
                      animation, 'guid_prefix', 'animation.guid_prefix')
    if anim_guid is None:
        _fail('animation.guid_prefix (single source for names.animation_guid_prefix) is required')
    names['animation_guid_prefix'] = anim_guid
    animation['guid_prefix'] = anim_guid

    # materials.shader_template_set is the single source for names.shader_template_set.
    shader_set = _pair(names, 'shader_template_set', 'names.shader_template_set',
                       materials, 'shader_template_set', 'materials.shader_template_set')
    if shader_set is None:
        _fail('materials.shader_template_set (single source for names.shader_template_set) is required')
    names['shader_template_set'] = shader_set
    materials['shader_template_set'] = shader_set

    # Variant prefixes derive from asset_prefix + source variant label; explicit
    # legacy prefixes (e.g. GoP_Base) override and are preserved.
    variant_prefixes = geometry.get('variant_prefixes')
    if not isinstance(variant_prefixes, dict):
        variant_prefixes = {}
    variants_cfg = source.get('variants')
    if isinstance(variants_cfg, dict):
        for vkey, label in variants_cfg.items():
            if vkey not in variant_prefixes:
                variant_prefixes[vkey] = f'{asset_prefix}_{label}'
    geometry['variant_prefixes'] = variant_prefixes

    # Blender executables have one source (blender.*); tools.* aliases follow.
    for tkey, bkey, tp, bp in (
            ('blender_primary', 'primary_executable', 'tools.blender_primary', 'blender.primary_executable'),
            ('blender_secondary', 'secondary_executable', 'tools.blender_secondary', 'blender.secondary_executable')):
        value = _pair(tools, tkey, tp, blender, bkey, bp)
        if value is None:
            _fail(f'{bp} is required (single source for tools.{tkey})')
        tools[tkey] = value
        blender[bkey] = value

    # Unity template path has one source (tools.unity_project_template); unity alias follows.
    template_project = _pair(tools, 'unity_project_template', 'tools.unity_project_template',
                             unity, 'template_project', 'unity.template_project')
    if template_project is None:
        _fail('tools.unity_project_template (single source for unity.template_project) is required')
    tools['unity_project_template'] = template_project
    unity['template_project'] = template_project

    # Forbidden tokens are optional (empty by default); one source validation.forbidden_tokens; unity alias follows.
    forbidden = _pair(validation, 'forbidden_tokens', 'validation.forbidden_tokens',
                      unity, 'forbidden_tokens', 'unity.forbidden_tokens')
    if forbidden is None:
        forbidden = []
    validation['forbidden_tokens'] = forbidden
    unity['forbidden_tokens'] = forbidden

    # Source bundle inventory derives from bundle_roles; total derives from counts.
    bundle_roles = source.get('bundle_roles')
    expected_bundles = source.get('expected_bundles')
    if isinstance(bundle_roles, dict) and bundle_roles:
        derived_bundles = sorted(bundle_roles.keys())
        if expected_bundles is not None:
            if not isinstance(expected_bundles, list) or sorted(expected_bundles) != derived_bundles:
                _conflict('source.expected_bundles', expected_bundles,
                          'source.bundle_roles keys', derived_bundles)
        source['expected_bundles'] = derived_bundles if expected_bundles is None else expected_bundles
    if 'expected_shared_shader_bundles' in source and isinstance(source.get('expected_bundles'), list):
        shared_count = source['expected_shared_shader_bundles']
        if isinstance(shared_count, int) and not isinstance(shared_count, bool):
            derived_total = len(source['expected_bundles']) + shared_count
            if 'expected_total_bundles' in source and source['expected_total_bundles'] != derived_total:
                _conflict('source.expected_total_bundles', source['expected_total_bundles'],
                          'len(source.expected_bundles)+source.expected_shared_shader_bundles', derived_total)
            source['expected_total_bundles'] = derived_total

    # Material/texture counts and derived lists have the plans as single source.
    material_plan = materials.get('material_plan')
    if isinstance(material_plan, list) and material_plan:
        unique_mat_names = sorted({m['name'] for m in material_plan if isinstance(m, dict) and 'name' in m})
        shader_names = sorted({m['shader_name'] for m in material_plan if isinstance(m, dict) and isinstance(m.get('shader_name'), str)})
        for key, derived, desc in (
                ('expected_material_occurrences', len(material_plan), 'len(materials.material_plan)'),
                ('expected_unique_material_names', len(unique_mat_names), 'unique materials.material_plan names'),
                ('shader_names_used', shader_names, 'unique materials.material_plan shader names')):
            if key in materials and materials[key] != derived:
                _conflict(f'materials.{key}', materials[key], desc, derived)
            materials[key] = derived
    texture_plan = materials.get('texture_plan')
    if isinstance(texture_plan, list) and texture_plan:
        unique_tex_count = len({t['name'] for t in texture_plan if isinstance(t, dict) and 'name' in t})
        tex_bundles = sorted({t['source_bundle'] for t in texture_plan if isinstance(t, dict) and isinstance(t.get('source_bundle'), str)})
        for key, derived, desc in (
                ('expected_unique_texture_names', unique_tex_count, 'unique materials.texture_plan names'),
                ('texture_bundles', tex_bundles, 'unique materials.texture_plan source bundles')):
            if key in materials and materials[key] != derived:
                _conflict(f'materials.{key}', materials[key], desc, derived)
            materials[key] = derived
    tex_occ = _pair(materials, 'expected_texture_occurrences', 'materials.expected_texture_occurrences',
                    materials, 'texture_export_asset_count_expected', 'materials.texture_export_asset_count_expected')
    if tex_occ is not None:
        materials['expected_texture_occurrences'] = tex_occ
        materials['texture_export_asset_count_expected'] = tex_occ

    return merged


def merge_config(raw: dict, defaults: dict | None = None) -> dict:
    return normalize_config(raw, defaults)


def find_unresolved_human_review(value, path: str = '') -> list[dict]:
    """Return leaf paths/values containing the unresolved human-review marker."""
    found = []
    if isinstance(value, dict):
        for k in sorted(value):
            if str(k).startswith('_'):
                continue
            found.extend(find_unresolved_human_review(value[k], f'{path}.{k}' if path else str(k)))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found.extend(find_unresolved_human_review(item, f'{path}[{i}]'))
    elif isinstance(value, str) and HUMAN_REVIEW_PREFIX in value:
        found.append({'path': path, 'value': value})
    return found


def _validate_duplicates(data: dict):
    pairs = [
        ('names.namespace', data['names']['namespace'], 'unity.controller_namespace', data['unity']['controller_namespace']),
        ('names.assets_root', data['names']['assets_root'], 'unity.assets_root', data['unity']['assets_root']),
        ('names.controller_class', data['names']['controller_class'], 'unity.controller_class', data['unity']['controller_class']),
        ('names.scene_asset_path', data['names']['scene_asset_path'], 'unity.scene_path', data['unity']['scene_path']),
        ('names.animation_guid_prefix', data['names']['animation_guid_prefix'], 'animation.guid_prefix', data['animation']['guid_prefix']),
        ('names.shader_template_set', data['names']['shader_template_set'], 'materials.shader_template_set', data['materials']['shader_template_set']),
        ('tools.blender_primary', data['tools']['blender_primary'], 'blender.primary_executable', data['blender']['primary_executable']),
        ('tools.blender_secondary', data['tools']['blender_secondary'], 'blender.secondary_executable', data['blender']['secondary_executable']),
        ('tools.unity_project_template', data['tools']['unity_project_template'], 'unity.template_project', data['unity']['template_project']),
        ('unity.forbidden_tokens', data['unity']['forbidden_tokens'], 'validation.forbidden_tokens', data['validation']['forbidden_tokens']),
    ]
    for p1, v1, p2, v2 in pairs:
        if v1 != v2:
            _conflict(p1, v1, p2, v2)
    derived = [
        ('source.expected_bundles', data['source']['expected_bundles'], 'sorted(source.bundle_roles keys)', sorted(data['source']['bundle_roles'])),
        ('source.expected_total_bundles', data['source']['expected_total_bundles'], 'len(source.expected_bundles)+source.expected_shared_shader_bundles', len(data['source']['expected_bundles']) + data['source']['expected_shared_shader_bundles']),
        ('materials.expected_material_occurrences', data['materials']['expected_material_occurrences'], 'len(materials.material_plan)', len(data['materials']['material_plan'])),
        ('materials.expected_unique_material_names', data['materials']['expected_unique_material_names'], 'unique materials.material_plan names', len({m['name'] for m in data['materials']['material_plan']})),
        ('materials.shader_names_used', data['materials']['shader_names_used'], 'unique materials.material_plan shader names', sorted({m['shader_name'] for m in data['materials']['material_plan']})),
        ('materials.expected_unique_texture_names', data['materials']['expected_unique_texture_names'], 'unique materials.texture_plan names', len({t['name'] for t in data['materials']['texture_plan']})),
        ('materials.texture_bundles', data['materials']['texture_bundles'], 'unique materials.texture_plan source bundles', sorted({t['source_bundle'] for t in data['materials']['texture_plan']})),
        ('materials.expected_texture_occurrences', data['materials']['expected_texture_occurrences'], 'materials.texture_export_asset_count_expected', data['materials']['texture_export_asset_count_expected']),
    ]
    for p1, v1, p2, v2 in derived:
        if v1 != v2:
            _conflict(p1, v1, p2, v2)


def validate_config(data: dict, *, config_path=None) -> dict:
    _check_obj(data, REQUIRED, KEYS, 'config')
    if isinstance(data.get('validation'), dict) and isinstance(data.get('unity'), dict):
        if 'forbidden_tokens' not in data['validation'] and 'forbidden_tokens' not in data['unity']:
            data['validation']['forbidden_tokens'] = []
            data['unity']['forbidden_tokens'] = []
        elif 'forbidden_tokens' not in data['validation']:
            data['validation']['forbidden_tokens'] = data['unity']['forbidden_tokens']
        elif 'forbidden_tokens' not in data['unity']:
            data['unity']['forbidden_tokens'] = data['validation']['forbidden_tokens']
    if data['schema_version'] != 1: _fail('schema_version must be 1')
    if not re.fullmatch(r'[a-z0-9_]+', data['run_name']): _fail('run_name must match [a-z0-9_]+')
    _check_obj(data['character'], CHAR_KEYS, CHAR_KEYS, 'character')
    _check_obj(data['costume'], COSTUME_KEYS, COSTUME_KEYS, 'costume')
    profile = variant_profile(data)
    if profile not in VARIANT_PROFILES:
        _fail(f"source.variant_profile must be one of {sorted(VARIANT_PROFILES)}")
    names_required = set(NAMES_KEYS)
    if profile == 'hq-only':
        names_required -= NAMES_BASE_ONLY_KEYS
    _check_obj(data['names'], names_required, NAMES_KEYS, 'names')
    if profile == 'standard':
        for k in ('model_resource_base', 'model_fbx_base'):
            if k not in data['names']:
                _fail(f"names: missing keys for standard profile: {k}")
    _check_obj(data['source'], SOURCE_KEYS, SOURCE_KEYS | SOURCE_OPTIONAL_KEYS, 'source')
    if 'ignored_bundles' in data['source']:
        ignored = data['source']['ignored_bundles']
        if not isinstance(ignored, dict) or not ignored:
            _fail('source.ignored_bundles must be a non-empty object when present')
        overlap = sorted(set(ignored) & set(data['source']['bundle_roles']))
        if overlap:
            _fail(f'source.ignored_bundles overlap imported bundle_roles: {overlap}')
        for fname, role in sorted(ignored.items()):
            if not isinstance(fname, str) or not fname.endswith('.unity3d'):
                _fail(f'source.ignored_bundles key must be a .unity3d filename: {fname!r}')
            if role not in ('ignored_particle_bundle', 'ignored_stage_bundle', 'ignored_texture_bundle',
                            'ignored_body_variant_bundle'):
                _fail(f'source.ignored_bundles[{fname}]: unknown ignored bundle role {role!r}')
    if 'enabled_variants' in data['source']:
        enabled = data['source']['enabled_variants']
        if not isinstance(enabled, list) or not enabled or any(not isinstance(x, str) for x in enabled):
            _fail('source.enabled_variants must be a non-empty list of variant keys')
        if len(set(enabled)) != len(enabled):
            _fail('source.enabled_variants must not contain duplicates')
        if 'hq' not in enabled:
            _fail('source.enabled_variants must keep hq enabled')
        unknown = sorted(set(enabled) - set(data['source']['variants']))
        if unknown:
            _fail(f"source.enabled_variants references unavailable variants: {unknown}")
    _check_obj(data['tools'], TOOLS_KEYS, TOOLS_KEYS, 'tools')
    _check_obj(data['geometry'], GEOM_KEYS, GEOM_KEYS, 'geometry')
    _check_obj(data['armature'], ARM_KEYS, ARM_KEYS, 'armature')
    _check_obj(data['materials'], MAT_KEYS, MAT_KEYS | MAT_OPTIONAL_KEYS, 'materials')
    if profile == 'hq-only':
        if set(data['source']['variants']) != {'hq'} or data['source']['variants'].get('hq') != 'HQ':
            _fail("source.variants must be exactly {'hq': 'HQ'} for hq-only profile")
        if set(data['names']['prefab_paths']) != {'HQ'}:
            _fail("names.prefab_paths must contain only HQ for hq-only profile")
        for k in ('model_resource_base', 'model_fbx_base', 'Base'):
            if k in data['names'] or k in data['names'].get('prefab_paths', {}):
                _fail(f"hq-only config must not declare Base name/prefab field {k}")
    else:
        if set(data['source']['variants']) != {'base', 'hq'} or data['source']['variants'].get('base') != 'Base' or data['source']['variants'].get('hq') != 'HQ':
            _fail("source.variants must be exactly {'base': 'Base', 'hq': 'HQ'} for standard profile")
        if set(data['names']['prefab_paths']) != {'Base', 'HQ'}:
            _fail("names.prefab_paths must contain Base and HQ for standard profile")
    _check_obj(data['animation'], ANIM_KEYS, ANIM_KEYS | ANIM_OPTIONAL_KEYS, 'animation')
    if 'clip_name_resolution' in data['animation']:
        resolution = data['animation']['clip_name_resolution']
        if not isinstance(resolution, list) or not resolution:
            _fail('animation.clip_name_resolution must be a non-empty list when present')
        if len(resolution) != data['animation'].get('expected_unique_clips'):
            _fail('animation.clip_name_resolution length must equal animation.expected_unique_clips')
        seen_pids = set(); seen_names = set()
        for i, entry in enumerate(resolution):
            where = f'animation.clip_name_resolution[{i}]'
            _check_obj(entry, CLIP_RESOLUTION_KEYS,
                       CLIP_RESOLUTION_KEYS | CLIP_RESOLUTION_OPTIONAL_KEYS, where)
            if not isinstance(entry['path_id'], int) or isinstance(entry['path_id'], bool):
                _fail(f'{where}.path_id must be an integer')
            if entry['path_id'] in seen_pids:
                _fail(f'{where}.path_id duplicate: {entry["path_id"]}')
            seen_pids.add(entry['path_id'])
            for key in ('source_name', 'logical_name'):
                if not isinstance(entry[key], str) or not entry[key]:
                    _fail(f'{where}.{key} must be a non-empty string')
            if entry['logical_name'] in seen_names:
                _fail(f'{where}.logical_name duplicate (clips may not be merged): {entry["logical_name"]}')
            seen_names.add(entry['logical_name'])
            if entry['name_source'] not in CLIP_NAME_SOURCES:
                _fail(f'{where}.name_source invalid: {entry["name_source"]!r}')
            if not isinstance(entry['inferred'], bool):
                _fail(f'{where}.inferred must be a boolean')
            if entry['inferred'] != (entry['name_source'] == 'working_costume_value_match'):
                _fail(f'{where}.inferred must be true exactly for working_costume_value_match entries')
            for key in ('working_costume', 'working_clip'):
                if key in entry and (not isinstance(entry[key], str) or not entry[key]):
                    _fail(f'{where}.{key} must be a non-empty string when present')
    head_bundles = data['animation']['head_bundles']
    if not isinstance(head_bundles, list) or len(head_bundles) != 2:
        _fail(f'animation.head_bundles must be a list of exactly 2 bundle stems, got {head_bundles!r}')
    if any(not isinstance(stem, str) or not stem for stem in head_bundles):
        _fail('animation.head_bundles entries must be non-empty strings')
    if len(set(head_bundles)) != 2:
        _fail(f'animation.head_bundles must contain two distinct bundle stems, got {head_bundles!r}')
    expected_bundles = data['source'].get('expected_bundles') or []
    allowed_stems = {Path(bundle).stem for bundle in expected_bundles if isinstance(bundle, str)}
    if allowed_stems:
        unknown_heads = [stem for stem in head_bundles if stem not in allowed_stems]
        if unknown_heads:
            _fail(f'animation.head_bundles references stems not in source.expected_bundles: {unknown_heads}')
    _check_obj(data['blender'], BLENDER_KEYS, BLENDER_KEYS, 'blender')
    _check_obj(data['unity'], UNITY_KEYS, UNITY_KEYS, 'unity')
    _check_obj(data['unity']['camera'], CAMERA_KEYS, CAMERA_KEYS, 'unity.camera')
    _check_obj(data['validation'], VALID_KEYS, VALID_KEYS, 'validation')
    for i, entry in enumerate(data['materials']['material_plan']):
        _check_obj(entry, MAT_PLAN_KEYS, MAT_PLAN_KEYS, f'materials.material_plan[{i}]')
        for j, tb in enumerate(entry['texture_bindings']):
            _check_obj(tb, TEX_BIND_KEYS, TEX_BIND_KEYS | TEX_BIND_OPTIONAL_KEYS, f'materials.material_plan[{i}].texture_bindings[{j}]')
            if tb.get('binding_state') == 'INFERRED':
                if tb.get('source_binding_state') != 'SOURCE_UNSET':
                    _fail(f"materials.material_plan[{i}].texture_bindings[{j}]: INFERRED binding must record source_binding_state SOURCE_UNSET")
                if not tb['required'] or not tb.get('texture_name'):
                    _fail(f"materials.material_plan[{i}].texture_bindings[{j}]: INFERRED binding must be required with texture_name")
            elif 'source_binding_state' in tb and tb.get('source_binding_state') not in ('SOURCE_SET', 'SOURCE_UNSET'):
                _fail(f"materials.material_plan[{i}].texture_bindings[{j}]: invalid source_binding_state")
            if tb['required'] and not tb.get('texture_name'):
                _fail(f'materials.material_plan[{i}].texture_bindings[{j}]: required binding missing texture_name')
    for i, entry in enumerate(data['materials']['renderer_plan']):
        _check_obj(entry, RENDERER_PLAN_KEYS, RENDERER_PLAN_KEYS, f'materials.renderer_plan[{i}]')
        for j, slot in enumerate(entry['slots']):
            _check_obj(slot, SLOT_KEYS, SLOT_KEYS, f'materials.renderer_plan[{i}].slots[{j}]')
    for i, entry in enumerate(data['materials']['texture_plan']):
        _check_obj(entry, TEX_PLAN_KEYS, TEX_PLAN_KEYS, f'materials.texture_plan[{i}]')
    overrides = data['materials'].get('texture_overrides', [])
    if 'texture_overrides' in data['materials']:
        if not isinstance(overrides, list) or not overrides:
            _fail('materials.texture_overrides must be a non-empty list when present')
        for i, ov in enumerate(overrides):
            _check_obj(ov, TEX_OVERRIDE_KEYS, TEX_OVERRIDE_KEYS, f'materials.texture_overrides[{i}]')
            if ov['binding_state'] != 'INFERRED':
                _fail(f"materials.texture_overrides[{i}].binding_state must be INFERRED")
            if ov['source_binding_state'] != 'SOURCE_UNSET':
                _fail(f"materials.texture_overrides[{i}].source_binding_state must be SOURCE_UNSET")
            if ov['variant'] not in data['source']['variants']:
                _fail(f"materials.texture_overrides[{i}].variant unknown variant {ov['variant']}")
            mp = next((m for m in data['materials']['material_plan'] if m['variant'] == ov['variant'] and m['name'] == ov['material']), None)
            if not mp:
                _fail(f"materials.texture_overrides[{i}].material not in material_plan: {ov['material']}")
            tb = next((b for b in mp['texture_bindings'] if b['property'] == ov['property']), None)
            if not tb:
                _fail(f"materials.texture_overrides[{i}].property not in material binding: {ov['property']}")
            if tb.get('binding_state') != 'INFERRED' or tb.get('source_binding_state') != 'SOURCE_UNSET' or tb.get('texture_name') != ov['texture_name'] or not tb.get('required'):
                _fail(f"materials.texture_overrides[{i}] does not match INFERRED SOURCE_UNSET binding in material_plan")
            if not ov['reason']:
                _fail(f"materials.texture_overrides[{i}].reason must not be empty")
    from character_pipeline.source import texture_binding_policy
    try:
        texture_binding_policy.validate_material_plan_policy(
            data['materials']['material_plan'], overrides)
    except texture_binding_policy.TextureBindingReviewRequired as exc:
        _fail(str(exc))
    texture_plan_names = {t['name'] for t in data['materials']['texture_plan']}
    for i, ov in enumerate(overrides):
        if ov['texture_name'] not in texture_plan_names:
            _fail(f"materials.texture_overrides[{i}].texture_name not in texture_plan: {ov['texture_name']}")
    # referential checks
    variant_labels = set(data['source']['variants'].values())
    mat_by_key = {}
    for m in data['materials']['material_plan']:
        if m['variant'] not in data['source']['variants']: _fail(f"unknown material variant {m['variant']}")
        key = (m['variant'], m['name'])
        if key in mat_by_key: _fail(f'duplicate material plan entry {key}')
        mat_by_key[key] = m
    tex_names = {t['name'] for t in data['materials']['texture_plan']}
    for m in data['materials']['material_plan']:
        for tb in m['texture_bindings']:
            if tb['required'] and tb['texture_name'] not in tex_names:
                _fail(f"material {m['name']} references unknown texture {tb['texture_name']}")
    for r in data['materials']['renderer_plan']:
        if r['variant'] not in data['source']['variants']: _fail(f"unknown renderer variant {r['variant']}")
        for s in r['slots']:
            if (r['variant'], s['material_name']) not in mat_by_key:
                _fail(f"renderer {r['source_renderer']} slot {s['slot_index']} references unmapped material {s['material_name']}")
    if set(data['geometry']['variant_prefixes']) != set(data['source']['variants']): _fail('geometry.variant_prefixes keys mismatch variants')
    armature_keys = set(data['geometry'].get('armature_names', {}))
    active_keys = set(configured_variants(data))
    if not armature_keys <= set(data['source']['variants']): _fail('geometry.armature_names references unknown variants')
    if armature_keys != active_keys: _fail('geometry.armature_names keys mismatch configured variants')
    if set(data['materials']['renderer_plan'][0].keys()) != RENDERER_PLAN_KEYS: _fail('bad renderer plan')
    _validate_duplicates(data)
    from character_pipeline.source import shader_registry
    template_dir = resolve_config_path(data['tools']['shader_template_dir'], config_path=config_path, legacy_root=ROOT)
    try:
        resolved = shader_registry.require_shader_names(
            template_dir, data['materials']['shader_template_set'],
            list(data['materials']['shader_names_used']) + list(data['materials']['shader_names_embedded_extra']),
            context=f"config {data['run_name']}")
        shader_registry.validate_no_blocked_materials(
            resolved, [m['name'] for m in data['materials']['material_plan']],
            context=f"config {data['run_name']}")
    except shader_registry.ShaderRegistryError as exc:
        _fail(str(exc))
    # Source roots may be repository-relative or explicit absolute paths (external
    # character packages); reject parent traversal so relative paths cannot escape,
    # and validate directory existence up front for both roots.
    for key in ('source_root', 'shared_shader_root'):
        value = data['source'][key]
        if not isinstance(value, str) or not value.strip():
            _fail(f'source.{key} must be a non-empty path string')
        p = Path(value)
        if '..' in p.parts:
            _fail(f'source.{key} must not contain .. path components: {value}')
        resolved = resolve_config_path(value, config_path=config_path, legacy_root=ROOT)
        if not resolved.is_dir():
            label = 'source root does not exist' if key == 'source_root' else 'shared shader root does not exist'
            _fail(f'{label}: {value}')
    return data


def preflight_tool_paths(cfg: dict, *, require_assetstudio: bool = True,
                         require_dotnet: bool = True, require_blender: bool = False) -> dict:
    """Resolve configured external tools and raise one actionable error if missing.

    Returns the resolved paths when all required tools exist. Does not execute tools.
    """
    from character_pipeline.core.util import resolve_config_path
    resolved = {}
    problems = []
    override_hint = (
        'Create or update a defaults override JSON (for example examples/windows/defaults.windows.json) '
        'and pass it with --defaults PATH or set CHARACTER_PIPELINE_DEFAULTS.')
    if require_assetstudio:
        raw = cfg['tools']['assetstudio_executable']
        path = resolve_config_path(raw, config_path=cfg.get('_path'), legacy_root=ROOT)
        resolved['assetstudio_executable'] = str(path)
        if not path.is_file():
            win_hint = (' On Windows install AssetStudioModCLI v0.20.0 portable '
                        '(AssetStudioModCLI.exe) under tools/AssetStudioModCli/.') if IS_WINDOWS else ''
            problems.append(
                f'assetstudio_executable not found: configured {raw!r}, resolved {path!s}.{win_hint} {override_hint}')
    if require_dotnet:
        raw = cfg['tools']['dotnet_root']
        root = resolve_config_path(raw, config_path=cfg.get('_path'), legacy_root=ROOT)
        exe = root / ('dotnet.exe' if IS_WINDOWS else 'dotnet')
        resolved['dotnet_root'] = str(root)
        resolved['dotnet_executable'] = str(exe)
        if not root.is_dir() or not exe.is_file():
            problems.append(
                f'dotnet_root is missing the dotnet executable: configured {raw!r}, resolved {root!s}, '
                f'expected {exe!s}. Install the .NET 10 runtime (Microsoft.NETCore.App 10.x) and point '
                f'tools.dotnet_root at the directory containing dotnet.exe/dotnet. {override_hint}')
    if require_blender:
        raw = cfg['blender']['primary_executable']
        path = resolve_config_path(raw, config_path=cfg.get('_path'), legacy_root=ROOT)
        resolved['blender_primary_executable'] = str(path)
        if not path.is_file():
            win_hint = ' On Windows download Blender 5.3.1 for Windows x64 (blender.exe).' if IS_WINDOWS else ''
            problems.append(
                f'blender.primary_executable not found: configured {raw!r}, resolved {path!s}.{win_hint} {override_hint}')
    if problems:
        raise ConfigValidationError('; '.join(problems))
    return resolved


def resolve_unity_template_project(cfg: dict) -> Path:
    """Resolve the Unity project template path from the config.

    Relative paths resolve against the config file location (absolute values
    pass through). The historical M7 path aliases the bundled template.
    """
    value = cfg['tools']['unity_project_template']
    if value == LEGACY_UNITY_TEMPLATE_PROJECT:
        bundled = bundled_unity_template_project()
        if bundled.is_dir():
            return bundled
    return resolve_config_path(value, config_path=cfg.get('_path'), legacy_root=ROOT)


def load_config(path: str | Path) -> dict:
    p = resolve_user_path(path)
    if not p.is_file(): raise ConfigValidationError(f'config not found: {path}')
    try:
        raw = read_json(p)
    except Exception as exc:
        raise ConfigValidationError(f'config is not valid JSON: {exc}') from exc
    if not isinstance(raw, dict):
        raise ConfigValidationError(f'config must be a JSON object: {path}')
    defaults = load_defaults()
    data = merge_config(raw, defaults)
    validate_config(data, config_path=p)
    data['_path'] = p.relative_to(ROOT).as_posix() if p.is_relative_to(ROOT) else str(p)
    return data


def config_hash(cfg: dict) -> str:
    from character_pipeline.core.util import json_hash
    return json_hash({k: v for k, v in cfg.items() if not k.startswith('_')})
